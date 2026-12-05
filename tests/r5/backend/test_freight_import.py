"""A6a：freight_batch 导入预览、分组一致性、provenance 与既有分摊合同衔接。"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from commerceops.application.r5 import compute
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.identity import IdentityIndex
from commerceops.application.r5.ledger import group_shipments, preview_freight_batch

from tests.r5.backend import support, xlsx_support

pytestmark = pytest.mark.offline
HEADER = (
    "shipment_id,sku,quantity,weight_kg,volume_m3,goods_value,freight_total,"
    "currency,occurred_at,allocation_basis,provenance,reference_id,retrieved_at\n"
)


def _wide_index(count: int) -> IdentityIndex:
    return IdentityIndex(
        tuple(
            dto.ListingRecord(
                shop_key="shop-a",
                listing_id=f"L-WIDE{position}",
                sku=f"SKU-WIDE{position}",
                title=f"Wide {position}",
                currency="TWD",
            )
            for position in range(count)
        )
    )


def _wide_rows(positions: range) -> bytes:
    rows = "".join(
        f"SHIP-BIG,SKU-WIDE{position},1,1,0.01,100,30,TWD,"
        f"2026-10-20T03:00:00Z,quantity,imported,,\n"
        for position in positions
    )
    return (HEADER + rows).encode()


def _preview(
    data: bytes,
    *,
    shop: str = "shop-a",
    mapping: dto.FreightBatchColumnMapping | None = None,
    existing: frozenset[str] = frozenset(),
    file_format: str = "csv",
    supersede: bool = False,
) -> dto.FreightBatchPreview:
    return preview_freight_batch(
        data,
        shop_key=shop,
        file_format=file_format,  # type: ignore[arg-type]
        mapping=mapping if mapping is not None else support.FREIGHT_MAPPING,
        index=support.index(),
        existing_freight_keys=existing,
        supersede=supersede,
    )


def test_golden_freight_preview_is_ready() -> None:
    preview = _preview(support.freight_import())
    assert preview.kind == "freight_batch"
    assert preview.state == "READY" and preview.confirmable
    assert preview.issue_count == 0 and preview.row_count == 4
    assert [(line.shipment_id, line.sku_key, line.quantity) for line in preview.lines] == [
        ("SHIP-100", "shop-a/sku-a1", 10),
        ("SHIP-100", "shop-a/sku-a2", 20),
        ("SHIP-101", "shop-a/sku-a1", 10),
        ("SHIP-101", "shop-a/sku-a2", 10),
    ]
    assert preview.lines[0].freight_key == "SHIP-100|shop-a/sku-a1"
    assert preview.lines[0].source_ref.kind == "imported_synthetic"
    manual = preview.lines[3]
    assert manual.provenance == "manual"
    assert manual.source_ref.kind == "manual"
    assert manual.source_ref.reference_id == "MAN-SHIP-101"
    assert preview.job_digest == _preview(support.freight_import()).job_digest


def test_grouped_shipments_feed_the_existing_allocation_contract() -> None:
    shipments = group_shipments(_preview(support.freight_import()).lines)
    assert [shipment.shipment_id for shipment in shipments] == ["SHIP-100", "SHIP-101"]
    quantity, weight = shipments
    assert (quantity.mode, quantity.freight_total) == ("quantity", "300")
    assert [(line.sku_key, line.quantity, line.weight_kg) for line in quantity.lines] == [
        ("shop-a/sku-a1", 10, "2.5"),
        ("shop-a/sku-a2", 20, "2.5"),
    ]
    allocation = compute.allocate_freight(quantity)
    assert [(line.sku_key, line.amount) for line in allocation.allocations] == [
        ("shop-a/sku-a1", "100"),
        ("shop-a/sku-a2", "200"),
    ]
    assert allocation.residual == "0"
    weighted = compute.allocate_freight(weight)
    assert [(line.sku_key, line.amount) for line in weighted.allocations] == [
        ("shop-a/sku-a1", "112.5"),
        ("shop-a/sku-a2", "187.5"),
    ]
    assert sum(
        (dto.parse_amount(line.amount) for line in weighted.allocations), Decimal(0)
    ) == Decimal(300)


def test_freight_mapping_absent_discovers_headers_only() -> None:
    preview = preview_freight_batch(
        support.freight_import(),
        shop_key="shop-a",
        file_format="csv",
        mapping=None,
        index=support.index(),
    )
    assert preview.state == "DISCOVERED" and not preview.confirmable
    assert preview.row_count == 4 and preview.lines == ()
    assert preview.headers[0] == "shipment_id"


def test_freight_rows_report_fixed_codes() -> None:
    data = (
        HEADER
        + "BAD SHIP,SKU-A1,10,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
        + "SHIP-X,SKU-ZZ,10,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
        + "SHIP-X,SKU-X,10,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
        + "SHIP-X,SKU-A1,0,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
        + "SHIP-X,SKU-A1,10,-1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
        + "SHIP-X,SKU-A1,10,1,0.01,100,30,CNY,2026-10-20T03:00:00Z,quantity,imported,,\n"
        + "SHIP-X,SKU-A1,10,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,cubic,imported,,\n"
        + "SHIP-X,SKU-A1,10,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,reference,,\n"
        + "SHIP-X,SKU-A1,10,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,manual,,\n"
        + "SHIP-X,SKU-A1,10,1,0.01,100,30,TWD,2026-13-01T03:00:00Z,quantity,imported,,\n"
    ).encode()
    preview = _preview(data)
    assert preview.state == "INVALID" and preview.lines == ()
    codes = {issue.code for issue in preview.issues}
    assert {
        "INVALID_SHIPMENT_ID",
        "UNKNOWN_SKU",
        "CROSS_SHOP_SKU",
        "INVALID_QUANTITY",
        "INVALID_AMOUNT",
        "CURRENCY_MISMATCH",
        "INVALID_MODE",
        "INVALID_PROVENANCE",
        "MANUAL_FIELDS_MISSING",
        "INVALID_TIMESTAMP",
    } <= codes


def test_shipment_field_conflict_inside_file_is_rejected() -> None:
    data = (
        HEADER
        + "SHIP-C,SKU-A1,10,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
        + "SHIP-C,SKU-A2,10,1,0.01,100,31,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
    ).encode()
    preview = _preview(data)
    assert preview.state == "INVALID"
    assert [issue.code for issue in preview.issues] == ["SHIPMENT_CONFLICT"]


def test_duplicate_and_existing_freight_keys_are_rejected() -> None:
    duplicate = (
        HEADER
        + "SHIP-D,SKU-A1,10,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
        + "SHIP-D,SKU-A1,10,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
    ).encode()
    preview = _preview(duplicate)
    assert preview.state == "INVALID"
    assert [issue.code for issue in preview.issues] == ["DUPLICATE_FREIGHT_LINE"]
    existing = _preview(
        (
            HEADER + "SHIP-E,SKU-A1,10,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
        ).encode(),
        existing=frozenset({"SHIP-E|shop-a/sku-a1"}),
    )
    assert existing.state == "INVALID"
    assert [issue.code for issue in existing.issues] == ["FREIGHT_LINE_EXISTS"]


def test_freight_xlsx_and_csv_are_equivalent() -> None:
    header = [
        "shipment_id",
        "sku",
        "quantity",
        "weight_kg",
        "volume_m3",
        "goods_value",
        "freight_total",
        "currency",
        "occurred_at",
        "allocation_basis",
        "provenance",
        "reference_id",
        "retrieved_at",
    ]
    rows = [
        header,
        [
            "SHIP-X",
            "SKU-A1",
            "10",
            "2.5",
            "0.01",
            "800",
            "300",
            "TWD",
            "2026-10-20T03:00:00Z",
            "quantity",
            "imported",
            "",
            "",
        ],
    ]
    csv_data = (
        HEADER + "SHIP-X,SKU-A1,10,2.5,0.01,800,300,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
    ).encode()
    from_csv = _preview(csv_data)
    from_xlsx = _preview(xlsx_support.workbook(rows), file_format="xlsx")
    assert from_csv.state == "READY" and from_xlsx.state == "READY"
    assert from_csv.file_digest != from_xlsx.file_digest
    assert [
        (line.shipment_id, line.sku_key, line.quantity, line.freight_key) for line in from_csv.lines
    ] == [
        (line.shipment_id, line.sku_key, line.quantity, line.freight_key)
        for line in from_xlsx.lines
    ]


def test_inconsistent_grouping_is_rejected_by_the_pure_helper() -> None:
    line = _preview(
        (
            HEADER + "SHIP-G,SKU-A1,10,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
        ).encode()
    ).lines[0]
    other = line.model_copy(update={"freight_total": "31"})
    with pytest.raises(dto.LedgerRejected) as caught:
        group_shipments((line, other))
    assert caught.value.code == "LEDGER_CONFLICT"


def test_freight_manual_source_carries_entry_time() -> None:
    line = _preview(support.freight_import()).lines[3]
    assert line.source_ref.retrieved_at == datetime(2026, 10, 23, tzinfo=UTC)
    assert line.occurred_at == datetime(2026, 10, 22, 3, tzinfo=UTC)


def test_shipment_with_more_than_100_skus_is_rejected_at_preview() -> None:
    index = _wide_index(101)
    control = preview_freight_batch(
        _wide_rows(range(100)),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.FREIGHT_MAPPING,
        index=index,
    )
    assert control.state == "READY" and len(control.lines) == 100
    preview = preview_freight_batch(
        _wide_rows(range(101)),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.FREIGHT_MAPPING,
        index=index,
    )
    assert preview.state == "INVALID" and preview.lines == ()
    assert [issue.code for issue in preview.issues] == ["SHIPMENT_TOO_LARGE"]


def _wide_line(position: int) -> dto.FreightBatchLine:
    sku_key = f"shop-a/sku-wide{position}"
    return dto.FreightBatchLine(
        row=position + 2,
        shop_key="shop-a",
        sku=f"SKU-WIDE{position}",
        sku_key=sku_key,
        shipment_id="SHIP-BIG",
        quantity=1,
        weight_kg="1",
        volume_m3="0.01",
        goods_value="100",
        freight_total="30",
        currency="TWD",
        allocation_basis="quantity",
        provenance="imported",
        occurred_at=datetime(2026, 10, 20, 3, tzinfo=UTC),
        freight_key=f"SHIP-BIG|{sku_key}",
        source_ref=dto.CostSourceRef(
            kind="imported_synthetic", row=position + 2, file_digest="a" * 64
        ),
    )


def test_group_shipments_rejects_more_than_100_skus_with_a_domain_error() -> None:
    control = group_shipments(tuple(_wide_line(position) for position in range(100)))
    assert len(control) == 1 and len(control[0].lines) == 100
    with pytest.raises(dto.LedgerRejected) as caught:
        group_shipments(tuple(_wide_line(position) for position in range(101)))
    assert caught.value.code == "SHIPMENT_TOO_LARGE"


def test_existing_freight_key_requires_explicit_supersede() -> None:
    data = (
        HEADER + "SHIP-E,SKU-A1,12,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,quantity,imported,,\n"
    ).encode()
    existing = frozenset({"SHIP-E|shop-a/sku-a1"})
    blocked = _preview(data, existing=existing)
    assert blocked.state == "INVALID" and blocked.lines == ()
    assert [issue.code for issue in blocked.issues] == ["FREIGHT_LINE_EXISTS"]
    correction = _preview(data, existing=existing, supersede=True)
    assert correction.state == "READY" and correction.issue_count == 0
    assert [line.quantity for line in correction.lines] == [12]


def test_blank_allocation_mode_is_rejected_not_inferred() -> None:
    data = (
        HEADER + "SHIP-M,SKU-A1,10,1,0.01,100,30,TWD,2026-10-20T03:00:00Z,,imported,,\n"
    ).encode()
    preview = _preview(data)
    assert preview.state == "INVALID" and preview.lines == ()
    assert [issue.code for issue in preview.issues] == ["INVALID_MODE"]


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("quantity", ("30", "90")),
        ("billed_weight", ("40", "80")),
        ("billed_volume", ("30", "90")),
        ("value", ("30", "90")),
    ],
)
def test_each_mode_from_import_content_drives_allocation(
    mode: str, expected: tuple[str, str]
) -> None:
    data = (
        HEADER
        + f"SHIP-MODE,SKU-A1,1,1,0.1,100,120,TWD,2026-10-20T03:00:00Z,{mode},imported,,\n"
        + f"SHIP-MODE,SKU-A2,3,2,0.3,300,120,TWD,2026-10-20T03:00:00Z,{mode},imported,,\n"
    ).encode()
    preview = _preview(data)
    assert preview.state == "READY"
    shipments = group_shipments(preview.lines)
    assert [shipment.mode for shipment in shipments] == [mode]
    allocation = compute.allocate_freight(shipments[0])
    assert [(line.sku_key, line.amount) for line in allocation.allocations] == [
        ("shop-a/sku-a1", expected[0]),
        ("shop-a/sku-a2", expected[1]),
    ]
    assert allocation.residual == "0"
    assert sum(
        (dto.parse_amount(line.amount) for line in allocation.allocations), Decimal(0)
    ) == Decimal(120)
