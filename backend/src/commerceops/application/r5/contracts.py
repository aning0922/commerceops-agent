"""R5 A-min 合同：商品身份、结算导入、成本/头程/贡献 DTO。纯模型，无 I/O。"""

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self, cast
from uuid import UUID

from pydantic import AfterValidator, Field, model_validator

from commerceops.application.v4_demo.contracts import Contract, Counter, Currency, Digest, Timestamp

AMOUNT_PATTERN = re.compile(r"^-?(0|[1-9][0-9]{0,19})(\.[0-9]{0,5}[1-9])?$")
NONNEGATIVE_AMOUNT_PATTERN = re.compile(r"^(0|[1-9][0-9]{0,19})(\.[0-9]{0,5}[1-9])?$")
Amount = Annotated[str, Field(pattern=AMOUNT_PATTERN.pattern)]
NonnegativeAmount = Annotated[str, Field(pattern=NONNEGATIVE_AMOUNT_PATTERN.pattern)]
SkuLabel = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")]


def _sku_key_text(value: str) -> str:
    # pydantic 的 Rust regex 不支持 \Z；这里显式拒绝控制字符/空白（含 $ 容忍的尾随换行）。
    if not value.isprintable() or any(character.isspace() for character in value):
        raise ValueError("INVALID_SKU_KEY")
    return value


SkuKey = Annotated[
    str,
    Field(
        pattern=r"^[a-z0-9][a-z0-9-]{0,31}(?:/[a-z0-9][a-z0-9._-]{0,63}){1,7}$",
        max_length=128,
    ),
    AfterValidator(_sku_key_text),
]
ShopKey = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,31}$")]
IdentifierText = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")]
ColumnName = Annotated[str, Field(min_length=1, max_length=80)]
ShortText = Annotated[str, Field(min_length=1, max_length=120)]
FeeCode = Literal["sale", "refund", "commission", "fulfillment"]
Basis = Literal[
    "settlement_row",
    "imported_synthetic",
    "synthetic",
    "reference_rate",
    "allocated",
    "manual",
]
CostKind = Literal["purchase", "freight", "marketplace_fee", "advertising", "other"]
FreightMode = Literal["quantity", "billed_weight", "billed_volume", "value"]
Completeness = Literal["COMPLETE", "PARTIAL"]
ImportKind = Literal["settlement_transactions", "sku_cost", "freight_batch"]
Provenance = Literal["imported", "reference", "manual"]
FreightProvenance = Literal["imported", "manual"]
CostRecordBasis = Literal["imported_synthetic", "reference_rate", "manual"]
IdentityIssueCode = Literal[
    "DUPLICATE_LISTING",
    "CURRENCY_CONFLICT",
    "UNKNOWN_LISTING",
    "CROSS_SHOP_LISTING",
    "MAPPING_AMBIGUOUS",
    "UNKNOWN_SKU",
    "CROSS_SHOP_SKU",
]
LedgerIssueCode = Literal[
    "FILE_REJECTED",
    "RESOURCE_NOT_FOUND",
    "JOB_NOT_FOUND",
    "NOT_CONFIRMABLE",
    "IMPORT_EXPIRED",
    "VERSION_CONFLICT",
    "DUPLICATE_IMPORT",
    "LEDGER_CONFLICT",
    "DUPLICATE_LEDGER_ROW",
    "IDEMPOTENCY_CONFLICT",
    "REFERENCE_RATE_HISTORICAL",
    "ALLOCATION_DENOMINATOR",
    "AMOUNT_PRECISION",
    "CURRENCY_MISMATCH",
    "SHOP_MISMATCH",
    "INVALID_TIMEZONE",
    "PREVIEW_TAMPERED",
    "CONCURRENT_CONFLICT",
    "KIND_MISMATCH",
    "SHIPMENT_TOO_LARGE",
    "SUPERSEDE_UNSUPPORTED",
    "REPORT_TOO_LARGE",
]
SettlementIssueCode = Literal[
    "EMPTY_DATA",
    "FILE_REJECTED",
    "INVALID_ROW_WIDTH",
    "MAPPING_REQUIRED",
    "MAPPING_COLUMN_MISSING",
    "FORMULA_REJECTED",
    "INVALID_TRANSACTION_ID",
    "INVALID_SKU",
    "INVALID_FEE_CODE",
    "INVALID_AMOUNT",
    "INVALID_QUANTITY",
    "INVALID_TIMESTAMP",
    "CURRENCY_MISMATCH",
    "UNKNOWN_SKU",
    "CROSS_SHOP_SKU",
    "DUPLICATE_LEDGER_KEY",
    "LEDGER_KEY_EXISTS",
]
SkuCostIssueCode = Literal[
    "EMPTY_DATA",
    "FILE_REJECTED",
    "INVALID_ROW_WIDTH",
    "MAPPING_REQUIRED",
    "MAPPING_COLUMN_MISSING",
    "FORMULA_REJECTED",
    "INVALID_SKU",
    "UNKNOWN_SKU",
    "CROSS_SHOP_SKU",
    "INVALID_AMOUNT",
    "CURRENCY_MISMATCH",
    "INVALID_PROVENANCE",
    "INVALID_DATE",
    "EFFECTIVE_WINDOW_INCOMPLETE",
    "EFFECTIVE_WINDOW_ORDER",
    "REFERENCE_FIELDS_MISSING",
    "MANUAL_FIELDS_MISSING",
    "HISTORICAL_WINDOW_FORBIDDEN",
    "DUPLICATE_COST_KEY",
    "COST_KEY_EXISTS",
]
FreightIssueCode = Literal[
    "EMPTY_DATA",
    "FILE_REJECTED",
    "INVALID_ROW_WIDTH",
    "MAPPING_REQUIRED",
    "MAPPING_COLUMN_MISSING",
    "FORMULA_REJECTED",
    "INVALID_SHIPMENT_ID",
    "INVALID_SKU",
    "UNKNOWN_SKU",
    "CROSS_SHOP_SKU",
    "INVALID_QUANTITY",
    "INVALID_AMOUNT",
    "CURRENCY_MISMATCH",
    "INVALID_TIMESTAMP",
    "INVALID_MODE",
    "INVALID_PROVENANCE",
    "MANUAL_FIELDS_MISSING",
    "SHIPMENT_CONFLICT",
    "SHIPMENT_TOO_LARGE",
    "DUPLICATE_FREIGHT_LINE",
    "FREIGHT_LINE_EXISTS",
]
UNKNOWN_COMPONENT_PATTERN = re.compile(
    r"^(net_sales|marketplace_fees|inbound_freight|cogs:[a-z0-9-]{1,32}/[a-z0-9][a-z0-9_.-]{0,63})$"
)


