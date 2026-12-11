"""A6b：四种分摊模式端到端、对账链定位、不可分摊单行解释与固定种子金标。"""

import hashlib
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

import pytest
from commerceops.application.r5 import compute
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.ledger import preview_settlement
from commerceops.domain.commerce_values import canonical_bytes
from pydantic import ValidationError

from scripts import r5_golden
from tests.r5.backend import support

pytestmark = pytest.mark.offline
DIGEST = "b" * 64


def _shuffled[T](values: list[T], lcg: r5_golden.Lcg) -> list[T]:
    items = list(values)
    for position in range(len(items), 1, -1):
        swap = lcg.next() % position
        items[position - 1], items[swap] = items[swap], items[position - 1]
    return items


def _lines(shop: str = "shop-b") -> tuple[dto.SettlementLine, ...]:
    return preview_settlement(
        support.settlement(support.preview_name(shop)),
        shop_key=shop,
        file_format="csv",
        mapping=support.MAPPING,
        index=support.index(),
    ).lines


def _shipment(
    shipment_id: str,
    mode: dto.FreightMode,
    freight_total: str,
    entries: tuple[tuple[str, int, str, str, str], ...],
    *,
    occurred_at: datetime = datetime(2026, 10, 20, 3, tzinfo=UTC),
    currency: Literal["TWD", "CNY"] = "CNY",
) -> dto.ShipmentRecord:
    return dto.ShipmentRecord(
        shipment_id=shipment_id,
        mode=mode,
        freight_total=freight_total,
        currency=currency,
        occurred_at=occurred_at,
        source_ref=dto.CostSourceRef(kind="imported_synthetic", file_digest=DIGEST, row=2),
        lines=tuple(
            dto.FreightLine(
                sku_key=sku_key,
                quantity=quantity,
                weight_kg=weight,
                volume_m3=volume,
                goods_value=value,
            )
            for sku_key, quantity, weight, volume, value in entries
        ),
    )


def _reconcile(
    shipments: tuple[dto.ShipmentRecord, ...] = (),
    *,
    shop: str = "shop-b",
    currency: str = "CNY",
    lines: tuple[dto.SettlementLine, ...] | None = None,
    costs: tuple[dto.CostRecord, ...] | None = None,
) -> dto.ReconciliationReport:
    return compute.reconcile(
        shop_key=shop,
        period_from=support.PERIOD_FROM,
        period_to=support.PERIOD_TO,
        timezone="Asia/Taipei",
        currency=currency,
        lines=lines if lines is not None else _lines(shop),
        costs=costs if costs is not None else support.cost_records(),
        shipments=shipments,
    )


def _mode_entries() -> tuple[tuple[str, int, str, str, str], ...]:
    return (
        ("shop-b/sku-b1", 1, "1", "0.1", "100"),
        ("shop-b/sku-shared", 3, "2", "0.3", "300"),
    )


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("quantity", ("30", "90")),
        ("billed_weight", ("40", "80")),
        ("billed_volume", ("30", "90")),
        ("value", ("30", "90")),
    ],
)
def test_four_allocation_modes_are_explicit_and_balanced(
    mode: dto.FreightMode, expected: tuple[str, str]
) -> None:
    shipment = _shipment("SHIP-MODE", mode, "120", _mode_entries())
    report = _reconcile((shipment,))
    assert report.state == "COMPLETE"
    by_sku = {row.sku_key: row for row in report.rows}
    assert by_sku["shop-b/sku-b1"].inbound_freight == expected[0]
    assert by_sku["shop-b/sku-shared"].inbound_freight == expected[1]
    allocated = sum(
        (dto.parse_amount(row.inbound_freight or "0") for row in report.rows), Decimal(0)
    )
    assert allocated == Decimal(120)
    assert report.contribution.inbound_freight_allocated == "120"
    assert report.contribution.contribution == "190"
    assert report.unexplained == ()


