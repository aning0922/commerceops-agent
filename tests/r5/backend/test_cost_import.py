"""A6a：sku_cost 导入预览、逐项 provenance（D-Q03）与合同扩展。"""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from commerceops.application.r5 import compute
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.ledger import preview_settlement, preview_sku_cost
from pydantic import ValidationError

from tests.r5.backend import support, xlsx_support

pytestmark = pytest.mark.offline
HEADER = (
    "sku,unit_cost,currency,provenance,effective_from,effective_to,"
    "reference_id,source_url,retrieved_at,policy_version\n"
)


def _preview(
    data: bytes,
    *,
    shop: str = "shop-a",
    mapping: dto.SkuCostColumnMapping | None = None,
    existing: frozenset[str] = frozenset(),
    file_format: str = "csv",
    supersede: bool = False,
) -> dto.SkuCostPreview:
    return preview_sku_cost(
        data,
        shop_key=shop,
        file_format=file_format,  # type: ignore[arg-type]
        mapping=mapping if mapping is not None else support.COST_MAPPING,
        index=support.index(),
        existing_cost_keys=existing,
        supersede=supersede,
    )


def test_golden_cost_preview_is_ready_with_per_item_provenance() -> None:
    preview = _preview(support.cost_import())
    assert preview.kind == "sku_cost"
    assert preview.state == "READY" and preview.confirmable
    assert preview.issue_count == 0 and preview.issues == ()
    assert preview.row_count == 3 and len(preview.lines) == 3
    imported, reference, manual = preview.lines
    assert (imported.sku_key, imported.provenance, imported.basis) == (
        "shop-a/sku-a1",
        "imported",
        "imported_synthetic",
    )
    assert imported.cost_key == "shop-a/sku-a1|imported_synthetic||"
    assert imported.source_ref.kind == "imported_synthetic"
    assert imported.effective_from is None and imported.effective_to is None
    assert (reference.provenance, reference.basis) == ("reference", "reference_rate")
    assert reference.effective_from == date(2026, 1, 1)
    assert reference.effective_to == date(2026, 12, 31)
    assert reference.cost_key == "shop-a/sku-a1|reference_rate|2026-01-01|2026-12-31"
    assert reference.source_ref.reference_id == "RATE-A1-PURCHASE"
    assert reference.source_ref.effective_from == date(2026, 1, 1)
    assert (manual.provenance, manual.basis) == ("manual", "manual")
    assert manual.unit_cost == "120.5"
    assert manual.source_ref.kind == "manual"
    assert manual.source_ref.reference_id == "MAN-A2-2026-10"
    assert manual.source_ref.retrieved_at == datetime(2026, 10, 2, tzinfo=UTC)
    assert preview.job_digest == _preview(support.cost_import()).job_digest
    variant = support.cost_import().replace(b"SKU-A1,80", b"SKU-A1,81")
    assert _preview(variant).job_digest != preview.job_digest


def test_cost_mapping_absent_discovers_headers_only() -> None:
    preview = preview_sku_cost(
        support.cost_import(),
        shop_key="shop-a",
        file_format="csv",
        mapping=None,
        index=support.index(),
    )
    assert preview.state == "DISCOVERED" and not preview.confirmable
    assert preview.row_count == 3 and preview.lines == ()
    assert preview.headers[0] == "sku"


