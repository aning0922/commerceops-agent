"""确定性成本/头程/贡献核算。Decimal 精确计算；未知不写零。无 I/O。"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal, cast
from zoneinfo import ZoneInfo

from commerceops.application.r5 import contracts as dto
from commerceops.application.v4_demo.contracts import Currency
from commerceops.domain.commerce_values import shop_timezone

SCALE = Decimal(100000)
TIER = {
    "settlement_row": 3,
    "imported_synthetic": 2,
    "synthetic": 2,
    "manual": 2,
    "reference_rate": 1,
    "allocated": 2,
}
ConflictReason = Literal[
    "PRIORITY", "EQUAL_PRIORITY", "REFERENCE_RATE_HISTORICAL", "OUTSIDE_EFFECTIVE_WINDOW"
]


@dataclass(frozen=True)
class CostResolution:
    unit_cost: Decimal | None
    chosen: dto.CostRecord | None
    conflicts: tuple[dto.CostConflict, ...]
    reason: str | None


@dataclass
class CostAccumulator:
    chosen: dto.CostRecord
    amount: Decimal
    units: int


def _ref_key(ref: dto.CostSourceRef) -> str:
    return "|".join(
        (
            ref.kind,
            ref.fixture_version or "",
            str(ref.row or ""),
            str(ref.job_id or ""),
            ref.transaction_id or "",
            ref.reference_id or "",
        )
    )


def _record_key(record: dto.CostRecord) -> str:
    return _ref_key(record.source_ref)


def _conflict(
    sku_key: str,
    chosen: dto.CostRecord | None,
    ignored: dto.CostRecord,
    reason: ConflictReason,
) -> dto.CostConflict:
    return dto.CostConflict(
        sku_key=sku_key,
        chosen_basis=chosen.basis if chosen else None,
        chosen_ref=chosen.source_ref if chosen else None,
        ignored_basis=ignored.basis,
        ignored_ref=ignored.source_ref,
        reason=reason,
    )


def _reference_usable(record: dto.CostRecord, at: date) -> bool:
    if record.effective_from is None or record.effective_to is None:
        return False
    return record.effective_from <= at <= record.effective_to


def _dedupe(conflicts: Sequence[dto.CostConflict]) -> tuple[dto.CostConflict, ...]:
    unique: dict[tuple[str, str, str, str], dto.CostConflict] = {}
    for conflict in conflicts:
        key = (
            conflict.sku_key,
            conflict.reason,
            _ref_key(conflict.ignored_ref),
            _ref_key(conflict.chosen_ref) if conflict.chosen_ref else "",
        )
        unique.setdefault(key, conflict)
    return tuple(unique[key] for key in sorted(unique))


def resolve_unit_cost(
    sku_key: str,
    at: date,
    records: Sequence[dto.CostRecord],
    *,
    simulation: bool = False,
) -> CostResolution:
    own = [record for record in records if record.sku_key == sku_key]
    eligible: list[dto.CostRecord] = []
    conflicts: list[dto.CostConflict] = []
    excluded_reasons: set[str] = set()
    for record in own:
        if record.basis != "reference_rate":
            eligible.append(record)
            continue
        if not _reference_usable(record, at):
            excluded_reasons.add("OUTSIDE_EFFECTIVE_WINDOW")
            conflicts.append(_conflict(sku_key, None, record, "OUTSIDE_EFFECTIVE_WINDOW"))
        elif not simulation:
            excluded_reasons.add("REFERENCE_RATE_HISTORICAL")
            conflicts.append(_conflict(sku_key, None, record, "REFERENCE_RATE_HISTORICAL"))
        else:
            eligible.append(record)
    if not eligible:
        reason: str | None = (
            "REFERENCE_RATE_HISTORICAL"
            if "REFERENCE_RATE_HISTORICAL" in excluded_reasons
            else "OUTSIDE_EFFECTIVE_WINDOW"
            if "OUTSIDE_EFFECTIVE_WINDOW" in excluded_reasons
            else None
        )
        return CostResolution(None, None, _dedupe(conflicts), reason)
    top_tier = max(TIER[record.basis] for record in eligible)
    top = sorted((record for record in eligible if TIER[record.basis] == top_tier), key=_record_key)
    amounts = {dto.parse_amount(record.unit_cost) for record in top}
    if len(amounts) > 1:
        for position, record in enumerate(top):
            if position and dto.parse_amount(record.unit_cost) != dto.parse_amount(
                top[0].unit_cost
            ):
                conflicts.append(_conflict(sku_key, None, record, "EQUAL_PRIORITY"))
        for record in own:
            if record.basis != "reference_rate" or record in top:
                continue
            usable = _reference_usable(record, at)
            conflict_reason: ConflictReason = (
                "OUTSIDE_EFFECTIVE_WINDOW"
                if not usable
                else "REFERENCE_RATE_HISTORICAL"
                if not simulation
                else "EQUAL_PRIORITY"
            )
            conflicts.append(_conflict(sku_key, None, record, conflict_reason))
        return CostResolution(None, None, _dedupe(conflicts), "EQUAL_PRIORITY")
    chosen = top[0]
    chosen_amount = dto.parse_amount(chosen.unit_cost)
    kept: list[dto.CostConflict] = []
    for record in sorted(own, key=_record_key):
        if record == chosen:
            continue
        if record.basis == "reference_rate":
            usable = _reference_usable(record, at)
            if not usable:
                kept.append(_conflict(sku_key, chosen, record, "OUTSIDE_EFFECTIVE_WINDOW"))
            elif not simulation:
                kept.append(_conflict(sku_key, chosen, record, "REFERENCE_RATE_HISTORICAL"))
            elif dto.parse_amount(record.unit_cost) != chosen_amount:
                kept.append(_conflict(sku_key, chosen, record, "PRIORITY"))
            continue
        if record in top:
            continue
        if dto.parse_amount(record.unit_cost) != chosen_amount:
            kept.append(_conflict(sku_key, chosen, record, "PRIORITY"))
    return CostResolution(chosen_amount, chosen, _dedupe(kept), None)


def _minor(value: str) -> int:
    scaled = dto.parse_amount(value) * SCALE
    if scaled != scaled.to_integral_value():
        raise dto.LedgerRejected("AMOUNT_PRECISION")
    return int(scaled)


def _weight(shipment: dto.ShipmentRecord, line: dto.FreightLine) -> str:
    if shipment.mode == "quantity":
        return str(line.quantity)
    if shipment.mode == "billed_weight":
        return line.weight_kg
    if shipment.mode == "billed_volume":
        return line.volume_m3
    return line.goods_value


def allocate_freight(shipment: dto.ShipmentRecord) -> dto.FreightAllocation:
    measured = [(_weight(shipment, line), line.sku_key) for line in shipment.lines]
    minors = [(_minor(value), sku_key) for value, sku_key in measured]
    total_weight = sum(minor for minor, _ in minors)
    if total_weight == 0:
        raise dto.LedgerRejected("ALLOCATION_DENOMINATOR")
    total_minor = _minor(shipment.freight_total)
    floors = [total_minor * weight // total_weight for weight, _ in minors]
    remainders = [(total_minor * weight) % total_weight for weight, _ in minors]
    leftover = total_minor - sum(floors)
    order = sorted(
        range(len(minors)), key=lambda position: (-remainders[position], minors[position][1])
    )
    for position in order[:leftover]:
        floors[position] += 1
    allocations = tuple(
        dto.FreightAllocationLine(
            sku_key=sku_key,
            weight_or_units=dto.render_amount(Decimal(value)),
            amount=dto.render_amount(Decimal(floors[position]) / SCALE),
        )
        for position, (value, sku_key) in sorted(enumerate(measured), key=lambda pair: pair[1][1])
    )
    return dto.FreightAllocation(
        shipment_id=shipment.shipment_id,
        mode=shipment.mode,
        total_amount=shipment.freight_total,
        currency=shipment.currency,
        occurred_at=shipment.occurred_at,
        source_ref=dto.CostSourceRef(kind="allocated", shipment_id=shipment.shipment_id),
        allocations=allocations,
        residual="0",
    )


def _settlement_ref(line: dto.SettlementLine) -> dto.CostSourceRef:
    return dto.CostSourceRef(
        kind="settlement_row",
        transaction_id=line.transaction_id,
        row=line.row,
        job_id=line.source_ref.job_id,
        file_digest=line.source_ref.file_digest,
    )


def _exact(value: Decimal) -> str:
    try:
        return dto.render_amount(value)
    except ValueError:
        raise dto.LedgerRejected("AMOUNT_PRECISION") from None


def contribution(
    *,
    shop_key: str,
    period_from: date,
    period_to: date,
    timezone: str,
    currency: str,
    lines: Sequence[dto.SettlementLine],
    costs: Sequence[dto.CostRecord],
    allocations: Sequence[dto.FreightAllocation],
    simulation: bool = False,
) -> dto.ProfitContribution:
    if currency not in ("TWD", "CNY"):
        raise dto.LedgerRejected("CURRENCY_MISMATCH")
    try:
        zone = ZoneInfo(shop_timezone(timezone))
    except ValueError:
        raise dto.LedgerRejected("INVALID_TIMEZONE") from None
    for line in lines:
        if line.shop_key != shop_key:
            raise dto.LedgerRejected("SHOP_MISMATCH")
    selected = [
        line
        for line in lines
        if period_from <= line.occurred_at.astimezone(zone).date() <= period_to
    ]
    for line in selected:
        if line.currency != currency or not line.sku_key.startswith(f"{shop_key}/"):
            raise dto.LedgerRejected("CURRENCY_MISMATCH")
    revenue = [line for line in selected if line.fee_code in ("sale", "refund")]
    fee_lines = [line for line in selected if line.fee_code in ("commission", "fulfillment")]
    net_sales = sum((dto.parse_amount(line.amount) for line in revenue), Decimal(0))
    fees = sum((-dto.parse_amount(line.amount) for line in fee_lines), Decimal(0))
    conflicts: list[dto.CostConflict] = []
    per_sku: dict[str, list[tuple[dto.SettlementLine, CostResolution]]] = {}
    for line in revenue:
        resolution = resolve_unit_cost(
            line.sku_key, line.occurred_at.astimezone(zone).date(), costs, simulation=simulation
        )
        conflicts.extend(resolution.conflicts)
        per_sku.setdefault(line.sku_key, []).append((line, resolution))
    unknown_skus: list[str] = []
    accumulators: dict[tuple[str, str], CostAccumulator] = {}
    for sku_key in sorted(per_sku):
        entries = per_sku[sku_key]
        for _, resolution in entries:
            if resolution.chosen is not None and resolution.chosen.currency != currency:
                raise dto.LedgerRejected("CURRENCY_MISMATCH")
        if any(resolution.unit_cost is None for _, resolution in entries):
            unknown_skus.append(sku_key)
            continue
        for line, resolution in entries:
            if resolution.unit_cost is None or resolution.chosen is None:
                continue
            product = resolution.unit_cost * line.quantity
            key = (sku_key, _record_key(resolution.chosen))
            accumulator = accumulators.get(key)
            if accumulator is None:
                accumulators[key] = CostAccumulator(resolution.chosen, product, line.quantity)
            else:
                accumulator.amount += product
                accumulator.units += line.quantity
    cost_basis_refs: list[dto.CostBasis] = []
    known_cogs = Decimal(0)
    for key in sorted(accumulators):
        accumulator = accumulators[key]
        known_cogs += accumulator.amount
        cost_basis_refs.append(
            dto.CostBasis(
                sku_key=key[0],
                cost_kind="purchase",
                amount=_exact(accumulator.amount),
                currency=accumulator.chosen.currency,
                basis=accumulator.chosen.basis,
                source_ref=accumulator.chosen.source_ref,
                effective_from=accumulator.chosen.effective_from,
                effective_to=accumulator.chosen.effective_to,
                formula_inputs={
                    "rule": "unit_cost_x_signed_units",
                    "unit_cost": accumulator.chosen.unit_cost,
                    "units": str(accumulator.units),
                },
            )
        )
    for line in sorted(fee_lines, key=lambda row: (row.transaction_id, row.fee_code)):
        cost_basis_refs.append(
            dto.CostBasis(
                sku_key=line.sku_key,
                cost_kind="marketplace_fee",
                amount=_exact(-dto.parse_amount(line.amount)),
                currency=line.currency,
                basis="settlement_row",
                source_ref=_settlement_ref(line),
                formula_inputs={"transaction_id": line.transaction_id, "fee_code": line.fee_code},
            )
        )
    freight = Decimal(0)
    for allocation in allocations:
        if not period_from <= allocation.occurred_at.astimezone(zone).date() <= period_to:
            continue
        if allocation.currency != currency:
            raise dto.LedgerRejected("CURRENCY_MISMATCH")
        for entry in allocation.allocations:
            if not entry.sku_key.startswith(f"{shop_key}/"):
                raise dto.LedgerRejected("SHOP_MISMATCH")
            freight += dto.parse_amount(entry.amount)
            cost_basis_refs.append(
                dto.CostBasis(
                    sku_key=entry.sku_key,
                    cost_kind="freight",
                    amount=entry.amount,
                    currency=allocation.currency,
                    basis="allocated",
                    source_ref=allocation.source_ref,
                    formula_inputs={
                        "mode": allocation.mode,
                        "weight_or_units": entry.weight_or_units,
                        "freight_total": allocation.total_amount,
                        "shipment_id": allocation.shipment_id,
                    },
                )
            )
    unknown = tuple(f"cogs:{sku_key}" for sku_key in unknown_skus)
    # 分量级已知小计：未知分量整项剔除（不混入部分已知成本/费用）。
    known_subtotal = net_sales - (Decimal(0) if unknown else known_cogs) - fees - freight
    counts: dict[str, int] = {"settlement_row": 0, "imported_synthetic": 0, "synthetic": 0}
    counts["manual"] = 0
    counts["reference_rate"] = 0
    counts["allocated"] = 0
    for ref in cost_basis_refs:
        counts[ref.basis] += 1
    return dto.ProfitContribution(
        shop_key=shop_key,
        period_from=period_from,
        period_to=period_to,
        currency=cast(Currency, currency),
        net_sales=_exact(net_sales),
        cogs=None if unknown else _exact(known_cogs),
        marketplace_fees=_exact(fees),
        inbound_freight_allocated=_exact(freight),
        contribution=None if unknown else _exact(known_subtotal),
        known_subtotal=_exact(known_subtotal),
        completeness="PARTIAL" if unknown else "COMPLETE",
        unknown_components=unknown,
        cost_basis_refs=tuple(cost_basis_refs),
        provenance_summary=tuple(
            dto.ProvenanceCount(kind=cast(dto.Basis, kind), count=count)
            for kind, count in sorted(counts.items())
            if count
        ),
        conflicts=_dedupe(conflicts),
    )