def test_zero_denominator_shipment_is_one_explained_row() -> None:
    shipment = _shipment(
        "SHIP-ZERO",
        "billed_weight",
        "50",
        (
            ("shop-b/sku-b1", 1, "0", "0", "100"),
            ("shop-b/sku-shared", 3, "0", "0", "300"),
        ),
    )
    report = _reconcile((shipment,))
    assert report.state == "PARTIAL"
    assert len(report.unallocated) == 1
    unallocated = report.unallocated[0]
    assert (unallocated.shipment_id, unallocated.mode, unallocated.reason) == (
        "SHIP-ZERO",
        "billed_weight",
        "ALLOCATION_DENOMINATOR",
    )
    assert unallocated.amount == "50"
    assert unallocated.sku_keys == ("shop-b/sku-b1", "shop-b/sku-shared")
    assert unallocated.locator == "unallocated:SHIP-ZERO"
    assert report.contribution.inbound_freight_allocated is None
    assert "inbound_freight" in report.contribution.unknown_components
    assert report.contribution.known_subtotal == "310"
    for row in report.rows:
        assert row.state == "PARTIAL"
        assert row.inbound_freight is None
        assert row.unexplained == ("unallocated:SHIP-ZERO",)
    assert report.unexplained == ("unallocated:SHIP-ZERO",)


def test_allocated_freight_without_revenue_is_unknown_not_zero() -> None:
    shipment = _shipment(
        "SHIP-X",
        "quantity",
        "60",
        (
            ("shop-b/sku-b1", 1, "1", "0.1", "100"),
            ("shop-b/sku-x", 2, "1", "0.1", "200"),
        ),
    )
    report = _reconcile((shipment,))
    assert report.state == "PARTIAL"
    assert report.contribution.completeness == "COMPLETE"
    assert report.contribution.inbound_freight_allocated == "60"
    assert report.contribution.contribution == "250"
    by_sku = {row.sku_key: row for row in report.rows}
    unknown = by_sku["shop-b/sku-x"]
    assert unknown.state == "UNKNOWN"
    assert unknown.net_sales is None and unknown.cogs is None
    assert unknown.inbound_freight == "40"
    assert unknown.contribution is None
    assert unknown.unexplained == ("freight:SHIP-X:shop-b/sku-x",)
    assert report.unexplained == ("freight:SHIP-X:shop-b/sku-x",)


def test_unallocatable_shipment_outside_period_is_not_reported() -> None:
    late = _shipment(
        "SHIP-LATE",
        "billed_weight",
        "50",
        (("shop-b/sku-b1", 1, "0", "0", "100"),),
        occurred_at=datetime(2026, 11, 5, 3, tzinfo=UTC),
    )
    report = _reconcile((late,))
    assert report.unallocated == () and report.unexplained == ()
    assert report.state == "COMPLETE"
    assert report.contribution.inbound_freight_allocated == "0"


def test_fixed_seed_two_runs_give_identical_hashes() -> None:
    def run(seed: int) -> dto.ReconciliationReport:
        lines = list(_lines())
        costs = list(support.cost_records())
        shipments = [
            _shipment("SHIP-MODE", "value", "120", _mode_entries()),
            _shipment(
                "SHIP-X",
                "quantity",
                "60",
                (
                    ("shop-b/sku-b1", 1, "1", "0.1", "100"),
                    ("shop-b/sku-x", 2, "1", "0.1", "200"),
                ),
            ),
        ]
        rng = r5_golden.Lcg(seed)
        lines = _shuffled(lines, rng)
        costs = _shuffled(costs, rng)
        shipments = _shuffled(shipments, rng)
        return _reconcile(tuple(shipments), lines=tuple(lines), costs=tuple(costs))

    first = run(51001)
    second = run(51001)

    def canonical(report: dto.ReconciliationReport) -> str:
        return hashlib.sha256(canonical_bytes(report.model_dump(mode="json"))).hexdigest()

    assert first == second
    assert canonical(first) == canonical(second)
    # P3-4：canonical SHA 固定于 scripts/r5_golden.RECONCILIATION_REPORT_SHA256，
    # 并写入 tests/fixtures/r5/manifest.json；实现漂移必须显式更新常量并经复核。
    assert canonical(first) == r5_golden.RECONCILIATION_REPORT_SHA256


def _row(**overrides: object) -> dto.ReconciliationRow:
    payload: dict[str, object] = {
        "sku_key": "shop-b/sku-b1",
        "state": "COMPLETE",
        "net_sales": "100",
        "marketplace_fees": "0",
        "cogs": "50",
        "inbound_freight": "10",
        "contribution": "40",
        "sources": (),
        "unexplained": (),
    }
    payload.update(overrides)
    return dto.ReconciliationRow.model_validate(payload)