def parse_amount(text: str) -> Decimal:
    if AMOUNT_PATTERN.fullmatch(text) is None:
        raise ValueError("INVALID_AMOUNT")
    return Decimal(text)


def render_amount(value: Decimal) -> str:
    if not value.is_finite():
        raise ValueError("INVALID_AMOUNT")
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("", "-0"):
        text = "0"
    if AMOUNT_PATTERN.fullmatch(text) is None:
        raise ValueError("AMOUNT_PRECISION")
    return text


def basis_for_provenance(provenance: Provenance) -> CostRecordBasis:
    if provenance == "imported":
        return "imported_synthetic"
    if provenance == "reference":
        return "reference_rate"
    return "manual"


def cost_key_for(
    sku_key: str, basis: str, effective_from: date | None, effective_to: date | None
) -> str:
    start = effective_from.isoformat() if effective_from is not None else ""
    end = effective_to.isoformat() if effective_to is not None else ""
    return f"{sku_key}|{basis}|{start}|{end}"


def freight_key_for(shipment_id: str, sku_key: str) -> str:
    return f"{shipment_id}|{sku_key}"


class IdentityRejected(ValueError):
    """固定码 + 可核对候选；不回显原始输入。"""

    def __init__(
        self,
        code: IdentityIssueCode,
        *,
        candidates: tuple[str, ...] = (),
        shops: tuple[str, ...] = (),
    ):
        self.code = code
        self.candidates = tuple(sorted(candidates))
        self.shops = tuple(sorted(shops))
        super().__init__(code)


class LedgerRejected(ValueError):
    def __init__(self, code: LedgerIssueCode, *, detail: str | None = None):
        self.code = code
        self.detail = detail
        super().__init__(code)


class ListingRecord(Contract):
    shop_key: ShopKey
    listing_id: IdentifierText
    sku: SkuLabel
    title: ShortText
    currency: Currency


class SkuIdentity(Contract):
    shop_key: ShopKey
    sku: SkuLabel
    sku_key: SkuKey
    currency: Currency

    @model_validator(mode="after")
    def identity_key(self) -> Self:
        if self.sku_key != f"{self.shop_key}/{self.sku.casefold()}":
            raise ValueError("SKU_KEY_MISMATCH")
        return self


class AmbiguousListing(Contract):
    shop_key: ShopKey
    listing_id: IdentifierText
    candidate_skus: tuple[SkuLabel, ...] = Field(min_length=2, max_length=100)

    @model_validator(mode="after")
    def sorted_candidates(self) -> Self:
        if self.candidate_skus != tuple(sorted(self.candidate_skus)):
            raise ValueError("UNSORTED_CANDIDATES")
        return self


class SettlementColumnMapping(Contract):
    transaction_id: ColumnName
    sku: ColumnName
    fee_code: ColumnName
    amount: ColumnName
    currency: ColumnName
    occurred_at: ColumnName
    quantity: ColumnName | None = None

    @model_validator(mode="after")
    def unique_columns(self) -> Self:
        columns = [value for value in self.model_dump().values() if value is not None]
        if len(columns) != len(set(columns)):
            raise ValueError("DUPLICATE_MAPPING")
        return self


