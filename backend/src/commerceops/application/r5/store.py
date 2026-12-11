"""R5 结算导入任务/回执/结算行持久化。单事务、无重试；唯一约束是最终防重。"""

import json
from typing import Any, cast
from uuid import UUID, uuid4

from psycopg import errors
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from commerceops.application.r5 import contracts as dto
from commerceops.application.r5 import ledger
from commerceops.application.v4_demo.contracts import Currency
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
        self, shop_id: UUID, preview: dto.ImportPreview, *, request_key: UUID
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
                (id, organization_id, shop_id, preview_key, kind, file_digest, job_digest,
                 state, row_count, issue_count, canonical_preview, expires_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                 clock_timestamp() + interval '10 minutes')
                ON CONFLICT (shop_id, preview_key) DO NOTHING
                RETURNING *""",
                (
                    job_id,
                    shop["organization_id"],
                    shop_id,
                    request_key,
                    preview.kind,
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
                if row["job_digest"] != preview.job_digest or row["kind"] != preview.kind:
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
                preview = _preview(row)
                if command.supersede and isinstance(preview, dto.SettlementPreview):
                    raise dto.LedgerRejected("SUPERSEDE_UNSUPPORTED")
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
                if isinstance(preview, dto.SettlementPreview):
                    _confirm_settlement(db, row, preview, command, now, committed)
                    versions: dict[str, tuple[int, UUID | None]] = {}
                elif isinstance(preview, dto.SkuCostPreview):
                    versions = _confirm_cost(db, row, preview, command, now, committed)
                elif isinstance(preview, dto.FreightBatchPreview):
                    versions = _confirm_freight(db, row, preview, command, now, committed)
                else:
                    raise dto.LedgerRejected("KIND_MISMATCH")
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
                _insert_lines(db, row, command, preview, versions)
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
        if name == "r5_sku_costs_shop_cost_key":
            raise dto.LedgerRejected("LEDGER_CONFLICT") from None
        if name == "r5_freight_lines_shop_line_key":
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

    def settlement_lines(self, shop_id: UUID) -> tuple[dto.SettlementLine, ...]:
        """Committed settlement rows as ledger lines for the read-only reconciliation view."""
        with connect(self.settings) as db:
            rows = db.execute(
                """SELECT r.* FROM business.r5_settlement_rows r
                JOIN business.r5_import_jobs j ON j.id=r.job_id
                WHERE r.shop_id=%s AND j.state='COMMITTED'
                ORDER BY r.transaction_id, r.fee_code""",
                (shop_id,),
            ).fetchall()
        return tuple(_settlement_line(row) for row in rows)

    def cost_records(self, shop_id: UUID) -> tuple[dto.CostRecord, ...]:
        """Latest committed version per cost key; old versions stay queryable by version."""
        with connect(self.settings) as db:
            rows = db.execute(
                """SELECT DISTINCT ON (c.cost_key) c.* FROM business.r5_sku_costs c
                JOIN business.r5_import_jobs j ON j.id=c.job_id
                WHERE c.shop_id=%s AND j.state='COMMITTED'
                ORDER BY c.cost_key, c.version DESC""",
                (shop_id,),
            ).fetchall()
        return tuple(_cost_record(row) for row in rows)

    def shipments(self, shop_id: UUID) -> tuple[dto.ShipmentRecord, ...]:
        """Latest committed version per freight line, grouped into shipments."""
        with connect(self.settings) as db:
            rows = db.execute(
                """SELECT DISTINCT ON (f.freight_key) f.* FROM business.r5_freight_lines f
                JOIN business.r5_import_jobs j ON j.id=f.job_id
                WHERE f.shop_id=%s AND j.state='COMMITTED'
                ORDER BY f.freight_key, f.version DESC""",
                (shop_id,),
            ).fetchall()
        return ledger.group_shipments(tuple(_freight_line(row) for row in rows))


def _source_ref(line: dto.SettlementLine, job_id: UUID) -> Jsonb:
    ref = dto.CostSourceRef(
        kind="imported_synthetic",
        job_id=job_id,
        file_digest=line.source_ref.file_digest,
        row=line.row,
    )
    return Jsonb(ref.model_dump(mode="json"))


def _import_source_ref(
    line: dto.SkuCostLine | dto.FreightBatchLine, job_id: UUID, file_digest: str
) -> Jsonb:
    ref = line.source_ref.model_copy(update={"job_id": job_id, "file_digest": file_digest})
    return Jsonb(ref.model_dump(mode="json"))


def _preview(row: dict[str, Any]) -> dto.ImportPreview:
    kind = row["kind"]
    try:
        if kind == "settlement_transactions":
            preview: dto.ImportPreview = dto.SettlementPreview.model_validate_json(
                row["canonical_preview"]
            )
        elif kind == "sku_cost":
            preview = dto.SkuCostPreview.model_validate_json(row["canonical_preview"])
        elif kind == "freight_batch":
            preview = dto.FreightBatchPreview.model_validate_json(row["canonical_preview"])
        else:
            raise dto.LedgerRejected("KIND_MISMATCH")
    except ValidationError:
        raise dto.LedgerRejected("PREVIEW_TAMPERED") from None
    if preview.kind != kind:
        raise dto.LedgerRejected("KIND_MISMATCH")
    # P2-03：确认时重算摘要，不信任库内可能被篡改的 canonical_preview。
    if (
        preview.file_digest != row["file_digest"]
        or ledger.preview_digest(preview) != row["job_digest"]
    ):
        raise dto.LedgerRejected("PREVIEW_TAMPERED")
    return preview


def _confirm_settlement(
    db: Any,
    row: dict[str, Any],
    preview: dto.SettlementPreview,
    command: dto.ConfirmLedgerImport,
    now: Any,
    committed_file: bool,
) -> None:
    keys = sorted({line.transaction_id for line in preview.lines})
    existing_keys: frozenset[tuple[str, str]] = frozenset()
    if keys:
        ledger_rows = db.execute(
            """SELECT r.transaction_id, r.fee_code FROM business.r5_settlement_rows r
            JOIN business.r5_import_jobs j ON j.id=r.job_id
            WHERE r.shop_id=%s AND r.transaction_id = ANY(%s) AND j.state='COMMITTED'""",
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
        committed_file=committed_file,
        ledger_keys=existing_keys,
    )


def _confirm_cost(
    db: Any,
    row: dict[str, Any],
    preview: dto.SkuCostPreview,
    command: dto.ConfirmLedgerImport,
    now: Any,
    committed_file: bool,
) -> dict[str, tuple[int, UUID | None]]:
    keys = sorted({line.cost_key for line in preview.lines})
    versions: dict[str, tuple[int, UUID | None]] = {}
    if keys:
        ledger_rows = db.execute(
            """SELECT DISTINCT ON (c.cost_key) c.cost_key, c.version, c.job_id
            FROM business.r5_sku_costs c
            JOIN business.r5_import_jobs j ON j.id=c.job_id
            WHERE c.shop_id=%s AND c.cost_key = ANY(%s) AND j.state='COMMITTED'
            ORDER BY c.cost_key, c.version DESC""",
            (command.shop_id, keys),
        ).fetchall()
        versions = {item["cost_key"]: (item["version"], item["job_id"]) for item in ledger_rows}
    job = ledger.CostJobRecord(
        job_id=row["id"],
        shop_id=row["shop_id"],
        state=row["state"],
        file_digest=row["file_digest"],
        job_digest=row["job_digest"],
        row_count=row["row_count"],
        expires_at=row["expires_at"],
        lines=preview.lines,
    )
    ledger.confirm_cost_policy(
        job,
        command,
        now=now,
        committed_file=committed_file,
        cost_keys=frozenset(versions),
        allow_existing=command.supersede,
    )
    return versions


def _confirm_freight(
    db: Any,
    row: dict[str, Any],
    preview: dto.FreightBatchPreview,
    command: dto.ConfirmLedgerImport,
    now: Any,
    committed_file: bool,
) -> dict[str, tuple[int, UUID | None]]:
    keys = sorted({line.freight_key for line in preview.lines})
    versions: dict[str, tuple[int, UUID | None]] = {}
    if keys:
        ledger_rows = db.execute(
            """SELECT DISTINCT ON (f.freight_key) f.freight_key, f.version, f.job_id
            FROM business.r5_freight_lines f
            JOIN business.r5_import_jobs j ON j.id=f.job_id
            WHERE f.shop_id=%s AND f.freight_key = ANY(%s) AND j.state='COMMITTED'
            ORDER BY f.freight_key, f.version DESC""",
            (command.shop_id, keys),
        ).fetchall()
        versions = {item["freight_key"]: (item["version"], item["job_id"]) for item in ledger_rows}
    existing = frozenset(versions)
    shipment_ids = sorted({line.shipment_id for line in preview.lines})
    if shipment_ids:
        # 同一批次的并发确认必须串行，否则两个不同 SKU 的追加导入可能各自通过一致性预检。
        for shipment_id in shipment_ids:
            db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                (f"r5-freight:{command.shop_id}:{shipment_id}",),
            )
        # 有效不同 SKU 数（每个 freight_key 取最新版本）与合同 100 行上限对齐；
        # 仅统计新增 key，supersede 的既有 key 不增加有效行数。
        count_rows = db.execute(
            """SELECT f.shipment_id, count(DISTINCT f.freight_key) AS total
            FROM business.r5_freight_lines f
            JOIN business.r5_import_jobs j ON j.id=f.job_id
            WHERE f.shop_id=%s AND f.shipment_id = ANY(%s) AND j.state='COMMITTED'
            GROUP BY f.shipment_id""",
            (command.shop_id, shipment_ids),
        ).fetchall()
        stored_counts = {item["shipment_id"]: item["total"] for item in count_rows}
        new_counts: dict[str, int] = {}
        for freight_line in preview.lines:
            if freight_line.freight_key not in existing:
                new_counts[freight_line.shipment_id] = (
                    new_counts.get(freight_line.shipment_id, 0) + 1
                )
        for shipment_id in shipment_ids:
            if (
                stored_counts.get(shipment_id, 0) + new_counts.get(shipment_id, 0)
                > ledger.MAX_SHIPMENT_SKUS
            ):
                raise dto.LedgerRejected("SHIPMENT_TOO_LARGE")
        stored_rows = db.execute(
            """SELECT f.shipment_id, f.currency, f.freight_total, f.allocation_basis,
            f.occurred_at
            FROM business.r5_freight_lines f
            JOIN business.r5_import_jobs j ON j.id=f.job_id
            WHERE f.shop_id=%s AND f.shipment_id = ANY(%s) AND j.state='COMMITTED'""",
            (command.shop_id, shipment_ids),
        ).fetchall()
        signatures: dict[str, set[tuple[object, ...]]] = {}
        for item in stored_rows:
            signatures.setdefault(item["shipment_id"], set()).add(
                (
                    item["currency"],
                    item["freight_total"],
                    item["allocation_basis"],
                    item["occurred_at"],
                )
            )
        for line in preview.lines:
            known = signatures.get(line.shipment_id)
            signature = (
                line.currency,
                dto.parse_amount(line.freight_total),
                line.allocation_basis,
                line.occurred_at,
            )
            if known and signature not in known:
                raise dto.LedgerRejected("LEDGER_CONFLICT")
    job = ledger.FreightJobRecord(
        job_id=row["id"],
        shop_id=row["shop_id"],
        state=row["state"],
        file_digest=row["file_digest"],
        job_digest=row["job_digest"],
        row_count=row["row_count"],
        expires_at=row["expires_at"],
        lines=preview.lines,
    )
    ledger.confirm_freight_policy(
        job,
        command,
        now=now,
        committed_file=committed_file,
        freight_keys=existing,
        allow_existing=command.supersede,
    )
    return versions


def _insert_lines(
    db: Any,
    row: dict[str, Any],
    command: dto.ConfirmLedgerImport,
    preview: dto.ImportPreview,
    versions: dict[str, tuple[int, UUID | None]],
) -> None:
    if isinstance(preview, dto.SettlementPreview):
        for settlement_line in preview.lines:
            db.execute(
                """INSERT INTO business.r5_settlement_rows
                (job_id, row_number, organization_id, shop_id, transaction_id, sku,
                 sku_key, fee_code, quantity, amount, currency, occurred_at, source_ref)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    command.job_id,
                    settlement_line.row,
                    row["organization_id"],
                    command.shop_id,
                    settlement_line.transaction_id,
                    settlement_line.sku,
                    settlement_line.sku_key,
                    settlement_line.fee_code,
                    settlement_line.quantity,
                    dto.parse_amount(settlement_line.amount),
                    settlement_line.currency,
                    settlement_line.occurred_at,
                    _source_ref(settlement_line, command.job_id),
                ),
            )
    elif isinstance(preview, dto.SkuCostPreview):
        for cost_line in preview.lines:
            version, supersedes_job_id = versions.get(cost_line.cost_key, (0, None))
            db.execute(
                """INSERT INTO business.r5_sku_costs
                (job_id, row_number, organization_id, shop_id, sku, sku_key, unit_cost,
                 currency, provenance, basis, cost_key, effective_from, effective_to,
                 version, supersedes_job_id, source_ref)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    command.job_id,
                    cost_line.row,
                    row["organization_id"],
                    command.shop_id,
                    cost_line.sku,
                    cost_line.sku_key,
                    dto.parse_amount(cost_line.unit_cost),
                    cost_line.currency,
                    cost_line.provenance,
                    cost_line.basis,
                    cost_line.cost_key,
                    cost_line.effective_from,
                    cost_line.effective_to,
                    version + 1,
                    supersedes_job_id,
                    _import_source_ref(cost_line, command.job_id, row["file_digest"]),
                ),
            )
    else:
        for freight_line in preview.lines:
            version, supersedes_job_id = versions.get(freight_line.freight_key, (0, None))
            db.execute(
                """INSERT INTO business.r5_freight_lines
                (job_id, row_number, organization_id, shop_id, shipment_id, sku, sku_key,
                 quantity, weight_kg, volume_m3, goods_value, freight_total, currency,
                 allocation_basis, provenance, occurred_at, freight_key, version,
                 supersedes_job_id, source_ref)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    command.job_id,
                    freight_line.row,
                    row["organization_id"],
                    command.shop_id,
                    freight_line.shipment_id,
                    freight_line.sku,
                    freight_line.sku_key,
                    freight_line.quantity,
                    dto.parse_amount(freight_line.weight_kg),
                    dto.parse_amount(freight_line.volume_m3),
                    dto.parse_amount(freight_line.goods_value),
                    dto.parse_amount(freight_line.freight_total),
                    freight_line.currency,
                    freight_line.allocation_basis,
                    freight_line.provenance,
                    freight_line.occurred_at,
                    freight_line.freight_key,
                    version + 1,
                    supersedes_job_id,
                    _import_source_ref(freight_line, command.job_id, row["file_digest"]),
                ),
            )