def test_complete_row_rejects_a_wrong_contribution() -> None:
    with pytest.raises(ValidationError):
        _row(contribution="41")


def test_partial_row_requires_a_locator() -> None:
    with pytest.raises(ValidationError):
        _row(
            state="PARTIAL",
            contribution=None,
            cogs=None,
            inbound_freight="10",
            unexplained=(),
        )
    row = _row(
        state="PARTIAL",
        contribution=None,
        cogs=None,
        inbound_freight="10",
        unexplained=("cogs:shop-b/sku-b1",),
    )
    assert row.unexplained == ("cogs:shop-b/sku-b1",)


def test_unknown_row_cannot_carry_revenue() -> None:
    with pytest.raises(ValidationError):
        _row(
            state="UNKNOWN",
            net_sales="100",
            cogs=None,
            contribution=None,
            unexplained=("freight:SHIP-X:shop-b/sku-b1",),
        )


def test_golden_shop_a_reconcile_explains_the_missing_cost() -> None:
    report = _reconcile(tuple(support.shipment_records()), shop="shop-a", currency="TWD")
    assert report.state == "PARTIAL"
    assert report.contribution.known_subtotal == "3500"
    by_sku = {row.sku_key: row for row in report.rows}
    assert by_sku["shop-a/sku-a1"].contribution == "390"
    assert by_sku["shop-a/sku-a2"].contribution == "-340"
    assert by_sku["shop-a/sku-a3"].state == "PARTIAL"
    assert by_sku["shop-a/sku-a3"].cogs is None
    assert report.unexplained == ("cogs:shop-a/sku-a3",)


def _sale_line(position: int, sku_key: str) -> dto.SettlementLine:
    return dto.SettlementLine(
        row=2,
        transaction_id=f"TXN-R{position:04d}",
        shop_key="shop-b",
        sku=sku_key.split("/", 1)[1].upper(),
        sku_key=sku_key,
        fee_code="sale",
        quantity=1,
        amount="10",
        currency="CNY",
        occurred_at=datetime(2026, 10, 10, 2, tzinfo=UTC),
        source_ref=dto.CostSourceRef(kind="imported_synthetic", file_digest=DIGEST, row=2),
    )


def _fee_line(position: int, sku_key: str) -> dto.SettlementLine:
    return dto.SettlementLine(
        row=2,
        transaction_id=f"TXN-F{position:04d}",
        shop_key="shop-b",
        sku=sku_key.split("/", 1)[1].upper(),
        sku_key=sku_key,
        fee_code="commission",
        quantity=0,
        amount="-1",
        currency="CNY",
        occurred_at=datetime(2026, 10, 10, 2, tzinfo=UTC),
        source_ref=dto.CostSourceRef(kind="imported_synthetic", file_digest=DIGEST, row=2),
    )


def _cost(sku_key: str) -> dto.CostRecord:
    return dto.CostRecord(
        sku_key=sku_key,
        unit_cost="1",
        currency="CNY",
        basis="imported_synthetic",
        source_ref=dto.CostSourceRef(kind="imported_synthetic", file_digest=DIGEST, row=2),
    )


def _row_case(count: int) -> dto.ReconciliationReport:
    lines = tuple(_sale_line(position, f"shop-b/sku-{position:04d}") for position in range(count))
    costs = tuple(_cost(line.sku_key) for line in lines)
    return _reconcile(lines=lines, costs=costs)


def test_report_rows_limit_is_enforced_as_a_domain_error() -> None:
    report = _row_case(500)
    assert len(report.rows) == 500 and report.state == "COMPLETE"
    with pytest.raises(dto.LedgerRejected) as caught:
        _row_case(501)
    assert caught.value.code == "REPORT_TOO_LARGE"


