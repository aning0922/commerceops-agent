"""结算交易导入：受限文件解析、映射、逐行身份与幂等校验、确认策略。无 I/O。"""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal, cast
from uuid import UUID

from pydantic import ValidationError

from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.identity import IdentityIndex
from commerceops.application.v4_demo.contracts import Currency
from commerceops.application.v41.imports import FileRejected, parse_file
from commerceops.domain.commerce_values import facts_hash

MAX_ISSUES = 100
# 与 ShipmentRecord.lines / FreightAllocation.allocations 的 100 行上限对齐：
# 一个 shipment 的“有效不同 SKU 数”（最新版本）超过 100 时，读回/分摊会触发合同拒绝，
# 所以在预览、确认与纯分组三处都显式拒绝，而不是让 pydantic 在事后抛 ValidationError。
MAX_SHIPMENT_SKUS = 100
FEE_CODES = frozenset({"sale", "refund", "commission", "fulfillment"})
FREIGHT_MODES = frozenset({"quantity", "billed_weight", "billed_volume", "value"})
COST_PROVENANCE = frozenset({"imported", "reference", "manual"})
FREIGHT_PROVENANCE = frozenset({"imported", "manual"})
TRANSACTION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
SKU_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
RAW_AMOUNT = re.compile(r"-?(0|[1-9][0-9]{0,19})(\.[0-9]{0,9})?")
QUANTITY = re.compile(r"[+-]?[0-9]{1,6}")
DATE_TEXT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
DANGEROUS_PREFIXES = ("=", "+", "@", "'=")


@dataclass(frozen=True)
class JobRecord:
    """确认策略所需的最小任务视图；行来自已发布预览。"""

    job_id: UUID
    shop_id: UUID
    state: Literal["READY", "INVALID", "COMMITTED", "SUPERSEDED"]
    file_digest: str
    job_digest: str
    row_count: int
    expires_at: datetime
    lines: tuple[dto.SettlementLine, ...]


@dataclass(frozen=True)
class ReportedIssue:
    column: str | None
    code: str
    detail: str | None = None


def _canonical_amount(text: str) -> str:
    if RAW_AMOUNT.fullmatch(text) is None:
        raise ValueError("INVALID_AMOUNT")
    try:
        return dto.render_amount(Decimal(text))
    except (InvalidOperation, ValueError):
        raise ValueError("INVALID_AMOUNT") from None


def _timestamp(text: str) -> datetime:
    if not text or text != text.strip():
        raise ValueError("INVALID_TIMESTAMP")
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError("INVALID_TIMESTAMP") from None
    if value.utcoffset() is None:
        raise ValueError("INVALID_TIMESTAMP")
    return value.astimezone(UTC)


def _date(text: str) -> date:
    if DATE_TEXT.fullmatch(text) is None:
        raise ValueError("INVALID_DATE")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError("INVALID_DATE") from None


def _nonnegative_amount(text: str) -> str:
    value = _canonical_amount(text)
    amount = Decimal(value)
    exponent = amount.as_tuple().exponent
    if amount < 0 or (isinstance(exponent, int) and exponent < -5):
        raise ValueError("INVALID_AMOUNT")
    return value


def _dangerous(value: str) -> bool:
    return value.lstrip().startswith(DANGEROUS_PREFIXES)


def _material(
    shop_key: str,
    file_digest: str,
    mapping: dto.SettlementColumnMapping | None,
    headers: tuple[str, ...],
    row_count: int,
    issues: tuple[dto.SettlementIssue, ...],
    lines: tuple[dto.SettlementLine, ...],
) -> dict[str, object]:
    return {
        "shop_key": shop_key,
        "file_digest": file_digest,
        "mapping": mapping.model_dump(mode="json") if mapping else None,
        "headers": list(headers),
        "row_count": row_count,
        "issues": [issue.model_dump(mode="json") for issue in issues],
        "lines": [line.model_dump(mode="json") for line in lines],
        "parser_version": "v41-parser-1",
        "import_schema_version": "r5-ledger-1",
    }


def preview_digest(preview: dto.ImportPreview) -> str:
    """从预览内容重算 job_digest；确认时不得信任库内旧摘要。"""
    if isinstance(preview, dto.SkuCostPreview):
        return facts_hash(_cost_material(preview))
    if isinstance(preview, dto.FreightBatchPreview):
        return facts_hash(_freight_material(preview))
    return facts_hash(
        _material(
            preview.shop_key,
            preview.file_digest,
            preview.mapping,
            preview.headers,
            preview.row_count,
            preview.issues,
            preview.lines,
        )
    )


def _build(
    shop_key: str,
    state: Literal["DISCOVERED", "READY", "INVALID"],
    file_digest: str,
    mapping: dto.SettlementColumnMapping | None,
    headers: tuple[str, ...],
    row_count: int,
    issues: tuple[dto.SettlementIssue, ...],
    issue_count: int,
    lines: tuple[dto.SettlementLine, ...],
) -> dto.SettlementPreview:
    digest = facts_hash(
        _material(shop_key, file_digest, mapping, headers, row_count, issues, lines)
    )
    return dto.SettlementPreview(
        shop_key=shop_key,
        state=state,
        file_digest=file_digest,
        mapping=mapping,
        headers=headers,
        row_count=row_count,
        issue_count=issue_count,
        issues=issues,
        lines=lines,
        confirmable=state == "READY",
        job_digest=digest,
    )