class CostSourceRef(Contract):
    """逐项来源标记（C-01 词表子集）；字段按 kind 校验。"""

    kind: Basis
    fixture_version: Literal["r5-golden-1"] | None = None
    job_id: UUID | None = None
    file_digest: Digest | None = None
    row: Annotated[int, Field(ge=2, le=501)] | None = None
    transaction_id: IdentifierText | None = None
    shipment_id: IdentifierText | None = None
    reference_id: IdentifierText | None = None
    source_url: Annotated[str, Field(pattern=r"^https://[^\s]{1,280}$")] | None = None
    retrieved_at: Timestamp | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    policy_version: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,40}$")] | None = None

    @model_validator(mode="after")
    def kind_fields(self) -> Self:
        if self.effective_from is not None or self.effective_to is not None:
            if self.effective_from is None or self.effective_to is None:
                raise ValueError("EFFECTIVE_WINDOW_INCOMPLETE")
            if self.effective_from > self.effective_to:
                raise ValueError("EFFECTIVE_WINDOW_ORDER")
        if self.kind == "settlement_row":
            if self.transaction_id is None or self.row is None:
                raise ValueError("SETTLEMENT_REF_INCOMPLETE")
        elif self.kind == "imported_synthetic":
            if self.row is None or self.file_digest is None:
                raise ValueError("IMPORTED_REF_INCOMPLETE")
            if self.job_id is not None and self.fixture_version is not None:
                raise ValueError("IMPORTED_REF_IDENTITY")
        elif self.kind == "synthetic":
            if self.fixture_version is None:
                raise ValueError("SYNTHETIC_REF_IDENTITY")
        elif self.kind == "reference_rate":
            if (
                self.reference_id is None
                or self.source_url is None
                or self.retrieved_at is None
                or self.effective_from is None
                or self.effective_to is None
                or self.policy_version is None
            ):
                raise ValueError("REFERENCE_RATE_FIELDS")
        elif self.kind == "manual":
            if self.reference_id is None or self.retrieved_at is None:
                raise ValueError("MANUAL_REF_FIELDS")
        elif self.kind == "allocated":
            if self.shipment_id is None:
                raise ValueError("ALLOCATED_REF_INCOMPLETE")
        return self


class SettlementLine(Contract):
    row: Annotated[int, Field(ge=2, le=501)]
    transaction_id: IdentifierText
    shop_key: ShopKey
    sku: SkuLabel
    sku_key: SkuKey
    fee_code: FeeCode
    quantity: Annotated[int, Field(ge=-100000, le=100000)]
    amount: Amount
    currency: Currency
    occurred_at: Timestamp
    source_ref: CostSourceRef

    @model_validator(mode="after")
    def line_rules(self) -> Self:
        if self.sku_key != f"{self.shop_key}/{self.sku.casefold()}":
            raise ValueError("SKU_KEY_MISMATCH")
        if self.source_ref.kind != "imported_synthetic" or self.source_ref.row != self.row:
            raise ValueError("LINE_SOURCE_MISMATCH")
        amount = parse_amount(self.amount)
        if self.fee_code == "sale" and not (self.quantity > 0 and amount > 0):
            raise ValueError("SALE_SIGN_MISMATCH")
        if self.fee_code == "refund" and not (self.quantity < 0 and amount < 0):
            raise ValueError("REFUND_SIGN_MISMATCH")
        if self.fee_code in ("commission", "fulfillment") and not (
            self.quantity == 0 and amount < 0
        ):
            raise ValueError("FEE_SIGN_MISMATCH")
        return self


class SettlementIssue(Contract):
    row: Counter
    column: ColumnName | None
    code: SettlementIssueCode
    detail: Annotated[str, Field(max_length=120)] | None = None


class SettlementPreview(Contract):
    kind: Literal["settlement_transactions"] = "settlement_transactions"
    shop_key: ShopKey
    state: Literal["DISCOVERED", "READY", "INVALID"]
    file_digest: Digest
    mapping: SettlementColumnMapping | None
    headers: tuple[ColumnName, ...] = Field(max_length=24)
    row_count: Annotated[int, Field(ge=0, le=500)]
    issue_count: Counter
    issues: tuple[SettlementIssue, ...] = Field(max_length=100)
    lines: tuple[SettlementLine, ...] = Field(max_length=500)
    confirmable: bool
    job_digest: Digest
    parser_version: Literal["v41-parser-1"] = "v41-parser-1"
    import_schema_version: Literal["r5-ledger-1"] = "r5-ledger-1"

    @model_validator(mode="after")
    def consistent_state(self) -> Self:
        if self.confirmable != (self.state == "READY"):
            raise ValueError("PREVIEW_CONFIRMABLE_MISMATCH")
        if self.state == "READY":
            if self.mapping is None or self.issue_count or not self.row_count:
                raise ValueError("PREVIEW_NOT_VALIDATED")
            if len(self.lines) != self.row_count:
                raise ValueError("PREVIEW_LINE_COUNT")
        if self.state != "READY" and self.lines:
            raise ValueError("PREVIEW_LINES_ONLY_WHEN_READY")
        if self.issue_count != len(self.issues) and self.issue_count <= 100:
            raise ValueError("PREVIEW_ISSUE_COUNT")
        return self


class SkuCostColumnMapping(Contract):
    sku: ColumnName
    unit_cost: ColumnName
    currency: ColumnName
    provenance: ColumnName
    effective_from: ColumnName | None = None
    effective_to: ColumnName | None = None
    reference_id: ColumnName | None = None
    source_url: ColumnName | None = None
    retrieved_at: ColumnName | None = None
    policy_version: ColumnName | None = None

    @model_validator(mode="after")
    def unique_columns(self) -> Self:
        columns = [value for value in self.model_dump().values() if value is not None]
        if len(columns) != len(set(columns)):
            raise ValueError("DUPLICATE_MAPPING")
        return self


