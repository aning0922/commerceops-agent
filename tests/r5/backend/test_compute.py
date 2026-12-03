"""G-A2-2/3/4：头程分摊、缺成本 PARTIAL、混合来源优先级与冲突可见。"""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from commerceops.application.r5 import compute
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.ledger import preview_settlement

from tests.r5.backend import support

pytestmark = pytest.mark.offline
DIGEST = "a" * 64


def _lines(shop: str = "shop-a") -> tuple[dto.SettlementLine, ...]:
    return preview_settlement(
        support.settlement(support.preview_name(shop)),
        shop_key=shop,
        file_format="csv",
        mapping=support.MAPPING,
        index=support.index(),
    ).lines


def _imported(sku_key: str, unit_cost: str, row: int) -> dto.CostRecord:
    return dto.CostRecord(
        sku_key=sku_key,
        unit_cost=unit_cost,
        currency="TWD",
        basis="imported_synthetic",
        source_ref=dto.CostSourceRef(kind="imported_synthetic", file_digest=DIGEST, row=row),
    )


def _reference(sku_key: str, unit_cost: str, *, start: date, end: date) -> dto.CostRecord:
    return dto.CostRecord(
        sku_key=sku_key,
        unit_cost=unit_cost,
        currency="TWD",
        basis="reference_rate",
        source_ref=dto.CostSourceRef(
            kind="reference_rate",
            reference_id="RATE-TEST",
            source_url="https://example.invalid/r5/rate-test",
            retrieved_at=datetime(2026, 10, 1, tzinfo=UTC),
            effective_from=start,
            effective_to=end,
            policy_version="r5-rate-v1",
        ),
        effective_from=start,
        effective_to=end,
    )


def _shipment(
    mode: str,
    freight_total: str,
    lines: tuple[tuple[str, str, str], ...],
) -> dto.ShipmentRecord:
    return dto.ShipmentRecord(
        shipment_id="SHIP-T",
        mode=mode,  # type: ignore[arg-type]
        freight_total=freight_total,
        currency="TWD",
        occurred_at=datetime(2026, 10, 20, tzinfo=UTC),
        source_ref=dto.CostSourceRef(kind="imported_synthetic", file_digest=DIGEST, row=2),
        lines=tuple(
            dto.FreightLine(
                sku_key=sku_key,
                quantity=int(quantity),
                weight_kg=weight,
                volume_m3=weight,
                goods_value=weight,
            )
            for sku_key, quantity, weight in lines
        ),
    )


def test_golden_freight_allocation_is_exact() -> None:
    allocations = {item.shipment_id: item for item in support.allocations()}
    quantity = allocations["SHIP-100"]
    assert [(line.sku_key, line.amount) for line in quantity.allocations] == [
        ("shop-a/sku-a1", "60"),
        ("shop-a/sku-a2", "120"),
        ("shop-a/sku-a3", "120"),
    ]
    assert quantity.residual == "0"
    weight = allocations["SHIP-101"]
    assert [(line.sku_key, line.amount) for line in weight.allocations] == [
        ("shop-a/sku-a1", "90"),
        ("shop-a/sku-a2", "150"),
        ("shop-a/sku-a3", "60"),
    ]
    assert weight.residual == "0"
    for allocation in allocations.values():
        total = sum((dto.parse_amount(line.amount) for line in allocation.allocations), Decimal(0))
        assert total == dto.parse_amount(allocation.total_amount)


def test_rounding_allocates_largest_remainder_without_loss() -> None:
    shipment = _shipment(
        "billed_weight",
        "100",
        (("shop-a/sku-a1", "1", "1"), ("shop-a/sku-a2", "1", "1"), ("shop-a/sku-a3", "1", "1")),
    )
    allocation = compute.allocate_freight(shipment)
    assert [(line.sku_key, line.amount) for line in allocation.allocations] == [
        ("shop-a/sku-a1", "33.33334"),
        ("shop-a/sku-a2", "33.33333"),
        ("shop-a/sku-a3", "33.33333"),
    ]
    assert sum(
        (dto.parse_amount(line.amount) for line in allocation.allocations), Decimal(0)
    ) == Decimal(100)