def preview_settlement(
    data: bytes,
    *,
    shop_key: str,
    file_format: Literal["csv", "xlsx"],
    mapping: dto.SettlementColumnMapping | None,
    index: IdentityIndex,
    existing_ledger_keys: frozenset[tuple[str, str]] = frozenset(),
) -> dto.SettlementPreview:
    try:
        table = parse_file(data, file_format)
    except FileRejected as error:
        issues: tuple[dto.SettlementIssue, ...] = (
            dto.SettlementIssue(row=0, column=None, code="FILE_REJECTED", detail=str(error)[:120]),
        )
        return _build(
            shop_key, "INVALID", hashlib.sha256(data).hexdigest(), mapping, (), 0, issues, 1, ()
        )
    if mapping is None:
        return _build(
            shop_key,
            "DISCOVERED",
            table.file_digest,
            None,
            table.headers,
            len(table.rows),
            (),
            0,
            (),
        )
    positions = {header: index for index, header in enumerate(table.headers)}
    missing = sorted(
        {
            name
            for name in mapping.model_dump().values()
            if name is not None and name not in positions
        }
    )
    if missing:
        issues = tuple(
            dto.SettlementIssue(row=0, column=name, code="MAPPING_COLUMN_MISSING")
            for name in missing
        )
        return _build(
            shop_key,
            "INVALID",
            table.file_digest,
            mapping,
            table.headers,
            len(table.rows),
            issues,
            len(issues),
            (),
        )
    if not table.rows:
        issues = (dto.SettlementIssue(row=0, column=None, code="EMPTY_DATA"),)
        return _build(
            shop_key, "INVALID", table.file_digest, mapping, table.headers, 0, issues, 1, ()
        )
    collected: list[dto.SettlementIssue] = []
    issue_count = 0

    def report(row: int, item: ReportedIssue) -> None:
        nonlocal issue_count
        issue_count += 1
        if len(collected) < MAX_ISSUES:
            collected.append(
                dto.SettlementIssue(
                    row=row,
                    column=item.column,
                    code=cast(dto.SettlementIssueCode, item.code),
                    detail=item.detail,
                )
            )

    lines: list[dto.SettlementLine] = []
    seen: set[tuple[str, str]] = set()
    for number, row in enumerate(table.rows, start=2):
        if len(row) != len(table.headers):
            report(number, ReportedIssue(None, "INVALID_ROW_WIDTH"))
            continue
        formula_column = next(
            (header for header, value in zip(table.headers, row, strict=True) if _dangerous(value)),
            None,
        )
        if formula_column is not None:
            report(number, ReportedIssue(formula_column, "FORMULA_REJECTED"))
            continue
        line, problems = _line(
            number,
            row,
            shop_key=shop_key,
            file_digest=table.file_digest,
            positions=positions,
            mapping=mapping,
            index=index,
        )
        if problems:
            for item in problems:
                report(number, item)
            continue
        if line is None:
            report(number, ReportedIssue(None, "INVALID_AMOUNT"))
            continue
        key = (line.transaction_id, line.fee_code)
        if key in seen:
            report(number, ReportedIssue(mapping.transaction_id, "DUPLICATE_LEDGER_KEY"))
            continue
        if key in existing_ledger_keys:
            report(number, ReportedIssue(mapping.transaction_id, "LEDGER_KEY_EXISTS"))
            continue
        seen.add(key)
        lines.append(line)
    ready = issue_count == 0
    return _build(
        shop_key,
        "READY" if ready else "INVALID",
        table.file_digest,
        mapping,
        table.headers,
        len(table.rows),
        tuple(collected),
        issue_count,
        tuple(lines) if ready else (),
    )