class SkuCostIssue(Contract):
    row: Counter
    column: ColumnName | None
    code: SkuCostIssueCode
    detail: Annotated[str, Field(max_length=120)] | None = None


class SkuCostLine(Contract):
    row: Annotated[int, Field(ge=2, le=501)]
    shop_key: ShopKey
    sku: SkuLabel
    sku_key: SkuKey
    unit_cost: NonnegativeAmount
    currency: Currency
    provenance: Provenance
    basis: CostRecordBasis
    cost_key: Annotated[str, Field(min_length=1, max_length=300)]
    effective_from: date | None = None
    effective_to: date | None = None
    source_ref: CostSourceRef

    @model_validator(mode="after")
    def line_rules(self) -> Self:
        if self.sku_key != f"{self.shop_key}/{self.sku.casefold()}":
            raise ValueError("SKU_KEY_MISMATCH")
        if self.basis != basis_for_provenance(self.provenance):
            raise ValueError("BASIS_PROVENANCE_MISMATCH")
        if self.source_ref.kind != self.basis:
            raise ValueError("BASIS_SOURCE_MISMATCH")
        if self.source_ref.row != self.row:
            raise ValueError("LINE_SOURCE_MISMATCH")
        if (self.effective_from is None) != (self.effective_to is None):
            raise ValueError("EFFECTIVE_WINDOW_INCOMPLETE")
        if (
            self.effective_from is not None
            and self.effective_to is not None
            and self.effective_from > self.effective_to
        ):
            raise ValueError("EFFECTIVE_WINDOW_ORDER")
        if self.source_ref.effective_from != self.effective_from:
            raise ValueError("REFERENCE_WINDOW_MISMATCH")
        if self.source_ref.effective_to != self.effective_to:
            raise ValueError("REFERENCE_WINDOW_MISMATCH")
        if self.provenance == "reference" and self.effective_from is None:
            raise ValueError("REFERENCE_RATE_WINDOW_REQUIRED")
        if self.provenance != "reference" and self.effective_from is not None:
            raise ValueError("HISTORICAL_WINDOW_FORBIDDEN")
        if self.cost_key != cost_key_for(
            self.sku_key, self.basis, self.effective_from, self.effective_to
        ):
            raise ValueError("COST_KEY_MISMATCH")
        return self


class SkuCostPreview(Contract):
    kind: Literal["sku_cost"] = "sku_cost"
    shop_key: ShopKey
    state: Literal["DISCOVERED", "READY", "INVALID"]
    file_digest: Digest
    mapping: SkuCostColumnMapping | None
    headers: tuple[ColumnName, ...] = Field(max_length=24)
    row_count: Annotated[int, Field(ge=0, le=500)]
    issue_count: Counter
    issues: tuple[SkuCostIssue, ...] = Field(max_length=100)
    lines: tuple[SkuCostLine, ...] = Field(max_length=500)
    confirmable: bool
    job_digest: Digest
    parser_version: Literal["v41-parser-1"] = "v41-parser-1"
    import_schema_version: Literal["r5-cost-1"] = "r5-cost-1"

    @model_validator(mode="after")
    def consistent_state(self) -> Self:
        if self.confirmable != (self.state == "READY"):
            raise ValueError("PREVIEW_CONFIRMABLE_MISMATCH")
        if self.state == "READY":
            if self.mapping is None or self.issue_count or not self.row_count:
                raise ValueError("PREVIEW_NOT_VALIDATED")
            if len(self.lines) != self.row_count:
                raise ValueError("PREVIEW_LINE_COUNT")
        if self.state != "READY" and self.lines:
            raise ValueError("PREVIEW_LINES_ONLY_WHEN_READY")
        if self.issue_count != len(self.issues) and self.issue_count <= 100:
            raise ValueError("PREVIEW_ISSUE_COUNT")
        return self


class FreightBatchColumnMapping(Contract):
    shipment_id: ColumnName
    sku: ColumnName
    quantity: ColumnName
    weight_kg: ColumnName
    volume_m3: ColumnName
    goods_value: ColumnName
    freight_total: ColumnName
    currency: ColumnName
    occurred_at: ColumnName
    allocation_basis: ColumnName
    provenance: ColumnName
    reference_id: ColumnName | None = None
    retrieved_at: ColumnName | None = None

    @model_validator(mode="after")
    def unique_columns(self) -> Self:
        columns = [value for value in self.model_dump().values() if value is not None]
        if len(columns) != len(set(columns)):
            raise ValueError("DUPLICATE_MAPPING")
        return self


class FreightIssue(Contract):
    row: Counter
    column: ColumnName | None
    code: FreightIssueCode
    detail: Annotated[str, Field(max_length=120)] | None = None