def test_cost_rows_report_fixed_codes() -> None:
    data = (
        HEADER
        + "SKU-ZZ,10,TWD,imported,,,,,,\n"
        + "SKU-X,10,TWD,imported,,,,,,\n"
        + "SKU-A1,-5,TWD,imported,,,,,,\n"
        + "SKU-A1,10,CNY,imported,,,,,,\n"
        + "SKU-A1,10,TWD,gift,,,,,,\n"
        + "SKU-A1,10,TWD,reference,2026-01-01,2026-12-31,,,,\n"
        + "SKU-A1,10,TWD,imported,2026-01-01,2026-12-31,,,,\n"
        + "SKU-A1,10,TWD,manual,,,,,,\n"
        + "SKU-A1,10,TWD,reference,2026-13-01,2026-12-31,R,https://x.invalid/r,"
        "2026-10-01T00:00:00Z,v1\n"
    ).encode()
    preview = _preview(data)
    assert preview.state == "INVALID" and preview.lines == ()
    codes = {issue.code for issue in preview.issues}
    assert {
        "UNKNOWN_SKU",
        "CROSS_SHOP_SKU",
        "INVALID_AMOUNT",
        "CURRENCY_MISMATCH",
        "INVALID_PROVENANCE",
        "REFERENCE_FIELDS_MISSING",
        "HISTORICAL_WINDOW_FORBIDDEN",
        "MANUAL_FIELDS_MISSING",
        "INVALID_DATE",
    } <= codes


def test_duplicate_cost_key_inside_file_is_rejected() -> None:
    data = (HEADER + "SKU-A1,80,TWD,imported,,,,,,\n" + "SKU-A1,85,TWD,imported,,,,,,\n").encode()
    preview = _preview(data)
    assert preview.state == "INVALID"
    assert [issue.code for issue in preview.issues] == ["DUPLICATE_COST_KEY"]


def test_existing_cost_key_is_rejected() -> None:
    data = HEADER + "SKU-A1,80,TWD,imported,,,,,,\n"
    preview = _preview(data.encode(), existing=frozenset({"shop-a/sku-a1|imported_synthetic||"}))
    assert preview.state == "INVALID"
    assert [issue.code for issue in preview.issues] == ["COST_KEY_EXISTS"]


def test_cost_xlsx_and_csv_are_equivalent() -> None:
    rows = [
        [
            "sku",
            "unit_cost",
            "currency",
            "provenance",
            "effective_from",
            "effective_to",
            "reference_id",
            "source_url",
            "retrieved_at",
            "policy_version",
        ],
        ["SKU-A1", "80", "TWD", "imported", "", "", "", "", "", ""],
        [
            "SKU-A2",
            "120.5",
            "TWD",
            "manual",
            "",
            "",
            "MAN-A2-2026-10",
            "",
            "2026-10-02T00:00:00Z",
            "",
        ],
    ]
    csv_data = (
        HEADER
        + "SKU-A1,80,TWD,imported,,,,,,\n"
        + "SKU-A2,120.5,TWD,manual,,,MAN-A2-2026-10,,2026-10-02T00:00:00Z,\n"
    ).encode()
    from_csv = _preview(csv_data)
    from_xlsx = _preview(xlsx_support.workbook(rows), file_format="xlsx")
    assert from_csv.state == "READY" and from_xlsx.state == "READY"

    def normalized(preview: dto.SkuCostPreview) -> list[tuple[object, ...]]:
        return [
            (line.row, line.sku_key, line.unit_cost, line.provenance, line.basis)
            for line in preview.lines
        ]

    assert normalized(from_csv) == normalized(from_xlsx)
    assert from_csv.file_digest != from_xlsx.file_digest


def test_same_bytes_have_kind_independent_digests() -> None:
    hybrid = (
        b"sku,unit_cost,currency,provenance,effective_from,effective_to,"
        b"reference_id,source_url,retrieved_at,policy_version,shipment_id,quantity,"
        b"weight_kg,volume_m3,goods_value,freight_total,occurred_at,allocation_basis\n"
        b"SKU-A1,80,TWD,imported,,,,,,,SHIP-H,10,2.5,0.01,800,300,"
        b"2026-10-20T03:00:00Z,quantity\n"
    )
    cost = _preview(hybrid)
    from commerceops.application.r5.ledger import preview_freight_batch

    freight = preview_freight_batch(
        hybrid,
        shop_key="shop-a",
        file_format="csv",
        mapping=support.FREIGHT_MAPPING,
        index=support.index(),
    )
    assert cost.state == "READY" and freight.state == "READY"
    assert cost.file_digest == freight.file_digest
    assert cost.job_digest != freight.job_digest
    assert (cost.kind, freight.kind) == ("sku_cost", "freight_batch")


