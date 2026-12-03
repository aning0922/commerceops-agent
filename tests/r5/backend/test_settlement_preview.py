"""G-A2-1 预览面：映射、逐行校验、跨店/重复阻断、CSV 与 XLSX 等价。"""

import pytest
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.ledger import preview_settlement
from pydantic import ValidationError

from tests.r5.backend import support, xlsx_support

pytestmark = pytest.mark.offline
HEADER = "transaction_id,sku,fee_code,quantity,amount,currency,occurred_at\n"


def _preview(
    data: bytes,
    *,
    shop: str = "shop-a",
    mapping: dto.SettlementColumnMapping | None = None,
    existing: frozenset[tuple[str, str]] = frozenset(),
    file_format: str = "csv",
) -> dto.SettlementPreview:
    return preview_settlement(
        data,
        shop_key=shop,
        file_format=file_format,  # type: ignore[arg-type]
        mapping=mapping if mapping is not None else support.MAPPING,
        index=support.index(),
        existing_ledger_keys=existing,
    )


def test_golden_shop_a_preview_is_ready() -> None:
    preview = _preview(support.settlement("shop-a-2026-10.csv"))
    assert preview.state == "READY"
    assert preview.confirmable
    assert preview.issue_count == 0 and preview.issues == ()
    assert preview.row_count == 6
    assert len(preview.lines) == 6
    assert preview.mapping == support.MAPPING
    assert preview.headers == (
        "transaction_id",
        "sku",
        "fee_code",
        "quantity",
        "amount",
        "currency",
        "occurred_at",
    )
    keys = {(line.transaction_id, line.fee_code) for line in preview.lines}
    assert keys == {
        ("TXN-A-001", "sale"),
        ("TXN-A-001", "commission"),
        ("TXN-A-002", "sale"),
        ("TXN-A-002", "fulfillment"),
        ("TXN-A-003", "sale"),
        ("TXN-A-004", "refund"),
    }
    refund = next(line for line in preview.lines if line.fee_code == "refund")
    assert (refund.quantity, refund.amount, refund.sku_key) == (-1, "-150", "shop-a/sku-a1")
    assert [line.row for line in preview.lines] == sorted(line.row for line in preview.lines)
    assert preview.job_digest == _preview(support.settlement("shop-a-2026-10.csv")).job_digest
    assert (
        preview.job_digest
        != _preview(support.settlement("shop-b-2026-10.csv"), shop="shop-b").job_digest
    )


def test_cross_shop_settlement_is_rejected_with_reason() -> None:
    preview = _preview(support.settlement("shop-a-cross-shop.csv"))
    assert preview.state == "INVALID" and not preview.confirmable
    assert preview.lines == ()
    codes = {(issue.code, issue.column, issue.detail) for issue in preview.issues}
    assert ("CROSS_SHOP_SKU", "sku", "shop-b") in codes


def test_mapping_absent_discovers_headers_only() -> None:
    preview = preview_settlement(
        support.settlement("shop-a-2026-10.csv"),
        shop_key="shop-a",
        file_format="csv",
        mapping=None,
        index=support.index(),
    )
    assert preview.state == "DISCOVERED" and not preview.confirmable
    assert preview.row_count == 6 and preview.lines == ()
    assert preview.headers[0] == "transaction_id"


def test_missing_mapped_column_is_reported() -> None:
    mapping = support.MAPPING.model_copy(update={"amount": "total"})
    preview = _preview(support.settlement("shop-a-2026-10.csv"), mapping=mapping)
    assert preview.state == "INVALID"
    assert [(issue.code, issue.column) for issue in preview.issues] == [
        ("MAPPING_COLUMN_MISSING", "total")
    ]


def test_duplicate_ledger_key_inside_file_is_rejected() -> None:
    data = (
        HEADER
        + "TXN-1,SKU-A1,sale,1,100,TWD,2026-10-05T02:00:00Z\n"
        + "TXN-1,SKU-A1,sale,1,100,TWD,2026-10-05T02:00:00Z\n"
    ).encode()
    preview = _preview(data)
    assert preview.state == "INVALID"
    assert [issue.code for issue in preview.issues] == ["DUPLICATE_LEDGER_KEY"]