def _source_ref_json(value: dict[str, Any]) -> dto.CostSourceRef:
    # Contract 为 strict 模型；JSONB 回读必须走 JSON 校验才能还原 UUID/日期。
    return dto.CostSourceRef.model_validate_json(json.dumps(value))


def _settlement_line(row: dict[str, Any]) -> dto.SettlementLine:
    sku_key = row["sku_key"]
    return dto.SettlementLine(
        row=row["row_number"],
        transaction_id=row["transaction_id"],
        shop_key=sku_key.split("/", 1)[0],
        sku=row["sku"],
        sku_key=sku_key,
        fee_code=cast(dto.FeeCode, row["fee_code"]),
        quantity=row["quantity"],
        amount=dto.render_amount(row["amount"]),
        currency=cast(Currency, row["currency"]),
        occurred_at=row["occurred_at"],
        source_ref=_source_ref_json(row["source_ref"]),
    )


def _cost_record(row: dict[str, Any]) -> dto.CostRecord:
    return dto.CostRecord(
        sku_key=row["sku_key"],
        unit_cost=dto.render_amount(row["unit_cost"]),
        currency=cast(Currency, row["currency"]),
        basis=cast(dto.CostRecordBasis, row["basis"]),
        source_ref=_source_ref_json(row["source_ref"]),
        effective_from=row["effective_from"],
        effective_to=row["effective_to"],
    )


def _freight_line(row: dict[str, Any]) -> dto.FreightBatchLine:
    sku_key = row["sku_key"]
    return dto.FreightBatchLine(
        row=row["row_number"],
        shop_key=sku_key.split("/", 1)[0],
        sku=row["sku"],
        sku_key=sku_key,
        shipment_id=row["shipment_id"],
        quantity=row["quantity"],
        weight_kg=dto.render_amount(row["weight_kg"]),
        volume_m3=dto.render_amount(row["volume_m3"]),
        goods_value=dto.render_amount(row["goods_value"]),
        freight_total=dto.render_amount(row["freight_total"]),
        currency=cast(Currency, row["currency"]),
        allocation_basis=cast(dto.FreightMode, row["allocation_basis"]),
        provenance=cast(dto.FreightProvenance, row["provenance"]),
        occurred_at=row["occurred_at"],
        freight_key=row["freight_key"],
        source_ref=_source_ref_json(row["source_ref"]),
    )
