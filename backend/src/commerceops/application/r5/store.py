"""R5 结算导入任务/回执/结算行持久化。单事务、无重试；唯一约束是最终防重。"""

from typing import Any
from uuid import UUID, uuid4

from psycopg import errors
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from commerceops.application.r5 import contracts as dto
from commerceops.application.r5 import ledger
from commerceops.domain.commerce_values import canonical_bytes
from commerceops.infrastructure.database import DatabaseSettings, connect

# 并发冲突（死锁/序列化失败/锁不可用）统一为可重试冲突码，不泄露数据库细节。
RETRYABLE_DB_ERRORS = (
    errors.DeadlockDetected,
    errors.SerializationFailure,
    errors.LockNotAvailable,
)


def _job_ref(row: dict[str, Any]) -> dto.StoredJobRef:
    return dto.StoredJobRef(
        job_id=row["id"],
        preview_key=row["preview_key"],
        state=row["state"],
        job_digest=row["job_digest"],
        file_digest=row["file_digest"],
        row_count=row["row_count"],
        issue_count=row["issue_count"],
        created_at=row["created_at"],
        expires_at=row["expires_at"],
    )


def _receipt(row: dict[str, Any]) -> dto.LedgerImportReceipt:
    return dto.LedgerImportReceipt(
        receipt_id=row["id"],
        job_id=row["job_id"],
        shop_id=row["shop_id"],
        request_key=row["request_key"],
        file_digest=row["file_digest"],
        payload_digest=row["payload_digest"],
        row_count=row["row_count"],
        committed_at=row["committed_at"],
    )


def _receipt_row(db: Any, shop_id: UUID, request_key: UUID) -> dict[str, Any] | None:
    row: dict[str, Any] | None = db.execute(
        "SELECT * FROM business.r5_import_receipts WHERE shop_id=%s AND request_key=%s",
        (shop_id, request_key),
    ).fetchone()
    return row


