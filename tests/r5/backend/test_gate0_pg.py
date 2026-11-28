"""A4-Gate0 real PG: 20-digit amount, preview digest recompute, r5 triggers/grants (0027).

Only fresh owned databases; no shared state outside the explicit fixture role.
"""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.ledger import preview_settlement
from commerceops.application.r5.store import R5LedgerStore
from commerceops.entrypoints.database import migrate
from commerceops.infrastructure.database import DatabaseSettings, connect
from psycopg import sql

from tests.r5.backend import support

pytestmark = pytest.mark.integration

APP = "commerceops_app"


@pytest.fixture
def database() -> Iterator[tuple[DatabaseSettings, UUID, UUID, UUID]]:
    base = DatabaseSettings()
    name = "r5_a4_" + uuid4().hex
    owner = base.model_copy(update={"name": name})
    with psycopg.connect(**base.kwargs(), autocommit=True) as admin:
        admin.execute(
            f"DO $$ BEGIN IF to_regrole('{APP}') IS NULL "
            f"THEN CREATE ROLE {APP} NOLOGIN; END IF; END $$"
        )
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            migrate(owner)
            organization, shop_a, shop_b = uuid4(), uuid4(), uuid4()
            with connect(owner) as db:
                db.execute("GRANT USAGE ON SCHEMA business TO commerceops_app")
                db.execute(
                    """INSERT INTO business.organizations
                    (id,name,feishu_app_id,feishu_tenant_key) VALUES (%s,%s,%s,%s)""",
                    (organization, "R5 A4 fixture", str(uuid4()), str(uuid4())),
                )
                for shop, currency in ((shop_a, "TWD"), (shop_b, "CNY")):
                    db.execute(
                        """INSERT INTO business.shops
                        (id,organization_id,adapter_kind,external_shop_key,timezone,
                         currency,config_ref,environment)
                        VALUES (%s,%s,'mock',%s,'Asia/Taipei',%s,'r5_fixture','test')""",
                        (shop, organization, str(uuid4()), currency),
                    )
            yield owner, organization, shop_a, shop_b
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def _preview(name: str = "shop-a-2026-10.csv") -> dto.SettlementPreview:
    return preview_settlement(
        support.settlement(name),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.MAPPING,
        index=support.index(),
    )


def _big_preview() -> dto.SettlementPreview:
    content = (
        b"transaction_id,sku,fee_code,quantity,amount,currency,occurred_at\n"
        b"TXN-BIG-1,SKU-A1,sale,1,99999999999999999999,TWD,2026-10-05T02:00:00Z\n"
    )
    return preview_settlement(
        content,
        shop_key="shop-a",
        file_format="csv",
        mapping=support.MAPPING,
        index=support.index(),
    )


def _confirm(
    shop: UUID, job: dto.StoredJobRef, preview: dto.SettlementPreview
) -> dto.ConfirmLedgerImport:
    return dto.ConfirmLedgerImport(
        shop_id=shop,
        request_key=uuid4(),
        job_id=job.job_id,
        expected_job_digest=preview.job_digest,
    )


def _count(owner: DatabaseSettings, table: str, shop: UUID) -> int:
    with connect(owner) as db:
        row = db.execute(
            sql.SQL("SELECT count(*) AS n FROM business.{} WHERE shop_id=%s").format(
                sql.Identifier(table)
            ),
            (shop,),
        ).fetchone()
    assert row is not None
    return int(row["n"])