def _line(
    number: int,
    row: tuple[str, ...],
    *,
    shop_key: str,
    file_digest: str,
    positions: dict[str, int],
    mapping: dto.SettlementColumnMapping,
    index: IdentityIndex,
) -> tuple[dto.SettlementLine | None, list[ReportedIssue]]:
    problems: list[ReportedIssue] = []
    transaction_id = row[positions[mapping.transaction_id]].strip()
    sku = row[positions[mapping.sku]].strip()
    fee_text = row[positions[mapping.fee_code]].strip()
    amount_text = row[positions[mapping.amount]].strip()
    currency = row[positions[mapping.currency]].strip()
    occurred_text = row[positions[mapping.occurred_at]].strip()
    quantity_text = row[positions[mapping.quantity]].strip() if mapping.quantity else ""
    if TRANSACTION_ID.fullmatch(transaction_id) is None:
        problems.append(ReportedIssue(mapping.transaction_id, "INVALID_TRANSACTION_ID"))
    identity: dto.SkuIdentity | None = None
    if SKU_LABEL.fullmatch(sku) is None:
        problems.append(ReportedIssue(mapping.sku, "INVALID_SKU"))
    else:
        try:
            identity = index.resolve_sku(shop_key, sku)
        except dto.IdentityRejected as rejected:
            if rejected.code == "CROSS_SHOP_SKU":
                problems.append(
                    ReportedIssue(mapping.sku, "CROSS_SHOP_SKU", ",".join(rejected.shops))
                )
            else:
                problems.append(ReportedIssue(mapping.sku, "UNKNOWN_SKU"))
    if fee_text not in FEE_CODES:
        problems.append(ReportedIssue(mapping.fee_code, "INVALID_FEE_CODE"))
    amount: str | None = None
    try:
        amount = _canonical_amount(amount_text)
    except ValueError:
        problems.append(ReportedIssue(mapping.amount, "INVALID_AMOUNT"))
    if identity is not None and currency != identity.currency:
        problems.append(ReportedIssue(mapping.currency, "CURRENCY_MISMATCH"))
    quantity = 0
    quantity_ok = True
    if mapping.quantity:
        if QUANTITY.fullmatch(quantity_text) is None:
            problems.append(ReportedIssue(mapping.quantity, "INVALID_QUANTITY"))
            quantity_ok = False
        else:
            quantity = int(quantity_text)
    occurred_at: datetime | None = None
    try:
        occurred_at = _timestamp(occurred_text)
    except ValueError:
        problems.append(ReportedIssue(mapping.occurred_at, "INVALID_TIMESTAMP"))
    if amount is not None and quantity_ok and fee_text in FEE_CODES:
        signed = dto.parse_amount(amount)
        if fee_text == "sale" and not (quantity > 0 and signed > 0):
            if quantity <= 0:
                problems.append(ReportedIssue(mapping.quantity, "INVALID_QUANTITY"))
            else:
                problems.append(ReportedIssue(mapping.amount, "INVALID_AMOUNT"))
        if fee_text == "refund" and not (quantity < 0 and signed < 0):
            if quantity >= 0:
                problems.append(ReportedIssue(mapping.quantity, "INVALID_QUANTITY"))
            else:
                problems.append(ReportedIssue(mapping.amount, "INVALID_AMOUNT"))
        if fee_text in ("commission", "fulfillment") and not (quantity == 0 and signed < 0):
            if quantity != 0:
                problems.append(ReportedIssue(mapping.quantity, "INVALID_QUANTITY"))
            else:
                problems.append(ReportedIssue(mapping.amount, "INVALID_AMOUNT"))
    if problems or identity is None or amount is None or occurred_at is None:
        return None, problems
    try:
        line = dto.SettlementLine(
            row=number,
            transaction_id=transaction_id,
            shop_key=shop_key,
            sku=identity.sku,
            sku_key=identity.sku_key,
            fee_code=cast(dto.FeeCode, fee_text),
            quantity=quantity,
            amount=amount,
            currency=cast(Currency, currency),
            occurred_at=occurred_at,
            source_ref=dto.CostSourceRef(
                kind="imported_synthetic",
                row=number,
                file_digest=file_digest,
            ),
        )
    except ValidationError:
        return None, [ReportedIssue(None, "INVALID_AMOUNT")]
    return line, []


def _common_confirm(
    *,
    state: str,
    row_count: int,
    line_count: int,
    job_digest: str,
    expires_at: datetime,
    command: dto.ConfirmLedgerImport,
    now: datetime,
    committed_file: bool,
) -> None:
    if state != "READY":
        raise dto.LedgerRejected("NOT_CONFIRMABLE")
    if row_count != line_count or command.expected_job_digest != job_digest:
        raise dto.LedgerRejected("VERSION_CONFLICT")
    if now.utcoffset() is None or now >= expires_at:
        raise dto.LedgerRejected("IMPORT_EXPIRED")
    if committed_file:
        raise dto.LedgerRejected("DUPLICATE_IMPORT")


def confirm_policy(
    job: JobRecord,
    command: dto.ConfirmLedgerImport,
    *,
    now: datetime,
    committed_file: bool,
    ledger_keys: frozenset[tuple[str, str]],
) -> None:
    _common_confirm(
        state=job.state,
        row_count=job.row_count,
        line_count=len(job.lines),
        job_digest=job.job_digest,
        expires_at=job.expires_at,
        command=command,
        now=now,
        committed_file=committed_file,
    )
    keys = [(line.transaction_id, line.fee_code) for line in job.lines]
    if len(set(keys)) != len(keys):
        raise dto.LedgerRejected("DUPLICATE_LEDGER_ROW")
    if set(keys) & ledger_keys:
        raise dto.LedgerRejected("LEDGER_CONFLICT")


def _cost_material_from(
    shop_key: str,
    file_digest: str,
    mapping: dto.SkuCostColumnMapping | None,
    headers: tuple[str, ...],
    row_count: int,
    issues: tuple[dto.SkuCostIssue, ...],
    lines: tuple[dto.SkuCostLine, ...],
) -> dict[str, object]:
    return {
        "kind": "sku_cost",
        "shop_key": shop_key,
        "file_digest": file_digest,
        "mapping": mapping.model_dump(mode="json") if mapping else None,
        "headers": list(headers),
        "row_count": row_count,
        "issues": [issue.model_dump(mode="json") for issue in issues],
        "lines": [line.model_dump(mode="json") for line in lines],
        "parser_version": "v41-parser-1",
        "import_schema_version": "r5-cost-1",
    }


def _cost_material(preview: dto.SkuCostPreview) -> dict[str, object]:
    return _cost_material_from(
        preview.shop_key,
        preview.file_digest,
        preview.mapping,
        preview.headers,
        preview.row_count,
        preview.issues,
        preview.lines,
    )