class FreightBatchLine(Contract):
    row: Annotated[int, Field(ge=2, le=501)]
    shop_key: ShopKey
    sku: SkuLabel
    sku_key: SkuKey
    shipment_id: IdentifierText
    quantity: Annotated[int, Field(gt=0, le=100000)]
    weight_kg: NonnegativeAmount
    volume_m3: NonnegativeAmount
    goods_value: NonnegativeAmount
    freight_total: NonnegativeAmount
    currency: Currency
    allocation_basis: FreightMode
    provenance: FreightProvenance
    occurred_at: Timestamp
    freight_key: Annotated[str, Field(min_length=1, max_length=200)]
    source_ref: CostSourceRef

    @model_validator(mode="after")
    def line_rules(self) -> Self:
        if self.sku_key != f"{self.shop_key}/{self.sku.casefold()}":
            raise ValueError("SKU_KEY_MISMATCH")
        expected = "imported_synthetic" if self.provenance == "imported" else "manual"
        if self.source_ref.kind != expected:
            raise ValueError("FREIGHT_SOURCE_MISMATCH")
        if self.source_ref.row != self.row:
            raise ValueError("LINE_SOURCE_MISMATCH")
        if self.freight_key != freight_key_for(self.shipment_id, self.sku_key):
            raise ValueError("FREIGHT_KEY_MISMATCH")
        return self


class FreightBatchPreview(Contract):
    kind: Literal["freight_batch"] = "freight_batch"
    shop_key: ShopKey
    state: Literal["DISCOVERED", "READY", "INVALID"]
    file_digest: Digest
    mapping: FreightBatchColumnMapping | None
    headers: tuple[ColumnName, ...] = Field(max_length=24)
    row_count: Annotated[int, Field(ge=0, le=500)]
    issue_count: Counter
    issues: tuple[FreightIssue, ...] = Field(max_length=100)
    lines: tuple[FreightBatchLine, ...] = Field(max_length=500)
    confirmable: bool
    job_digest: Digest
    parser_version: Literal["v41-parser-1"] = "v41-parser-1"
    import_schema_version: Literal["r5-freight-1"] = "r5-freight-1"

    @model_validator(mode="after")
    def consistent_state(self) -> Self:
        if self.confirmable != (self.state == "READY"):
            raise ValueError("PREVIEW_CONFIRMABLE_MISMATCH")
        if self.state == "READY":
            if self.mapping is None or self.issue_count or not self.row_count:
                raise ValueError("PREVIEW_NOT_VALIDATED")
            if len(self.lines) != self.row_count:
                raise ValueError("PREVIEW_LINE_COUNT")
        if self.state != "READY" and self.lines:
            raise ValueError("PREVIEW_LINES_ONLY_WHEN_READY")
        if self.issue_count != len(self.issues) and self.issue_count <= 100:
            raise ValueError("PREVIEW_ISSUE_COUNT")
        return self


ImportPreview = SettlementPreview | SkuCostPreview | FreightBatchPreview


class StoredJobRef(Contract):
    job_id: UUID
    preview_key: UUID
    state: Literal["READY", "INVALID", "COMMITTED", "SUPERSEDED"]
    job_digest: Digest
    file_digest: Digest
    row_count: Annotated[int, Field(ge=0, le=500)]
    issue_count: Counter
    created_at: Timestamp
    expires_at: Timestamp


class ConfirmLedgerImport(Contract):
    shop_id: UUID
    request_key: UUID
    job_id: UUID
    expected_job_digest: Digest
    # 显式历史修正：仅 sku_cost / freight_batch 可对已存在行键追加新版本。
    supersede: bool = False


class LedgerImportReceipt(Contract):
    receipt_id: UUID
    job_id: UUID
    shop_id: UUID
    request_key: UUID
    file_digest: Digest
    payload_digest: Digest
    row_count: Annotated[int, Field(ge=1, le=500)]
    committed_at: Timestamp


class LedgerImportLookup(Contract):
    shop_id: UUID
    request_key: UUID
    status: Literal["COMMITTED", "UNKNOWN"]
    receipt: LedgerImportReceipt | None

    @model_validator(mode="after")
    def committed_receipt(self) -> Self:
        if (self.status == "COMMITTED") != (self.receipt is not None):
            raise ValueError("LEDGER_LOOKUP_MISMATCH")
        if self.receipt is not None and (
            self.receipt.shop_id != self.shop_id or self.receipt.request_key != self.request_key
        ):
            raise ValueError("LEDGER_LOOKUP_IDENTITY")
        return self


class CostBasis(Contract):
    sku_key: SkuKey
    cost_kind: CostKind
    amount: Amount
    currency: Currency
    basis: Basis
    source_ref: CostSourceRef
    effective_from: date | None = None
    effective_to: date | None = None
    formula_inputs: dict[str, str] = Field(default_factory=dict, max_length=8)

    @model_validator(mode="after")
    def basis_matches_source(self) -> Self:
        if self.basis != self.source_ref.kind:
            raise ValueError("BASIS_SOURCE_MISMATCH")
        if (self.effective_from is None) != (self.effective_to is None):
            raise ValueError("EFFECTIVE_WINDOW_INCOMPLETE")
        if (
            self.effective_from is not None
            and self.effective_to is not None
            and self.effective_from > self.effective_to
        ):
            raise ValueError("EFFECTIVE_WINDOW_ORDER")
        if self.source_ref.effective_from != self.effective_from:
            raise ValueError("REFERENCE_WINDOW_MISMATCH")
        if self.source_ref.effective_to != self.effective_to:
            raise ValueError("REFERENCE_WINDOW_MISMATCH")
        if self.basis == "reference_rate" and self.effective_from is None:
            raise ValueError("REFERENCE_RATE_WINDOW_REQUIRED")
        if self.basis != "reference_rate" and self.effective_from is not None:
            raise ValueError("HISTORICAL_WINDOW_FORBIDDEN")
        for key, value in self.formula_inputs.items():
            if not 1 <= len(key) <= 40 or not 0 <= len(value) <= 120:
                raise ValueError("FORMULA_INPUT_LIMIT")
        return self