def test_existing_ledger_key_is_rejected() -> None:
    data = (HEADER + "TXN-9,SKU-A1,sale,1,100,TWD,2026-10-05T02:00:00Z\n").encode()
    preview = _preview(data, existing=frozenset({("TXN-9", "sale")}))
    assert preview.state == "INVALID"
    assert [issue.code for issue in preview.issues] == ["LEDGER_KEY_EXISTS"]


def test_invalid_rows_report_fixed_codes() -> None:
    data = (
        HEADER
        + "TXN-1,SKU-A1,gift,1,100,TWD,2026-10-05T02:00:00Z\n"
        + "TXN-2,SKU-ZZ,sale,1,100,TWD,2026-10-05T02:00:00Z\n"
        + "TXN-3,SKU-A1,sale,1,100,CNY,2026-10-05T02:00:00Z\n"
        + "TXN-4,SKU-A1,sale,1,100,TWD,2026-13-01T02:00:00Z\n"
        + "TXN-5,SKU-A1,sale,0,100,TWD,2026-10-05T02:00:00Z\n"
        + "TXN-6,SKU-A1,sale,1,=1+1,TWD,2026-10-05T02:00:00Z\n"
    ).encode()
    preview = _preview(data)
    assert preview.state == "INVALID"
    codes = {issue.code for issue in preview.issues}
    assert {
        "INVALID_FEE_CODE",
        "UNKNOWN_SKU",
        "CURRENCY_MISMATCH",
        "INVALID_TIMESTAMP",
        "INVALID_QUANTITY",
        "FORMULA_REJECTED",
    } <= codes


def test_empty_data_is_rejected() -> None:
    preview = _preview(HEADER.encode())
    assert preview.state == "INVALID"
    assert [issue.code for issue in preview.issues] == ["EMPTY_DATA"]


def test_undecodable_file_returns_fixed_reason() -> None:
    preview = _preview(b"\xff\xfe\x00\x01")
    assert preview.state == "INVALID"
    assert [issue.code for issue in preview.issues] == ["FILE_REJECTED"]
    assert preview.issues[0].detail == "CSV_ENCODING"


def test_xlsx_and_csv_are_equivalent() -> None:
    rows = [
        ["transaction_id", "sku", "fee_code", "quantity", "amount", "currency", "occurred_at"],
        ["TXN-X-1", "SKU-A1", "sale", "3", "450", "TWD", "2026-10-05T02:00:00Z"],
        ["TXN-X-1", "SKU-A1", "commission", "0", "-45", "TWD", "2026-10-05T02:00:00Z"],
    ]
    csv_data = (
        HEADER
        + "TXN-X-1,SKU-A1,sale,3,450,TWD,2026-10-05T02:00:00Z\n"
        + "TXN-X-1,SKU-A1,commission,0,-45,TWD,2026-10-05T02:00:00Z\n"
    ).encode()
    from_csv = _preview(csv_data)
    from_xlsx = _preview(xlsx_support.workbook(rows), file_format="xlsx")
    assert from_csv.state == "READY" and from_xlsx.state == "READY"

    def normalized(preview: dto.SettlementPreview) -> list[tuple[object, ...]]:
        return [
            (
                line.row,
                line.transaction_id,
                line.sku_key,
                line.fee_code,
                line.quantity,
                line.amount,
                line.currency,
                line.occurred_at,
            )
            for line in preview.lines
        ]

    assert normalized(from_csv) == normalized(from_xlsx)
    assert from_csv.file_digest != from_xlsx.file_digest


def test_mapping_rejects_duplicate_columns() -> None:
    with pytest.raises(ValidationError):
        dto.SettlementColumnMapping(
            transaction_id="x",
            sku="x",
            fee_code="fee_code",
            amount="amount",
            currency="currency",
            occurred_at="occurred_at",
        )