def _build_cost(
    shop_key: str,
    state: Literal["DISCOVERED", "READY", "INVALID"],
    file_digest: str,
    mapping: dto.SkuCostColumnMapping | None,
    headers: tuple[str, ...],
    row_count: int,
    issues: tuple[dto.SkuCostIssue, ...],
    issue_count: int,
    lines: tuple[dto.SkuCostLine, ...],
) -> dto.SkuCostPreview:
    digest = facts_hash(
        _cost_material_from(shop_key, file_digest, mapping, headers, row_count, issues, lines)
    )
    return dto.SkuCostPreview(
        shop_key=shop_key,
        state=state,
        file_digest=file_digest,
        mapping=mapping,
        headers=headers,
        row_count=row_count,
        issue_count=issue_count,
        issues=issues,
        lines=lines,
        confirmable=state == "READY",
        job_digest=digest,
    )


def preview_sku_cost(
    data: bytes,
    *,
    shop_key: str,
    file_format: Literal["csv", "xlsx"],
    mapping: dto.SkuCostColumnMapping | None,
    index: IdentityIndex,
    existing_cost_keys: frozenset[str] = frozenset(),
    supersede: bool = False,
) -> dto.SkuCostPreview:
    try:
        table = parse_file(data, file_format)
    except FileRejected as error:
        issues: tuple[dto.SkuCostIssue, ...] = (
            dto.SkuCostIssue(row=0, column=None, code="FILE_REJECTED", detail=str(error)[:120]),
        )
        return _build_cost(
            shop_key, "INVALID", hashlib.sha256(data).hexdigest(), mapping, (), 0, issues, 1, ()
        )
    if mapping is None:
        return _build_cost(
            shop_key,
            "DISCOVERED",
            table.file_digest,
            None,
            table.headers,
            len(table.rows),
            (),
            0,
            (),
        )
    positions = {header: position for position, header in enumerate(table.headers)}
    missing = sorted(
        {
            name
            for name in mapping.model_dump().values()
            if name is not None and name not in positions
        }
    )
    if missing:
        issues = tuple(
            dto.SkuCostIssue(row=0, column=name, code="MAPPING_COLUMN_MISSING") for name in missing
        )
        return _build_cost(
            shop_key,
            "INVALID",
            table.file_digest,
            mapping,
            table.headers,
            len(table.rows),
            issues,
            len(issues),
            (),
        )
    if not table.rows:
        issues = (dto.SkuCostIssue(row=0, column=None, code="EMPTY_DATA"),)
        return _build_cost(
            shop_key, "INVALID", table.file_digest, mapping, table.headers, 0, issues, 1, ()
        )
    collected: list[dto.SkuCostIssue] = []
    issue_count = 0

    def report(row: int, item: ReportedIssue) -> None:
        nonlocal issue_count
        issue_count += 1
        if len(collected) < MAX_ISSUES:
            collected.append(
                dto.SkuCostIssue(
                    row=row,
                    column=item.column,
                    code=cast(dto.SkuCostIssueCode, item.code),
                    detail=item.detail,
                )
            )

    lines: list[dto.SkuCostLine] = []
    seen: set[str] = set()
    for number, row in enumerate(table.rows, start=2):
        if len(row) != len(table.headers):
            report(number, ReportedIssue(None, "INVALID_ROW_WIDTH"))
            continue
        formula_column = next(
            (header for header, value in zip(table.headers, row, strict=True) if _dangerous(value)),
            None,
        )
        if formula_column is not None:
            report(number, ReportedIssue(formula_column, "FORMULA_REJECTED"))
            continue
        line, problems = _cost_line(
            number,
            row,
            shop_key=shop_key,
            file_digest=table.file_digest,
            positions=positions,
            mapping=mapping,
            index=index,
        )
        if problems:
            for item in problems:
                report(number, item)
            continue
        if line is None:
            report(number, ReportedIssue(None, "INVALID_AMOUNT"))
            continue
        if line.cost_key in seen:
            report(number, ReportedIssue(mapping.sku, "DUPLICATE_COST_KEY"))
            continue
        if line.cost_key in existing_cost_keys and not supersede:
            report(number, ReportedIssue(mapping.sku, "COST_KEY_EXISTS"))
            continue
        seen.add(line.cost_key)
        lines.append(line)
    ready = issue_count == 0
    return _build_cost(
        shop_key,
        "READY" if ready else "INVALID",
        table.file_digest,
        mapping,
        table.headers,
        len(table.rows),
        tuple(collected),
        issue_count,
        tuple(lines) if ready else (),
    )


def _cost_window(
    row: tuple[str, ...],
    *,
    positions: dict[str, int],
    mapping: dto.SkuCostColumnMapping,
) -> tuple[date | None, date | None, list[ReportedIssue]]:
    problems: list[ReportedIssue] = []
    from_text = row[positions[mapping.effective_from]].strip() if mapping.effective_from else ""
    to_text = row[positions[mapping.effective_to]].strip() if mapping.effective_to else ""
    if bool(from_text) != bool(to_text):
        problems.append(
            ReportedIssue(
                mapping.effective_from or mapping.effective_to, "EFFECTIVE_WINDOW_INCOMPLETE"
            )
        )
        return None, None, problems
    if not from_text:
        return None, None, problems
    effective_from: date | None = None
    effective_to: date | None = None
    try:
        effective_from = _date(from_text)
    except ValueError:
        problems.append(ReportedIssue(mapping.effective_from, "INVALID_DATE"))
    try:
        effective_to = _date(to_text)
    except ValueError:
        problems.append(ReportedIssue(mapping.effective_to, "INVALID_DATE"))
    if effective_from is not None and effective_to is not None and effective_from > effective_to:
        problems.append(ReportedIssue(mapping.effective_from, "EFFECTIVE_WINDOW_ORDER"))
        return None, None, problems
    return effective_from, effective_to, problems