class CostRecord(Contract):
    sku_key: SkuKey
    unit_cost: NonnegativeAmount
    currency: Currency
    basis: CostRecordBasis
    source_ref: CostSourceRef
    effective_from: date | None = None
    effective_to: date | None = None

    @model_validator(mode="after")
    def basis_matches_source(self) -> Self:
        if self.basis != self.source_ref.kind:
            raise ValueError("BASIS_SOURCE_MISMATCH")
        if (self.effective_from is None) != (self.effective_to is None):
            raise ValueError("EFFECTIVE_WINDOW_INCOMPLETE")
        if (
            self.effective_from is not None
            and self.effective_to is not None
            and self.effective_from > self.effective_to
        ):
            raise ValueError("EFFECTIVE_WINDOW_ORDER")
        if self.source_ref.effective_from != self.effective_from:
            raise ValueError("REFERENCE_WINDOW_MISMATCH")
        if self.source_ref.effective_to != self.effective_to:
            raise ValueError("REFERENCE_WINDOW_MISMATCH")
        if self.basis == "reference_rate" and self.effective_from is None:
            raise ValueError("REFERENCE_RATE_WINDOW_REQUIRED")
        if self.basis != "reference_rate" and self.effective_from is not None:
            raise ValueError("HISTORICAL_WINDOW_FORBIDDEN")
        return self


class FreightLine(Contract):
    sku_key: SkuKey
    quantity: Annotated[int, Field(gt=0, le=100000)]
    weight_kg: NonnegativeAmount
    volume_m3: NonnegativeAmount
    goods_value: NonnegativeAmount


class ShipmentRecord(Contract):
    shipment_id: IdentifierText
    mode: FreightMode
    freight_total: NonnegativeAmount
    currency: Currency
    occurred_at: Timestamp
    source_ref: CostSourceRef
    lines: tuple[FreightLine, ...] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def distinct_skus(self) -> Self:
        skus = [line.sku_key for line in self.lines]
        if len(skus) != len(set(skus)):
            raise ValueError("DUPLICATE_FREIGHT_SKU")
        if self.source_ref.kind not in ("imported_synthetic", "synthetic", "manual"):
            raise ValueError("FREIGHT_SOURCE_KIND")
        return self


class FreightAllocationLine(Contract):
    sku_key: SkuKey
    weight_or_units: NonnegativeAmount
    amount: NonnegativeAmount


class FreightAllocation(Contract):
    shipment_id: IdentifierText
    mode: FreightMode
    total_amount: NonnegativeAmount
    currency: Currency
    occurred_at: Timestamp
    source_ref: CostSourceRef
    allocations: tuple[FreightAllocationLine, ...] = Field(min_length=1, max_length=100)
    residual: Amount

    @model_validator(mode="after")
    def balanced(self) -> Self:
        if self.source_ref.kind != "allocated" or self.source_ref.shipment_id != self.shipment_id:
            raise ValueError("FREIGHT_SOURCE_MISMATCH")
        skus = [line.sku_key for line in self.allocations]
        if len(skus) != len(set(skus)):
            raise ValueError("DUPLICATE_FREIGHT_SKU")
        total = parse_amount(self.total_amount)
        allocated = sum((parse_amount(line.amount) for line in self.allocations), Decimal(0))
        if allocated + parse_amount(self.residual) != total:
            raise ValueError("FREIGHT_ALLOCATION_UNBALANCED")
        return self


class CostConflict(Contract):
    sku_key: SkuKey
    component: Literal["cogs"] = "cogs"
    chosen_basis: Basis | None
    chosen_ref: CostSourceRef | None
    ignored_basis: Basis
    ignored_ref: CostSourceRef
    reason: Literal[
        "PRIORITY",
        "EQUAL_PRIORITY",
        "REFERENCE_RATE_HISTORICAL",
        "OUTSIDE_EFFECTIVE_WINDOW",
    ]

    @model_validator(mode="after")
    def chosen_pair(self) -> Self:
        if self.chosen_basis is None:
            if self.chosen_ref is not None:
                raise ValueError("CONFLICT_CHOSEN_PAIR")
        else:
            if self.chosen_ref is None:
                raise ValueError("CONFLICT_CHOSEN_PAIR")
            if self.chosen_basis != self.chosen_ref.kind:
                raise ValueError("CONFLICT_CHOSEN_BASIS")
        if self.ignored_basis != self.ignored_ref.kind:
            raise ValueError("CONFLICT_IGNORED_BASIS")
        return self


class ProvenanceCount(Contract):
    kind: Basis
    count: Counter