def test_manual_basis_flows_into_partial_contribution() -> None:
    records = (
        dto.CostRecord(
            sku_key="shop-a/sku-a1",
            unit_cost="80",
            currency="TWD",
            basis="manual",
            source_ref=dto.CostSourceRef(
                kind="manual",
                reference_id="MAN-A1-2026-10",
                retrieved_at=datetime(2026, 10, 1, tzinfo=UTC),
                row=2,
            ),
        ),
    )
    lines = preview_settlement(
        support.settlement("shop-a-2026-10.csv"),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.MAPPING,
        index=support.index(),
    ).lines
    result = compute.contribution(
        shop_key="shop-a",
        period_from=support.PERIOD_FROM,
        period_to=support.PERIOD_TO,
        timezone="Asia/Taipei",
        currency="TWD",
        lines=lines,
        costs=records,
        allocations=(),
    )
    assert result.completeness == "PARTIAL"
    assert result.contribution is None and result.cogs is None
    assert result.unknown_components == ("cogs:shop-a/sku-a2", "cogs:shop-a/sku-a3")
    assert result.net_sales == "4250" and result.marketplace_fees == "150"
    assert result.known_subtotal == "4100"
    purchases = [ref for ref in result.cost_basis_refs if ref.cost_kind == "purchase"]
    assert [(ref.basis, ref.amount) for ref in purchases] == [("manual", "720")]
    assert {entry.kind: entry.count for entry in result.provenance_summary} == {
        "manual": 1,
        "settlement_row": 2,
    }


def test_manual_source_ref_requires_entry_fields() -> None:
    with pytest.raises(ValidationError):
        dto.CostSourceRef(kind="manual", row=2)
    with pytest.raises(ValidationError):
        dto.CostRecord(
            sku_key="shop-a/sku-a1",
            unit_cost="80",
            currency="TWD",
            basis="imported_synthetic",
            source_ref=dto.CostSourceRef(
                kind="manual",
                reference_id="MAN-1",
                retrieved_at=datetime(2026, 10, 1, tzinfo=UTC),
                row=2,
            ),
        )


def test_negative_unit_cost_is_rejected_by_contract() -> None:
    with pytest.raises(ValidationError):
        dto.CostRecord(
            sku_key="shop-a/sku-a1",
            unit_cost="-1",
            currency="TWD",
            basis="manual",
            source_ref=dto.CostSourceRef(
                kind="manual",
                reference_id="MAN-1",
                retrieved_at=datetime(2026, 10, 1, tzinfo=UTC),
                row=2,
            ),
        )


def test_amount_precision_beyond_five_places_is_rejected() -> None:
    data = HEADER + "SKU-A1,1.123456,TWD,imported,,,,,,\n"
    preview = _preview(data.encode())
    assert preview.state == "INVALID"
    assert [issue.code for issue in preview.issues] == ["INVALID_AMOUNT"]
    assert dto.parse_amount("1.12345") == Decimal("1.12345")


def test_existing_cost_key_requires_explicit_supersede() -> None:
    data = (HEADER + "SKU-A1,82,TWD,imported,,,,,,\n").encode()
    existing = frozenset({"shop-a/sku-a1|imported_synthetic||"})
    blocked = _preview(data, existing=existing)
    assert blocked.state == "INVALID" and blocked.lines == ()
    assert [issue.code for issue in blocked.issues] == ["COST_KEY_EXISTS"]
    correction = _preview(data, existing=existing, supersede=True)
    assert correction.state == "READY" and correction.issue_count == 0
    assert [line.unit_cost for line in correction.lines] == ["82"]
    assert correction.job_digest != blocked.job_digest