def _cost_line(
    number: int,
    row: tuple[str, ...],
    *,
    shop_key: str,
    file_digest: str,
    positions: dict[str, int],
    mapping: dto.SkuCostColumnMapping,
    index: IdentityIndex,
) -> tuple[dto.SkuCostLine | None, list[ReportedIssue]]:
    problems: list[ReportedIssue] = []
    sku = row[positions[mapping.sku]].strip()
    identity: dto.SkuIdentity | None = None
    if SKU_LABEL.fullmatch(sku) is None:
        problems.append(ReportedIssue(mapping.sku, "INVALID_SKU"))
    else:
        try:
            identity = index.resolve_sku(shop_key, sku)
        except dto.IdentityRejected as rejected:
            if rejected.code == "CROSS_SHOP_SKU":
                problems.append(
                    ReportedIssue(mapping.sku, "CROSS_SHOP_SKU", ",".join(rejected.shops))
                )
            else:
                problems.append(ReportedIssue(mapping.sku, "UNKNOWN_SKU"))
    unit_cost: str | None = None
    try:
        unit_cost = _nonnegative_amount(row[positions[mapping.unit_cost]].strip())
    except ValueError:
        problems.append(ReportedIssue(mapping.unit_cost, "INVALID_AMOUNT"))
    currency = row[positions[mapping.currency]].strip()
    if identity is not None and currency != identity.currency:
        problems.append(ReportedIssue(mapping.currency, "CURRENCY_MISMATCH"))
    provenance_text = row[positions[mapping.provenance]].strip()
    if provenance_text not in COST_PROVENANCE:
        problems.append(ReportedIssue(mapping.provenance, "INVALID_PROVENANCE"))
    effective_from, effective_to, window_problems = _cost_window(
        row, positions=positions, mapping=mapping
    )
    problems.extend(window_problems)
    reference_id = row[positions[mapping.reference_id]].strip() if mapping.reference_id else ""
    source_url = row[positions[mapping.source_url]].strip() if mapping.source_url else ""
    retrieved_text = row[positions[mapping.retrieved_at]].strip() if mapping.retrieved_at else ""
    policy_version = (
        row[positions[mapping.policy_version]].strip() if mapping.policy_version else ""
    )
    retrieved_at: datetime | None = None
    if retrieved_text:
        try:
            retrieved_at = _timestamp(retrieved_text)
        except ValueError:
            problems.append(ReportedIssue(mapping.retrieved_at, "INVALID_TIMESTAMP"))
    if problems or identity is None or unit_cost is None or provenance_text not in COST_PROVENANCE:
        return None, problems
    basis = dto.basis_for_provenance(cast(dto.Provenance, provenance_text))
    source_ref: dto.CostSourceRef | None = None
    try:
        if basis == "reference_rate":
            if (
                not reference_id
                or not source_url
                or not retrieved_text
                or not policy_version
                or effective_from is None
                or effective_to is None
            ):
                problems.append(ReportedIssue(mapping.provenance, "REFERENCE_FIELDS_MISSING"))
            else:
                source_ref = dto.CostSourceRef(
                    kind="reference_rate",
                    reference_id=reference_id,
                    source_url=source_url,
                    retrieved_at=retrieved_at,
                    effective_from=effective_from,
                    effective_to=effective_to,
                    policy_version=policy_version,
                    row=number,
                )
        elif basis == "manual":
            if effective_from is not None:
                if not any(item.code == "HISTORICAL_WINDOW_FORBIDDEN" for item in problems):
                    problems.append(
                        ReportedIssue(mapping.provenance, "HISTORICAL_WINDOW_FORBIDDEN")
                    )
            if not reference_id or not retrieved_text:
                problems.append(ReportedIssue(mapping.provenance, "MANUAL_FIELDS_MISSING"))
            elif retrieved_at is not None:
                source_ref = dto.CostSourceRef(
                    kind="manual",
                    reference_id=reference_id,
                    retrieved_at=retrieved_at,
                    row=number,
                )
        else:
            if effective_from is not None:
                problems.append(ReportedIssue(mapping.provenance, "HISTORICAL_WINDOW_FORBIDDEN"))
            source_ref = dto.CostSourceRef(
                kind="imported_synthetic", row=number, file_digest=file_digest
            )
    except ValidationError:
        problems.append(ReportedIssue(mapping.provenance, "REFERENCE_FIELDS_MISSING"))
    if problems or source_ref is None:
        return None, problems
    cost_key = dto.cost_key_for(
        identity.sku_key,
        dto.basis_for_provenance(cast(dto.Provenance, provenance_text)),
        effective_from,
        effective_to,
    )
    try:
        line = dto.SkuCostLine(
            row=number,
            shop_key=shop_key,
            sku=identity.sku,
            sku_key=identity.sku_key,
            unit_cost=unit_cost,
            currency=cast(Currency, currency),
            provenance=cast(dto.Provenance, provenance_text),
            basis=basis,
            cost_key=cost_key,
            effective_from=effective_from,
            effective_to=effective_to,
            source_ref=source_ref,
        )
    except ValidationError:
        return None, [ReportedIssue(None, "INVALID_AMOUNT")]
    return line, []