def test_value_and_volume_modes() -> None:
    value = compute.allocate_freight(
        _shipment("value", "200", (("shop-a/sku-a1", "1", "1"), ("shop-a/sku-a2", "1", "3")))
    )
    assert [(line.sku_key, line.amount) for line in value.allocations] == [
        ("shop-a/sku-a1", "50"),
        ("shop-a/sku-a2", "150"),
    ]
    volume = compute.allocate_freight(
        _shipment(
            "billed_volume", "80", (("shop-a/sku-a1", "1", "0.1"), ("shop-a/sku-a2", "1", "0.3"))
        )
    )
    assert [(line.sku_key, line.amount) for line in volume.allocations] == [
        ("shop-a/sku-a1", "20"),
        ("shop-a/sku-a2", "60"),
    ]


def test_zero_denominator_is_rejected() -> None:
    shipment = _shipment(
        "billed_weight",
        "10",
        (("shop-a/sku-a1", "1", "0"), ("shop-a/sku-a2", "1", "0")),
    )
    with pytest.raises(dto.LedgerRejected) as caught:
        compute.allocate_freight(shipment)
    assert caught.value.code == "ALLOCATION_DENOMINATOR"


def test_priority_prefers_historical_actual_and_records_reference_conflict() -> None:
    records = support.cost_records()
    resolution = compute.resolve_unit_cost("shop-a/sku-a1", date(2026, 10, 5), records)
    assert resolution.unit_cost == Decimal(80)
    assert resolution.chosen is not None and resolution.chosen.basis == "imported_synthetic"
    assert [(conflict.reason, conflict.ignored_basis) for conflict in resolution.conflicts] == [
        ("REFERENCE_RATE_HISTORICAL", "reference_rate")
    ]
    simulated = compute.resolve_unit_cost(
        "shop-a/sku-a1", date(2026, 10, 5), records, simulation=True
    )
    assert simulated.unit_cost == Decimal(80)
    assert [conflict.reason for conflict in simulated.conflicts] == ["PRIORITY"]


def test_reference_only_is_unknown_for_history_but_usable_for_simulation() -> None:
    records = (_reference("shop-a/sku-a1", "60", start=date(2026, 1, 1), end=date(2026, 12, 31)),)
    historical = compute.resolve_unit_cost("shop-a/sku-a1", date(2026, 10, 5), records)
    assert historical.unit_cost is None
    assert historical.reason == "REFERENCE_RATE_HISTORICAL"
    simulated = compute.resolve_unit_cost(
        "shop-a/sku-a1", date(2026, 10, 5), records, simulation=True
    )
    assert simulated.unit_cost == Decimal(60)


def test_reference_outside_effective_window_is_rejected_even_in_simulation() -> None:
    records = (_reference("shop-a/sku-a1", "60", start=date(2027, 1, 1), end=date(2027, 12, 31)),)
    for simulation in (False, True):
        resolution = compute.resolve_unit_cost(
            "shop-a/sku-a1", date(2026, 10, 5), records, simulation=simulation
        )
        assert resolution.unit_cost is None
        assert resolution.reason == "OUTSIDE_EFFECTIVE_WINDOW"


def test_equal_priority_conflict_is_unresolved() -> None:
    records = (
        _imported("shop-a/sku-a1", "80", 2),
        _imported("shop-a/sku-a1", "85", 3),
    )
    resolution = compute.resolve_unit_cost("shop-a/sku-a1", date(2026, 10, 5), records)
    assert resolution.unit_cost is None
    assert resolution.reason == "EQUAL_PRIORITY"
    assert [conflict.reason for conflict in resolution.conflicts] == ["EQUAL_PRIORITY"]