def test_row_source_limit_is_enforced_as_a_domain_error() -> None:
    at_limit = tuple(_sale_line(position, "shop-b/sku-big") for position in range(999))
    report = _reconcile(lines=at_limit, costs=(_cost("shop-b/sku-big"),))
    assert len(report.rows) == 1 and len(report.rows[0].sources) == 1000
    over = tuple(_sale_line(position, "shop-b/sku-big") for position in range(1000))
    with pytest.raises(dto.LedgerRejected) as caught:
        _reconcile(lines=over, costs=(_cost("shop-b/sku-big"),))
    assert caught.value.code == "REPORT_TOO_LARGE"


def test_row_unexplained_limit_is_enforced_as_a_domain_error() -> None:
    at_limit = tuple(_fee_line(position, "shop-b/sku-fee") for position in range(100))
    report = _reconcile(lines=at_limit, costs=())
    assert report.rows[0].state == "UNKNOWN"
    assert len(report.rows[0].unexplained) == 100
    over = tuple(_fee_line(position, "shop-b/sku-fee") for position in range(101))
    with pytest.raises(dto.LedgerRejected) as caught:
        _reconcile(lines=over, costs=())
    assert caught.value.code == "REPORT_TOO_LARGE"


def test_report_unexplained_limit_is_enforced_as_a_domain_error() -> None:
    def fee_case(counts: tuple[int, ...]) -> tuple[dto.SettlementLine, ...]:
        lines: list[dto.SettlementLine] = []
        counter = 0
        for position, count in enumerate(counts):
            sku_key = f"shop-b/sku-f{position:02d}"
            for _ in range(count):
                lines.append(_fee_line(counter, sku_key))
                counter += 1
        return tuple(lines)

    at_limit = fee_case((100, 100, 100, 100, 100))
    report = _reconcile(lines=at_limit, costs=())
    assert len(report.rows) == 5 and len(report.unexplained) == 500
    over = fee_case((100, 100, 100, 100, 100, 1))
    with pytest.raises(dto.LedgerRejected) as caught:
        _reconcile(lines=over, costs=())
    assert caught.value.code == "REPORT_TOO_LARGE"


def test_unallocated_limit_is_enforced_as_a_domain_error() -> None:
    def blocked(count: int) -> tuple[dto.ShipmentRecord, ...]:
        return tuple(
            _shipment(
                f"SHIP-Z{position:03d}",
                "billed_weight",
                "10",
                ((f"shop-b/sku-z{position:03d}", 1, "0", "0", "100"),),
            )
            for position in range(count)
        )

    report = _reconcile(blocked(100), lines=(), costs=())
    assert len(report.unallocated) == 100 and report.state == "UNKNOWN"
    with pytest.raises(dto.LedgerRejected) as caught:
        _reconcile(blocked(101), lines=(), costs=())
    assert caught.value.code == "REPORT_TOO_LARGE"


def test_fee_refs_overflow_is_report_too_large() -> None:
    # 累积 >1000 个 fee 引用（对应 ≤500 行/文件的多份已提交结算）必须在构造
    # ProfitContribution 时按领域码拒绝，而不是冒泡 pydantic ValidationError。
    lines = tuple(_fee_line(position, "shop-b/sku-fee") for position in range(1001))
    with pytest.raises(dto.LedgerRejected) as caught:
        _reconcile(lines=lines, costs=())
    assert caught.value.code == "REPORT_TOO_LARGE"


def test_five_hundred_one_no_cost_skus_is_report_too_large() -> None:
    lines = tuple(_sale_line(position, f"shop-b/sku-{position:04d}") for position in range(501))
    with pytest.raises(dto.LedgerRejected) as caught:
        _reconcile(lines=lines, costs=())
    assert caught.value.code == "REPORT_TOO_LARGE"


def test_component_limit_before_report_construction_is_report_too_large() -> None:
    # 500 个无成本 SKU + 1 个整项未知的头程分量 = 501 个 unknown_components：
    # 行数不超限，嵌套上限必须在 reconcile 内映射为 REPORT_TOO_LARGE。
    lines = tuple(_sale_line(position, f"shop-b/sku-{position:04d}") for position in range(500))
    zero = _shipment(
        "SHIP-ZERO",
        "billed_weight",
        "50",
        (("shop-b/sku-0000", 1, "0", "0", "100"),),
    )
    with pytest.raises(dto.LedgerRejected) as caught:
        _reconcile(lines=lines, costs=(), shipments=(zero,))
    assert caught.value.code == "REPORT_TOO_LARGE"