class ProfitContribution(Contract):
    shop_key: ShopKey
    period_from: date
    period_to: date
    currency: Currency
    net_sales: Amount | None
    cogs: Amount | None
    marketplace_fees: Amount | None
    inbound_freight_allocated: Amount | None
    advertising_allocated: None = None
    out_of_scope_components: tuple[Literal["advertising"], ...] = ("advertising",)
    contribution: Amount | None
    # 分量级已知小计：仅汇总完整已知的成本分量；未知分量整项剔除，不混入其部分已知值。
    known_subtotal: Amount
    completeness: Completeness
    unknown_components: tuple[str, ...] = Field(max_length=500)
    cost_basis_refs: tuple[CostBasis, ...] = Field(max_length=1000)
    provenance_summary: tuple[ProvenanceCount, ...] = Field(max_length=8)
    conflicts: tuple[CostConflict, ...] = Field(max_length=500)
    rules_version: Literal["r5-rules-1"] = "r5-rules-1"

    @model_validator(mode="after")
    def honest_completeness(self) -> Self:
        if self.period_from > self.period_to:
            raise ValueError("PERIOD_ORDER")
        for value in self.unknown_components:
            if UNKNOWN_COMPONENT_PATTERN.fullmatch(value) is None:
                raise ValueError("UNKNOWN_COMPONENT_NAME")
        if len(set(self.unknown_components)) != len(self.unknown_components):
            raise ValueError("DUPLICATE_UNKNOWN_COMPONENT")
        if self.completeness == "COMPLETE":
            if self.unknown_components or self.contribution is None:
                raise ValueError("CONTRIBUTION_COMPLETE_MISMATCH")
            if any(
                value is None
                for value in (
                    self.net_sales,
                    self.cogs,
                    self.marketplace_fees,
                    self.inbound_freight_allocated,
                )
            ):
                raise ValueError("CONTRIBUTION_COMPONENT_MISSING")
            if self.contribution != self.known_subtotal:
                raise ValueError("CONTRIBUTION_SUBTOTAL_MISMATCH")
        else:
            if self.contribution is not None or not self.unknown_components:
                raise ValueError("CONTRIBUTION_PARTIAL_MISMATCH")
        for basis in self.cost_basis_refs:
            if basis.currency != self.currency:
                raise ValueError("CONTRIBUTION_CURRENCY_MISMATCH")
        return self


LOCATOR_PATTERN = re.compile(
    r"^(revenue|fee|cogs|cost|freight|allocated|unallocated):[A-Za-z0-9_.:/-]{1,190}$"
)
ReconciliationLocator = Annotated[str, Field(pattern=LOCATOR_PATTERN.pattern)]
ReconciliationComponent = Literal["net_sales", "marketplace_fees", "cogs", "inbound_freight"]
ReconciliationState = Literal["COMPLETE", "PARTIAL", "UNKNOWN"]
# 报告规模上限：compute.reconcile 在构造前按这些常量预检，超限抛领域码 REPORT_TOO_LARGE，
# 而不是让 pydantic 在事后抛 ValidationError。
RECONCILIATION_SOURCE_LIMIT = 1000
RECONCILIATION_ROW_UNEXPLAINED_LIMIT = 100
RECONCILIATION_ROW_LIMIT = 500
RECONCILIATION_UNALLOCATED_LIMIT = 100
RECONCILIATION_UNEXPLAINED_LIMIT = 500


class ReconciliationSource(Contract):
    """一条可定位的来源行：component + 金额 + 依据 + 台账定位符。"""

    component: ReconciliationComponent
    amount: Amount
    basis: Basis
    locator: ReconciliationLocator


class ReconciliationRow(Contract):
    """按 SKU 的 sources → allocated → contribution 链；未知分量一律 None，不写 0。"""

    sku_key: SkuKey
    state: ReconciliationState
    net_sales: Amount | None
    marketplace_fees: Amount | None
    cogs: Amount | None
    inbound_freight: Amount | None
    contribution: Amount | None
    sources: tuple[ReconciliationSource, ...] = Field(max_length=RECONCILIATION_SOURCE_LIMIT)
    unexplained: tuple[ReconciliationLocator, ...] = Field(
        max_length=RECONCILIATION_ROW_UNEXPLAINED_LIMIT
    )

    @model_validator(mode="after")
    def honest_chain(self) -> Self:
        locators = [source.locator for source in self.sources]
        if len(set(locators)) != len(locators):
            raise ValueError("DUPLICATE_SOURCE_LOCATOR")
        ordered = sorted(self.sources, key=lambda item: (item.component, item.locator))
        if list(self.sources) != ordered:
            raise ValueError("UNSORTED_SOURCES")
        if self.unexplained != tuple(sorted(set(self.unexplained))):
            raise ValueError("UNSORTED_UNEXPLAINED")
        if self.state == "COMPLETE":
            if self.contribution is None:
                raise ValueError("RECONCILIATION_COMPLETE_MISMATCH")
            if (
                self.net_sales is None
                or self.marketplace_fees is None
                or self.cogs is None
                or self.inbound_freight is None
            ):
                raise ValueError("RECONCILIATION_COMPLETE_MISSING")
            if self.unexplained:
                raise ValueError("RECONCILIATION_COMPLETE_UNEXPLAINED")
            computed = (
                parse_amount(self.net_sales)
                - parse_amount(self.marketplace_fees)
                - parse_amount(self.cogs)
                - parse_amount(self.inbound_freight)
            )
            if computed != parse_amount(self.contribution):
                raise ValueError("RECONCILIATION_ROW_SUM")
            return self
        if self.contribution is not None or not self.unexplained:
            raise ValueError("RECONCILIATION_UNEXPLAINED_REQUIRED")
        if self.state == "PARTIAL":
            if self.net_sales is None:
                raise ValueError("RECONCILIATION_PARTIAL_NO_REVENUE")
            if self.cogs is not None and self.inbound_freight is not None:
                raise ValueError("RECONCILIATION_PARTIAL_ALL_KNOWN")
        elif self.net_sales is not None:
            raise ValueError("RECONCILIATION_UNKNOWN_HAS_REVENUE")
        return self