def test_golden_shop_a_contribution_is_partial_with_missing_cost() -> None:
    result = compute.contribution(
        shop_key="shop-a",
        period_from=support.PERIOD_FROM,
        period_to=support.PERIOD_TO,
        timezone="Asia/Taipei",
        currency="TWD",
        lines=_lines("shop-a"),
        costs=support.cost_records(),
        allocations=support.allocations(),
    )
    assert result.completeness == "PARTIAL"
    assert result.contribution is None
    assert result.cogs is None
    assert result.unknown_components == ("cogs:shop-a/sku-a3",)
    assert result.net_sales == "4250"
    assert result.marketplace_fees == "150"
    assert result.inbound_freight_allocated == "600"
    assert result.known_subtotal == "3500"
    assert result.advertising_allocated is None
    assert result.out_of_scope_components == ("advertising",)
    assert len(result.conflicts) == 1
    conflict = result.conflicts[0]
    assert conflict.sku_key == "shop-a/sku-a1"
    assert conflict.chosen_basis == "imported_synthetic"
    assert conflict.ignored_basis == "reference_rate"
    assert conflict.reason == "REFERENCE_RATE_HISTORICAL"
    purchases = [ref for ref in result.cost_basis_refs if ref.cost_kind == "purchase"]
    assert [
        (ref.sku_key, ref.amount, ref.formula_inputs["unit_cost"], ref.formula_inputs["units"])
        for ref in purchases
    ] == [
        ("shop-a/sku-a1", "720", "80", "9"),
        ("shop-a/sku-a2", "2410", "120.5", "20"),
    ]
    fees = [ref for ref in result.cost_basis_refs if ref.cost_kind == "marketplace_fee"]
    assert [(ref.basis, ref.source_ref.transaction_id, ref.amount) for ref in fees] == [
        ("settlement_row", "TXN-A-001", "90"),
        ("settlement_row", "TXN-A-002", "60"),
    ]
    freight = [ref for ref in result.cost_basis_refs if ref.cost_kind == "freight"]
    assert len(freight) == 6
    assert {ref.source_ref.shipment_id for ref in freight} == {"SHIP-100", "SHIP-101"}
    assert {ref.basis for ref in result.cost_basis_refs} == {
        "imported_synthetic",
        "settlement_row",
        "allocated",
    }
    summary = {entry.kind: entry.count for entry in result.provenance_summary}
    assert summary == {"allocated": 6, "imported_synthetic": 2, "settlement_row": 2}


def test_golden_shop_b_contribution_is_complete() -> None:
    result = compute.contribution(
        shop_key="shop-b",
        period_from=support.PERIOD_FROM,
        period_to=support.PERIOD_TO,
        timezone="Asia/Taipei",
        currency="CNY",
        lines=_lines("shop-b"),
        costs=support.cost_records(),
        allocations=(),
    )
    assert result.completeness == "COMPLETE"
    assert result.contribution == "310"
    assert result.known_subtotal == "310"
    assert (result.net_sales, result.cogs, result.marketplace_fees) == ("840", "500", "30")
    assert result.inbound_freight_allocated == "0"
    assert result.unknown_components == ()
    assert result.conflicts == ()
    assert {entry.kind: entry.count for entry in result.provenance_summary} == {
        "imported_synthetic": 2,
        "settlement_row": 1,
    }


def test_contribution_rejects_foreign_currency() -> None:
    with pytest.raises(dto.LedgerRejected) as caught:
        compute.contribution(
            shop_key="shop-a",
            period_from=support.PERIOD_FROM,
            period_to=support.PERIOD_TO,
            timezone="Asia/Taipei",
            currency="CNY",
            lines=_lines("shop-a"),
            costs=support.cost_records(),
            allocations=support.allocations(),
        )
    assert caught.value.code == "CURRENCY_MISMATCH"


def test_contribution_outside_period_has_no_lines() -> None:
    result = compute.contribution(
        shop_key="shop-a",
        period_from=date(2026, 11, 1),
        period_to=date(2026, 11, 30),
        timezone="Asia/Taipei",
        currency="TWD",
        lines=_lines("shop-a"),
        costs=support.cost_records(),
        allocations=support.allocations(),
    )
    assert result.net_sales == "0"
    assert result.completeness == "COMPLETE"
    assert result.contribution == "0"


def _line_at(when: datetime, *, transaction: str = "TXN-TZ-1") -> dto.SettlementLine:
    return dto.SettlementLine(
        row=2,
        transaction_id=transaction,
        shop_key="shop-a",
        sku="SKU-A1",
        sku_key="shop-a/sku-a1",
        fee_code="sale",
        quantity=1,
        amount="100",
        currency="TWD",
        occurred_at=when,
        source_ref=dto.CostSourceRef(kind="imported_synthetic", file_digest=DIGEST, row=2),
    )