def _freight_material_from(
    shop_key: str,
    file_digest: str,
    mapping: dto.FreightBatchColumnMapping | None,
    headers: tuple[str, ...],
    row_count: int,
    issues: tuple[dto.FreightIssue, ...],
    lines: tuple[dto.FreightBatchLine, ...],
) -> dict[str, object]:
    return {
        "kind": "freight_batch",
        "shop_key": shop_key,
        "file_digest": file_digest,
        "mapping": mapping.model_dump(mode="json") if mapping else None,
        "headers": list(headers),
        "row_count": row_count,
        "issues": [issue.model_dump(mode="json") for issue in issues],
        "lines": [line.model_dump(mode="json") for line in lines],
        "parser_version": "v41-parser-1",
        "import_schema_version": "r5-freight-1",
    }


def _freight_material(preview: dto.FreightBatchPreview) -> dict[str, object]:
    return _freight_material_from(
        preview.shop_key,
        preview.file_digest,
        preview.mapping,
        preview.headers,
        preview.row_count,
        preview.issues,
        preview.lines,
    )


def _build_freight(
    shop_key: str,
    state: Literal["DISCOVERED", "READY", "INVALID"],
    file_digest: str,
    mapping: dto.FreightBatchColumnMapping | None,
    headers: tuple[str, ...],
    row_count: int,
    issues: tuple[dto.FreightIssue, ...],
    issue_count: int,
    lines: tuple[dto.FreightBatchLine, ...],
) -> dto.FreightBatchPreview:
    digest = facts_hash(
        _freight_material_from(shop_key, file_digest, mapping, headers, row_count, issues, lines)
    )
    return dto.FreightBatchPreview(
        shop_key=shop_key,
        state=state,
        file_digest=file_digest,
        mapping=mapping,
        headers=headers,
        row_count=row_count,
        issue_count=issue_count,
        issues=issues,
        lines=lines,
        confirmable=state == "READY",
        job_digest=digest,
    )


def preview_freight_batch(
    data: bytes,
    *,
    shop_key: str,
    file_format: Literal["csv", "xlsx"],
    mapping: dto.FreightBatchColumnMapping | None,
    index: IdentityIndex,
    existing_freight_keys: frozenset[str] = frozenset(),
    supersede: bool = False,
) -> dto.FreightBatchPreview:
    try:
        table = parse_file(data, file_format)
    except FileRejected as error:
        issues: tuple[dto.FreightIssue, ...] = (
            dto.FreightIssue(row=0, column=None, code="FILE_REJECTED", detail=str(error)[:120]),
        )
        return _build_freight(
            shop_key, "INVALID", hashlib.sha256(data).hexdigest(), mapping, (), 0, issues, 1, ()
        )
    if mapping is None:
        return _build_freight(
            shop_key,
            "DISCOVERED",
            table.file_digest,
            None,
            table.headers,
            len(table.rows),
            (),
            0,
            (),
        )
    positions = {header: position for position, header in enumerate(table.headers)}
    missing = sorted(
        {
            name
            for name in mapping.model_dump().values()
            if name is not None and name not in positions
        }
    )
    if missing:
        issues = tuple(
            dto.FreightIssue(row=0, column=name, code="MAPPING_COLUMN_MISSING") for name in missing
        )
        return _build_freight(
            shop_key,
            "INVALID",
            table.file_digest,
            mapping,
            table.headers,
            len(table.rows),
            issues,
            len(issues),
            (),
        )
    if not table.rows:
        issues = (dto.FreightIssue(row=0, column=None, code="EMPTY_DATA"),)
        return _build_freight(
            shop_key, "INVALID", table.file_digest, mapping, table.headers, 0, issues, 1, ()
        )
    collected: list[dto.FreightIssue] = []
    issue_count = 0

    def report(row: int, item: ReportedIssue) -> None:
        nonlocal issue_count
        issue_count += 1
        if len(collected) < MAX_ISSUES:
            collected.append(
                dto.FreightIssue(
                    row=row,
                    column=item.column,
                    code=cast(dto.FreightIssueCode, item.code),
                    detail=item.detail,
                )
            )

    lines: list[dto.FreightBatchLine] = []
    seen: set[str] = set()
    groups: dict[str, tuple[str, str, str, datetime]] = {}
    shipment_counts: dict[str, int] = {}
    for number, row in enumerate(table.rows, start=2):
        if len(row) != len(table.headers):
            report(number, ReportedIssue(None, "INVALID_ROW_WIDTH"))
            continue
        formula_column = next(
            (header for header, value in zip(table.headers, row, strict=True) if _dangerous(value)),
            None,
        )
        if formula_column is not None:
            report(number, ReportedIssue(formula_column, "FORMULA_REJECTED"))
            continue
        line, problems = _freight_line(
            number,
            row,
            shop_key=shop_key,
            file_digest=table.file_digest,
            positions=positions,
            mapping=mapping,
            index=index,
        )
        if problems:
            for item in problems:
                report(number, item)
            continue
        if line is None:
            report(number, ReportedIssue(None, "INVALID_AMOUNT"))
            continue
        signature = (
            line.currency,
            line.freight_total,
            line.allocation_basis,
            line.occurred_at,
        )
        prior = groups.setdefault(line.shipment_id, signature)
        if prior != signature:
            report(number, ReportedIssue(mapping.freight_total, "SHIPMENT_CONFLICT"))
            continue
        if line.freight_key in seen:
            report(number, ReportedIssue(mapping.sku, "DUPLICATE_FREIGHT_LINE"))
            continue
        if line.freight_key in existing_freight_keys and not supersede:
            report(number, ReportedIssue(mapping.sku, "FREIGHT_LINE_EXISTS"))
            continue
        shipment_lines = shipment_counts.get(line.shipment_id, 0)
        if shipment_lines >= MAX_SHIPMENT_SKUS:
            report(number, ReportedIssue(mapping.shipment_id, "SHIPMENT_TOO_LARGE"))
            continue
        shipment_counts[line.shipment_id] = shipment_lines + 1
        seen.add(line.freight_key)
        lines.append(line)
    ready = issue_count == 0
    return _build_freight(
        shop_key,
        "READY" if ready else "INVALID",
        table.file_digest,
        mapping,
        table.headers,
        len(table.rows),
        tuple(collected),
        issue_count,
        tuple(lines) if ready else (),
    )


