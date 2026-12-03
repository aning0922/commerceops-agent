"""结算交易导入：受限文件解析、映射、逐行身份与幂等校验、确认策略。无 I/O。"""

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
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
FEE_CODES = frozenset({"sale", "refund", "commission", "fulfillment"})
TRANSACTION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
SKU_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
RAW_AMOUNT = re.compile(r"-?(0|[1-9][0-9]{0,19})(\.[0-9]{0,9})?")
QUANTITY = re.compile(r"[+-]?[0-9]{1,6}")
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
    code: dto.SettlementIssueCode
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


def preview_digest(preview: dto.SettlementPreview) -> str:
    """从预览内容重算 job_digest；确认时不得信任库内旧摘要。"""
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
                dto.SettlementIssue(row=row, column=item.column, code=item.code, detail=item.detail)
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


def confirm_policy(
    job: JobRecord,
    command: dto.ConfirmLedgerImport,
    *,
    now: datetime,
    committed_file: bool,
    ledger_keys: frozenset[tuple[str, str]],
) -> None:
    if job.state != "READY":
        raise dto.LedgerRejected("NOT_CONFIRMABLE")
    if job.row_count != len(job.lines) or command.expected_job_digest != job.job_digest:
        raise dto.LedgerRejected("VERSION_CONFLICT")
    if now.utcoffset() is None or now >= job.expires_at:
        raise dto.LedgerRejected("IMPORT_EXPIRED")
    if committed_file:
        raise dto.LedgerRejected("DUPLICATE_IMPORT")
    keys = [(line.transaction_id, line.fee_code) for line in job.lines]
    if len(set(keys)) != len(keys):
        raise dto.LedgerRejected("DUPLICATE_LEDGER_ROW")
    if set(keys) & ledger_keys:
        raise dto.LedgerRejected("LEDGER_CONFLICT")