def test_period_attribution_uses_explicit_shop_timezone() -> None:
    # 2026-11-01T00:30+08:00 == 2026-10-31T16:30Z
    line = _line_at(datetime(2026, 10, 31, 16, 30, tzinfo=UTC))
    taipei = compute.contribution(
        shop_key="shop-a",
        period_from=date(2026, 11, 1),
        period_to=date(2026, 11, 30),
        timezone="Asia/Taipei",
        currency="TWD",
        lines=(line,),
        costs=support.cost_records(),
        allocations=(),
    )
    assert taipei.net_sales == "100"
    assert taipei.completeness == "COMPLETE" and taipei.contribution == "20"
    utc = compute.contribution(
        shop_key="shop-a",
        period_from=date(2026, 11, 1),
        period_to=date(2026, 11, 30),
        timezone="UTC",
        currency="TWD",
        lines=(line,),
        costs=support.cost_records(),
        allocations=(),
    )
    assert utc.net_sales == "0"


def test_period_boundary_at_local_midnight() -> None:
    inside = _line_at(datetime(2026, 11, 30, 15, 59, tzinfo=UTC), transaction="TXN-TZ-IN")
    outside = _line_at(datetime(2026, 11, 30, 16, 0, tzinfo=UTC), transaction="TXN-TZ-OUT")
    result = compute.contribution(
        shop_key="shop-a",
        period_from=date(2026, 11, 1),
        period_to=date(2026, 11, 30),
        timezone="Asia/Taipei",
        currency="TWD",
        lines=(inside, outside),
        costs=support.cost_records(),
        allocations=(),
    )
    assert result.net_sales == "100"


def test_freight_period_uses_shop_timezone() -> None:
    shipment = dto.ShipmentRecord(
        shipment_id="SHIP-TZ",
        mode="quantity",
        freight_total="30",
        currency="TWD",
        occurred_at=datetime(2026, 10, 31, 16, 30, tzinfo=UTC),
        source_ref=dto.CostSourceRef(kind="imported_synthetic", file_digest=DIGEST, row=2),
        lines=(
            dto.FreightLine(
                sku_key="shop-a/sku-a1",
                quantity=3,
                weight_kg="1",
                volume_m3="0.01",
                goods_value="300",
            ),
        ),
    )
    allocation = compute.allocate_freight(shipment)
    november = compute.contribution(
        shop_key="shop-a",
        period_from=date(2026, 11, 1),
        period_to=date(2026, 11, 30),
        timezone="Asia/Taipei",
        currency="TWD",
        lines=(),
        costs=(),
        allocations=(allocation,),
    )
    assert november.inbound_freight_allocated == "30"
    utc = compute.contribution(
        shop_key="shop-a",
        period_from=date(2026, 11, 1),
        period_to=date(2026, 11, 30),
        timezone="UTC",
        currency="TWD",
        lines=(),
        costs=(),
        allocations=(allocation,),
    )
    assert utc.inbound_freight_allocated == "0"


def test_invalid_timezone_is_rejected() -> None:
    with pytest.raises(dto.LedgerRejected) as caught:
        compute.contribution(
            shop_key="shop-a",
            period_from=support.PERIOD_FROM,
            period_to=support.PERIOD_TO,
            timezone="Not/AZone",
            currency="TWD",
            lines=(),
            costs=(),
            allocations=(),
        )
    assert caught.value.code == "INVALID_TIMEZONE"


def test_foreign_shop_lines_are_shop_mismatch() -> None:
    with pytest.raises(dto.LedgerRejected) as caught:
        compute.contribution(
            shop_key="shop-a",
            period_from=support.PERIOD_FROM,
            period_to=support.PERIOD_TO,
            timezone="Asia/Taipei",
            currency="TWD",
            lines=_lines("shop-b"),
            costs=support.cost_records(),
            allocations=(),
        )
    assert caught.value.code == "SHOP_MISMATCH"


def test_cost_currency_mismatch_is_ledger_rejection() -> None:
    record = dto.CostRecord(
        sku_key="shop-a/sku-a1",
        unit_cost="80",
        currency="CNY",
        basis="imported_synthetic",
        source_ref=dto.CostSourceRef(kind="imported_synthetic", file_digest=DIGEST, row=2),
    )
    with pytest.raises(dto.LedgerRejected) as caught:
        compute.contribution(
            shop_key="shop-a",
            period_from=support.PERIOD_FROM,
            period_to=support.PERIOD_TO,
            timezone="Asia/Taipei",
            currency="TWD",
            lines=(_line_at(datetime(2026, 10, 5, 2, 0, tzinfo=UTC)),),
            costs=(record,),
            allocations=(),
        )
    assert caught.value.code == "CURRENCY_MISMATCH"