def _freight_line(
    number: int,
    row: tuple[str, ...],
    *,
    shop_key: str,
    file_digest: str,
    positions: dict[str, int],
    mapping: dto.FreightBatchColumnMapping,
    index: IdentityIndex,
) -> tuple[dto.FreightBatchLine | None, list[ReportedIssue]]:
    problems: list[ReportedIssue] = []
    shipment_id = row[positions[mapping.shipment_id]].strip()
    if TRANSACTION_ID.fullmatch(shipment_id) is None:
        problems.append(ReportedIssue(mapping.shipment_id, "INVALID_SHIPMENT_ID"))
    sku = row[positions[mapping.sku]].strip()
    identity: dto.SkuIdentity | None = None
    if SKU_LABEL.fullmatch(sku) is None:
        problems.append(ReportedIssue(mapping.sku, "INVALID_SKU"))
    else:
        try:
            identity = index.resolve_sku(shop_key, sku)
        except dto.IdentityRejected as rejected:
            if rejected.code == "CROSS_SHOP_SKU":
                problems.append(
                    ReportedIssue(mapping.sku, "CROSS_SHOP_SKU", ",".join(rejected.shops))
                )
            else:
                problems.append(ReportedIssue(mapping.sku, "UNKNOWN_SKU"))
    quantity = 0
    quantity_text = row[positions[mapping.quantity]].strip()
    if QUANTITY.fullmatch(quantity_text) is None:
        problems.append(ReportedIssue(mapping.quantity, "INVALID_QUANTITY"))
    else:
        quantity = int(quantity_text)
        if not 0 < quantity <= 100000:
            problems.append(ReportedIssue(mapping.quantity, "INVALID_QUANTITY"))
    weights: dict[str, str | None] = {}
    for name in ("weight_kg", "volume_m3", "goods_value", "freight_total"):
        column = getattr(mapping, name)
        try:
            weights[name] = _nonnegative_amount(row[positions[column]].strip())
        except ValueError:
            weights[name] = None
            problems.append(ReportedIssue(column, "INVALID_AMOUNT"))
    currency = row[positions[mapping.currency]].strip()
    if identity is not None and currency != identity.currency:
        problems.append(ReportedIssue(mapping.currency, "CURRENCY_MISMATCH"))
    mode = row[positions[mapping.allocation_basis]].strip()
    if mode not in FREIGHT_MODES:
        problems.append(ReportedIssue(mapping.allocation_basis, "INVALID_MODE"))
    provenance_text = row[positions[mapping.provenance]].strip()
    if provenance_text not in FREIGHT_PROVENANCE:
        problems.append(ReportedIssue(mapping.provenance, "INVALID_PROVENANCE"))
    occurred_at: datetime | None = None
    try:
        occurred_at = _timestamp(row[positions[mapping.occurred_at]].strip())
    except ValueError:
        problems.append(ReportedIssue(mapping.occurred_at, "INVALID_TIMESTAMP"))
    reference_id = row[positions[mapping.reference_id]].strip() if mapping.reference_id else ""
    retrieved_text = row[positions[mapping.retrieved_at]].strip() if mapping.retrieved_at else ""
    retrieved_at: datetime | None = None
    if retrieved_text:
        try:
            retrieved_at = _timestamp(retrieved_text)
        except ValueError:
            problems.append(ReportedIssue(mapping.retrieved_at, "INVALID_TIMESTAMP"))
    if (
        problems
        or identity is None
        or occurred_at is None
        or provenance_text not in FREIGHT_PROVENANCE
        or any(value is None for value in weights.values())
    ):
        return None, problems
    source_ref: dto.CostSourceRef | None = None
    try:
        if provenance_text == "manual":
            if not reference_id or not retrieved_text:
                problems.append(ReportedIssue(mapping.provenance, "MANUAL_FIELDS_MISSING"))
            elif retrieved_at is not None:
                source_ref = dto.CostSourceRef(
                    kind="manual",
                    reference_id=reference_id,
                    retrieved_at=retrieved_at,
                    row=number,
                )
        else:
            source_ref = dto.CostSourceRef(
                kind="imported_synthetic", row=number, file_digest=file_digest
            )
    except ValidationError:
        problems.append(ReportedIssue(mapping.provenance, "MANUAL_FIELDS_MISSING"))
    if problems or source_ref is None:
        return None, problems
    try:
        line = dto.FreightBatchLine(
            row=number,
            shop_key=shop_key,
            sku=identity.sku,
            sku_key=identity.sku_key,
            shipment_id=shipment_id,
            quantity=quantity,
            weight_kg=cast(str, weights["weight_kg"]),
            volume_m3=cast(str, weights["volume_m3"]),
            goods_value=cast(str, weights["goods_value"]),
            freight_total=cast(str, weights["freight_total"]),
            currency=cast(Currency, currency),
            allocation_basis=cast(dto.FreightMode, mode),
            provenance=cast(dto.FreightProvenance, provenance_text),
            occurred_at=occurred_at,
            freight_key=dto.freight_key_for(shipment_id, identity.sku_key),
            source_ref=source_ref,
        )
    except ValidationError:
        return None, [ReportedIssue(None, "INVALID_AMOUNT")]
    return line, []