@pytest.mark.parametrize("amount", ["99999999999999999999"])
def test_twenty_digit_amount_round_trips(
    database: tuple[DatabaseSettings, UUID, UUID, UUID], amount: str
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _big_preview()
    assert preview.state == "READY"
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    receipt = store.confirm(_confirm(shop_a, job, preview))

    assert receipt.row_count == 1
    with connect(owner) as db:
        row = db.execute(
            "SELECT amount FROM business.r5_settlement_rows WHERE job_id=%s", (job.job_id,)
        ).fetchone()
    assert row is not None and row["amount"] == Decimal(amount)


def test_tampered_canonical_preview_is_rejected(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _preview()
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    with connect(owner) as db:
        stored = db.execute(
            "SELECT canonical_preview FROM business.r5_import_jobs WHERE id=%s", (job.job_id,)
        ).fetchone()
        assert stored is not None
        content = json.loads(stored["canonical_preview"])
        content["lines"][0]["amount"] = "999999"
        db.execute("ALTER TABLE business.r5_import_jobs DISABLE TRIGGER r5_job_write")
        try:
            db.execute(
                "UPDATE business.r5_import_jobs SET canonical_preview=%s WHERE id=%s",
                (json.dumps(content, sort_keys=True, separators=(",", ":")), job.job_id),
            )
        finally:
            db.execute("ALTER TABLE business.r5_import_jobs ENABLE TRIGGER r5_job_write")

    with pytest.raises(dto.LedgerRejected) as caught:
        store.confirm(_confirm(shop_a, job, preview))
    assert caught.value.code == "PREVIEW_TAMPERED"
    assert _count(owner, "r5_import_receipts", shop_a) == 0
    assert _count(owner, "r5_settlement_rows", shop_a) == 0


@dataclass(frozen=True)
class Job:
    job_id: UUID
    file_digest: str
    job_digest: str


def _job_row(
    db: psycopg.Connection[dict[str, Any]], organization: UUID, shop: UUID, *, row_count: int = 1
) -> Job:
    job = Job(uuid4(), uuid4().hex + uuid4().hex, uuid4().hex + uuid4().hex)
    db.execute(
        """INSERT INTO business.r5_import_jobs
        (id,organization_id,shop_id,preview_key,file_digest,job_digest,state,
         row_count,issue_count,canonical_preview,expires_at)
        VALUES (%s,%s,%s,%s,%s,%s,'READY',%s,0,'{}',
         clock_timestamp() + interval '10 minutes')""",
        (job.job_id, organization, shop, uuid4(), job.file_digest, job.job_digest, row_count),
    )
    return job


def _receipt(
    db: psycopg.Connection[dict[str, Any]],
    job: Job,
    organization: UUID,
    shop: UUID,
    *,
    payload_digest: str | None = None,
    row_count: int = 1,
) -> None:
    db.execute(
        """INSERT INTO business.r5_import_receipts
        (id,job_id,organization_id,shop_id,request_key,file_digest,payload_digest,row_count)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            uuid4(),
            job.job_id,
            organization,
            shop,
            uuid4(),
            job.file_digest,
            payload_digest or job.job_digest,
            row_count,
        ),
    )


def _row(
    db: psycopg.Connection[dict[str, Any]],
    job: Job,
    organization: UUID,
    shop: UUID,
    *,
    fee_code: str = "sale",
    quantity: int = 1,
    amount: str = "100",
    source_job: UUID | None = None,
    row_number: int = 2,
) -> None:
    source = {
        "kind": "imported_synthetic",
        "job_id": str(source_job or job.job_id),
        "file_digest": job.file_digest,
        "row": row_number,
    }
    db.execute(
        """INSERT INTO business.r5_settlement_rows
        (job_id,row_number,organization_id,shop_id,transaction_id,sku,sku_key,fee_code,
         quantity,amount,currency,occurred_at,source_ref)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'TWD',clock_timestamp(),%s)""",
        (
            job.job_id,
            row_number,
            organization,
            shop,
            "TXN-" + uuid4().hex[:16],
            "SKU-A1",
            "shop-a/sku-a1",
            fee_code,
            quantity,
            Decimal(amount),
            json.dumps(source),
        ),
    )


def _app(
    owner: DatabaseSettings, action: Callable[[psycopg.Connection[dict[str, Any]]], None]
) -> None:
    with connect(owner) as db:
        db.execute("SET ROLE commerceops_app")
        action(db)


def test_app_role_direct_insert_keeps_invariants(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, organization, shop_a, _ = database
    with connect(owner) as db:
        job = _job_row(db, organization, shop_a)

    def valid(db: psycopg.Connection[dict[str, Any]]) -> None:
        _receipt(db, job, organization, shop_a)
        _row(db, job, organization, shop_a)
        db.execute(
            "UPDATE business.r5_import_jobs SET state='COMMITTED',committed_at=clock_timestamp()"
            " WHERE id=%s",
            (job.job_id,),
        )

    _app(owner, valid)

    with connect(owner) as db:
        job_bad = _job_row(db, organization, shop_a)
        missing = _job_row(db, organization, shop_a, row_count=2)
    for bad in (
        lambda db: _row(db, job_bad, organization, shop_a, fee_code="sale", amount="-5"),
        lambda db: _row(db, job_bad, organization, shop_a, source_job=uuid4(), row_number=3),
        lambda db: _receipt(db, job_bad, organization, shop_a, payload_digest="c" * 64),
        lambda db: _receipt(db, job_bad, organization, shop_a, row_count=2),
        lambda db: _row(db, job_bad, organization, shop_a, fee_code="commission", quantity=1),
    ):
        with pytest.raises(psycopg.errors.CheckViolation):
            _app(owner, bad)

    def missing_rows(db: psycopg.Connection[dict[str, Any]]) -> None:
        # Receipt and job agree on two rows; only one exists, so the deferred guard fires.
        _receipt(db, missing, organization, shop_a, row_count=2)
        _row(db, missing, organization, shop_a)
        db.execute(
            "UPDATE business.r5_import_jobs SET state='COMMITTED',committed_at=clock_timestamp()"
            " WHERE id=%s",
            (missing.job_id,),
        )

    with pytest.raises(psycopg.errors.CheckViolation):
        _app(owner, missing_rows)
    assert _count(owner, "r5_import_receipts", shop_a) == 1
    assert _count(owner, "r5_settlement_rows", shop_a) == 1


def test_job_identity_is_immutable(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, organization, shop_a, _ = database
    with connect(owner) as db:
        job = _job_row(db, organization, shop_a)

    def tamper(db: psycopg.Connection[dict[str, Any]]) -> None:
        db.execute(
            "UPDATE business.r5_import_jobs SET job_digest=%s WHERE id=%s",
            ("c" * 64, job.job_id),
        )

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _app(owner, tamper)
    with connect(owner) as db, pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "UPDATE business.r5_import_jobs SET canonical_preview=%s WHERE id=%s",
            ('{"tampered":true}', job.job_id),
        )