class ReconciliationUnallocated(Contract):
    """全零分母等不可分摊批次：按 shipment 单行解释，金额不被摊入任何 SKU。"""

    shipment_id: IdentifierText
    mode: FreightMode
    reason: Literal["ALLOCATION_DENOMINATOR"] = "ALLOCATION_DENOMINATOR"
    sku_keys: tuple[SkuKey, ...] = Field(min_length=1, max_length=100)
    amount: NonnegativeAmount
    currency: Currency
    occurred_at: Timestamp
    locator: ReconciliationLocator

    @model_validator(mode="after")
    def single_row(self) -> Self:
        if self.sku_keys != tuple(sorted(set(self.sku_keys))):
            raise ValueError("UNALLOCATED_SKU_ORDER")
        if self.locator != f"unallocated:{self.shipment_id}":
            raise ValueError("UNALLOCATED_LOCATOR")
        return self


class ReconciliationReport(Contract):
    shop_key: ShopKey
    period_from: date
    period_to: date
    currency: Currency
    state: ReconciliationState
    rows: tuple[ReconciliationRow, ...] = Field(max_length=RECONCILIATION_ROW_LIMIT)
    unallocated: tuple[ReconciliationUnallocated, ...] = Field(
        max_length=RECONCILIATION_UNALLOCATED_LIMIT
    )
    unexplained: tuple[ReconciliationLocator, ...] = Field(
        max_length=RECONCILIATION_UNEXPLAINED_LIMIT
    )
    contribution: ProfitContribution
    rules_version: Literal["r5-recon-1"] = "r5-recon-1"

    @model_validator(mode="after")
    def consistent_report(self) -> Self:
        contributing = self.contribution
        if (
            contributing.shop_key != self.shop_key
            or contributing.period_from != self.period_from
            or contributing.period_to != self.period_to
            or contributing.currency != self.currency
        ):
            raise ValueError("RECONCILIATION_CONTRIBUTION_MISMATCH")
        skus = [row.sku_key for row in self.rows]
        if skus != sorted(set(skus)):
            raise ValueError("RECONCILIATION_ROW_ORDER")
        if any(not sku.startswith(f"{self.shop_key}/") for sku in skus):
            raise ValueError("RECONCILIATION_ROW_SHOP")
        shipment_ids = [item.shipment_id for item in self.unallocated]
        if shipment_ids != sorted(set(shipment_ids)):
            raise ValueError("RECONCILIATION_UNALLOCATED_ORDER")
        expected = sorted(
            {locator for row in self.rows for locator in row.unexplained}
            | {item.locator for item in self.unallocated}
        )
        if list(self.unexplained) != expected:
            raise ValueError("RECONCILIATION_UNEXPLAINED_SET")
        complete = (
            contributing.completeness == "COMPLETE"
            and not self.unallocated
            and not self.unexplained
            and all(row.state == "COMPLETE" for row in self.rows)
        )
        if (self.state == "COMPLETE") != complete:
            raise ValueError("RECONCILIATION_STATE")
        if self.state == "COMPLETE":

            def total(values: list[str]) -> Decimal:
                return sum((parse_amount(value) for value in values), Decimal(0))

            net_sales = total([cast(str, row.net_sales) for row in self.rows])
            fees = total([cast(str, row.marketplace_fees) for row in self.rows])
            cogs = total([cast(str, row.cogs) for row in self.rows])
            freight = total([cast(str, row.inbound_freight) for row in self.rows])
            contribution = total([cast(str, row.contribution) for row in self.rows])
            if (
                contributing.net_sales is None
                or contributing.cogs is None
                or contributing.marketplace_fees is None
                or contributing.inbound_freight_allocated is None
                or contributing.contribution is None
            ):
                raise ValueError("RECONCILIATION_TOTAL_MISSING")
            if net_sales != parse_amount(contributing.net_sales):
                raise ValueError("RECONCILIATION_TOTAL_NET_SALES")
            if fees != parse_amount(contributing.marketplace_fees):
                raise ValueError("RECONCILIATION_TOTAL_FEES")
            if cogs != parse_amount(contributing.cogs):
                raise ValueError("RECONCILIATION_TOTAL_COGS")
            if freight != parse_amount(contributing.inbound_freight_allocated):
                raise ValueError("RECONCILIATION_TOTAL_FREIGHT")
            if contribution != parse_amount(contributing.contribution):
                raise ValueError("RECONCILIATION_TOTAL_CONTRIBUTION")
        elif self.state == "UNKNOWN":
            if contributing.inbound_freight_allocated is not None:
                raise ValueError("RECONCILIATION_UNKNOWN_FREIGHT_KNOWN")
            if any(row.state != "UNKNOWN" for row in self.rows):
                raise ValueError("RECONCILIATION_UNKNOWN_ROWS")
        return self