@dataclass(frozen=True)
class CostJobRecord:
    job_id: UUID
    shop_id: UUID
    state: Literal["READY", "INVALID", "COMMITTED", "SUPERSEDED"]
    file_digest: str
    job_digest: str
    row_count: int
    expires_at: datetime
    lines: tuple[dto.SkuCostLine, ...]


@dataclass(frozen=True)
class FreightJobRecord:
    job_id: UUID
    shop_id: UUID
    state: Literal["READY", "INVALID", "COMMITTED", "SUPERSEDED"]
    file_digest: str
    job_digest: str
    row_count: int
    expires_at: datetime
    lines: tuple[dto.FreightBatchLine, ...]


def confirm_cost_policy(
    job: CostJobRecord,
    command: dto.ConfirmLedgerImport,
    *,
    now: datetime,
    committed_file: bool,
    cost_keys: frozenset[str],
    allow_existing: bool = False,
) -> None:
    _common_confirm(
        state=job.state,
        row_count=job.row_count,
        line_count=len(job.lines),
        job_digest=job.job_digest,
        expires_at=job.expires_at,
        command=command,
        now=now,
        committed_file=committed_file,
    )
    keys = [line.cost_key for line in job.lines]
    if len(set(keys)) != len(keys):
        raise dto.LedgerRejected("DUPLICATE_LEDGER_ROW")
    if not allow_existing and set(keys) & cost_keys:
        raise dto.LedgerRejected("LEDGER_CONFLICT")


def confirm_freight_policy(
    job: FreightJobRecord,
    command: dto.ConfirmLedgerImport,
    *,
    now: datetime,
    committed_file: bool,
    freight_keys: frozenset[str],
    allow_existing: bool = False,
) -> None:
    _common_confirm(
        state=job.state,
        row_count=job.row_count,
        line_count=len(job.lines),
        job_digest=job.job_digest,
        expires_at=job.expires_at,
        command=command,
        now=now,
        committed_file=committed_file,
    )
    keys = [line.freight_key for line in job.lines]
    if len(set(keys)) != len(keys):
        raise dto.LedgerRejected("DUPLICATE_LEDGER_ROW")
    if not allow_existing and set(keys) & freight_keys:
        raise dto.LedgerRejected("LEDGER_CONFLICT")


def group_shipments(lines: Sequence[dto.FreightBatchLine]) -> tuple[dto.ShipmentRecord, ...]:
    grouped: dict[str, list[dto.FreightBatchLine]] = {}
    for line in sorted(lines, key=lambda row: (row.shipment_id, row.sku_key)):
        grouped.setdefault(line.shipment_id, []).append(line)
    records: list[dto.ShipmentRecord] = []
    for shipment_id in sorted(grouped):
        entries = grouped[shipment_id]
        if len({entry.sku_key for entry in entries}) > MAX_SHIPMENT_SKUS:
            raise dto.LedgerRejected("SHIPMENT_TOO_LARGE")
        first = entries[0]
        signature = (first.currency, first.freight_total, first.allocation_basis, first.occurred_at)
        if any(
            (entry.currency, entry.freight_total, entry.allocation_basis, entry.occurred_at)
            != signature
            for entry in entries[1:]
        ):
            raise dto.LedgerRejected("LEDGER_CONFLICT")
        records.append(
            dto.ShipmentRecord(
                shipment_id=shipment_id,
                mode=first.allocation_basis,
                freight_total=first.freight_total,
                currency=first.currency,
                occurred_at=first.occurred_at,
                source_ref=first.source_ref,
                lines=tuple(
                    dto.FreightLine(
                        sku_key=entry.sku_key,
                        quantity=entry.quantity,
                        weight_kg=entry.weight_kg,
                        volume_m3=entry.volume_m3,
                        goods_value=entry.goods_value,
                    )
                    for entry in entries
                ),
            )
        )
    return tuple(records)