class R5LedgerStore:
    def __init__(self, settings: DatabaseSettings) -> None:
        self.settings = settings

    def save_preview(
        self, shop_id: UUID, preview: dto.SettlementPreview, *, request_key: UUID
    ) -> dto.StoredJobRef:
        if preview.state == "DISCOVERED":
            raise dto.LedgerRejected("NOT_CONFIRMABLE")
        canonical = canonical_bytes(preview.model_dump(mode="json")).decode()
        with connect(self.settings) as db:
            shop = db.execute(
                "SELECT organization_id FROM business.shops WHERE id=%s", (shop_id,)
            ).fetchone()
            if shop is None:
                raise dto.LedgerRejected("RESOURCE_NOT_FOUND")
            job_id = uuid4()
            row = db.execute(
                """INSERT INTO business.r5_import_jobs
                (id, organization_id, shop_id, preview_key, file_digest, job_digest, state,
                 row_count, issue_count, canonical_preview, expires_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, clock_timestamp() + interval '10 minutes')
                ON CONFLICT (shop_id, preview_key) DO NOTHING
                RETURNING *""",
                (
                    job_id,
                    shop["organization_id"],
                    shop_id,
                    request_key,
                    preview.file_digest,
                    preview.job_digest,
                    preview.state,
                    preview.row_count,
                    preview.issue_count,
                    canonical,
                ),
            ).fetchone()
            if row is None:
                row = db.execute(
                    """SELECT * FROM business.r5_import_jobs
                    WHERE shop_id=%s AND preview_key=%s""",
                    (shop_id, request_key),
                ).fetchone()
                if row is None:
                    raise dto.LedgerRejected("RESOURCE_NOT_FOUND")
                if row["job_digest"] != preview.job_digest:
                    raise dto.LedgerRejected("IDEMPOTENCY_CONFLICT")
            return _job_ref(row)

    def job(self, job_id: UUID) -> dto.StoredJobRef | None:
        with connect(self.settings) as db:
            row: dict[str, Any] | None = db.execute(
                "SELECT * FROM business.r5_import_jobs WHERE id=%s", (job_id,)
            ).fetchone()
        return _job_ref(row) if row is not None else None

    def confirm(self, command: dto.ConfirmLedgerImport) -> dto.LedgerImportReceipt:
        try:
            with connect(self.settings) as db:
                existing = _receipt_row(db, command.shop_id, command.request_key)
                if existing is not None:
                    return self._replayed(existing, command)
                row = db.execute(
                    """SELECT * FROM business.r5_import_jobs
                    WHERE id=%s AND shop_id=%s FOR UPDATE""",
                    (command.job_id, command.shop_id),
                ).fetchone()
                if row is None:
                    raise dto.LedgerRejected("JOB_NOT_FOUND")
                # A concurrent confirm with the same request_key may commit while we wait for
                # the row lock; the fresh statement snapshot then replays its receipt.
                existing = _receipt_row(db, command.shop_id, command.request_key)
                if existing is not None:
                    return self._replayed(existing, command)
                try:
                    preview = dto.SettlementPreview.model_validate_json(row["canonical_preview"])
                except ValidationError:
                    raise dto.LedgerRejected("PREVIEW_TAMPERED") from None
                # P2-03：确认时重算摘要，不信任库内可能被篡改的 canonical_preview。
                if (
                    preview.file_digest != row["file_digest"]
                    or ledger.preview_digest(preview) != row["job_digest"]
                ):
                    raise dto.LedgerRejected("PREVIEW_TAMPERED")
                now_row = db.execute("SELECT clock_timestamp() AS now").fetchone()
                if now_row is None:
                    raise dto.LedgerRejected("RESOURCE_NOT_FOUND")
                now = now_row["now"]
                committed = (
                    db.execute(
                        """SELECT 1 FROM business.r5_import_jobs
                        WHERE shop_id=%s AND file_digest=%s AND state='COMMITTED' AND id<>%s""",
                        (command.shop_id, row["file_digest"], command.job_id),
                    ).fetchone()
                    is not None
                )
                keys = sorted({line.transaction_id for line in preview.lines})
                existing_keys: frozenset[tuple[str, str]] = frozenset()
                if keys:
                    ledger_rows = db.execute(
                        """SELECT transaction_id, fee_code FROM business.r5_settlement_rows
                        WHERE shop_id=%s AND transaction_id = ANY(%s)""",
                        (command.shop_id, keys),
                    ).fetchall()
                    existing_keys = frozenset(
                        (item["transaction_id"], item["fee_code"]) for item in ledger_rows
                    )
                job = ledger.JobRecord(
                    job_id=row["id"],
                    shop_id=row["shop_id"],
                    state=row["state"],
                    file_digest=row["file_digest"],
                    job_digest=row["job_digest"],
                    row_count=row["row_count"],
                    expires_at=row["expires_at"],
                    lines=preview.lines,
                )
                ledger.confirm_policy(
                    job,
                    command,
                    now=now,
                    committed_file=committed,
                    ledger_keys=existing_keys,
                )
                receipt = db.execute(
                    """INSERT INTO business.r5_import_receipts
                    (id, job_id, organization_id, shop_id, request_key, file_digest,
                     payload_digest, row_count)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                    (
                        uuid4(),
                        command.job_id,
                        row["organization_id"],
                        command.shop_id,
                        command.request_key,
                        row["file_digest"],
                        row["job_digest"],
                        len(preview.lines),
                    ),
                ).fetchone()
                for line in preview.lines:
                    db.execute(
                        """INSERT INTO business.r5_settlement_rows
                        (job_id, row_number, organization_id, shop_id, transaction_id, sku,
                         sku_key, fee_code, quantity, amount, currency, occurred_at, source_ref)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (
                            command.job_id,
                            line.row,
                            row["organization_id"],
                            command.shop_id,
                            line.transaction_id,
                            line.sku,
                            line.sku_key,
                            line.fee_code,
                            line.quantity,
                            dto.parse_amount(line.amount),
                            line.currency,
                            line.occurred_at,
                            _source_ref(line, command.job_id),
                        ),
                    )
                db.execute(
                    """UPDATE business.r5_import_jobs
                    SET state='COMMITTED', committed_at=clock_timestamp() WHERE id=%s""",
                    (command.job_id,),
                )
                if receipt is None:
                    raise dto.LedgerRejected("RESOURCE_NOT_FOUND")
                return _receipt(receipt)
        except errors.UniqueViolation as error:
            return self._unique_violation(command, error)
        except RETRYABLE_DB_ERRORS:
            raise dto.LedgerRejected("CONCURRENT_CONFLICT") from None

    def _unique_violation(
        self, command: dto.ConfirmLedgerImport, error: errors.UniqueViolation
    ) -> dto.LedgerImportReceipt:
        name = error.diag.constraint_name if error.diag is not None else None
        if name == "r5_import_receipts_shop_request_key":
            with connect(self.settings) as db:
                row = _receipt_row(db, command.shop_id, command.request_key)
            if row is not None:
                return self._replayed(row, command)
            raise dto.LedgerRejected("IDEMPOTENCY_CONFLICT") from None
        if name == "r5_import_jobs_committed_file":
            raise dto.LedgerRejected("DUPLICATE_IMPORT") from None
        if name == "r5_settlement_rows_shop_ledger_key":
            raise dto.LedgerRejected("LEDGER_CONFLICT") from None
        raise error

    @staticmethod
    def _replayed(row: dict[str, Any], command: dto.ConfirmLedgerImport) -> dto.LedgerImportReceipt:
        receipt = _receipt(row)
        if (
            receipt.job_id != command.job_id
            or receipt.payload_digest != command.expected_job_digest
        ):
            raise dto.LedgerRejected("IDEMPOTENCY_CONFLICT")
        return receipt

    def lookup(self, shop_id: UUID, request_key: UUID) -> dto.LedgerImportLookup:
        with connect(self.settings) as db:
            row = _receipt_row(db, shop_id, request_key)
        return dto.LedgerImportLookup(
            shop_id=shop_id,
            request_key=request_key,
            status="COMMITTED" if row is not None else "UNKNOWN",
            receipt=_receipt(row) if row is not None else None,
        )


def _source_ref(line: dto.SettlementLine, job_id: UUID) -> Jsonb:
    ref = dto.CostSourceRef(
        kind="imported_synthetic",
        job_id=job_id,
        file_digest=line.source_ref.file_digest,
        row=line.row,
    )
    return Jsonb(ref.model_dump(mode="json"))
