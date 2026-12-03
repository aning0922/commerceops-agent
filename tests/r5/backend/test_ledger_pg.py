"""G-A2-1 真实 PG：预览→确认→回执；原子回滚、重复阻断、幂等重放。

只使用全新自有数据库（每次 fixture 新建并删除）；连接由 COMMERCEOPS_DB_* 显式提供。
"""

from collections.abc import Iterator
from decimal import Decimal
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


@pytest.fixture
def database() -> Iterator[tuple[DatabaseSettings, UUID, UUID, UUID]]:
    base = DatabaseSettings()
    name = "r5_ledger_" + uuid4().hex
    owner = base.model_copy(update={"name": name})
    with psycopg.connect(**base.kwargs(), autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            migrate(owner)
            organization, shop_a, shop_b = uuid4(), uuid4(), uuid4()
            with connect(owner) as db:
                db.execute(
                    """INSERT INTO business.organizations
                    (id,name,feishu_app_id,feishu_tenant_key) VALUES (%s,%s,%s,%s)""",
                    (organization, "R5 owned fixture", str(uuid4()), str(uuid4())),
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


def _preview(shop_key: str, name: str) -> dto.SettlementPreview:
    return preview_settlement(
        support.settlement(name),
        shop_key=shop_key,
        file_format="csv",
        mapping=support.MAPPING,
        index=support.index(),
    )


def _count_rows(owner: DatabaseSettings, shop: UUID) -> int:
    with connect(owner) as db:
        row = db.execute(
            "SELECT count(*) AS n FROM business.r5_settlement_rows WHERE shop_id=%s", (shop,)
        ).fetchone()
    assert row is not None
    return int(row["n"])


def _count_receipts(owner: DatabaseSettings) -> int:
    with connect(owner) as db:
        row = db.execute("SELECT count(*) AS n FROM business.r5_import_receipts").fetchone()
    assert row is not None
    return int(row["n"])


def test_unmapped_preview_is_not_storable(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = preview_settlement(
        support.settlement("shop-a-2026-10.csv"),
        shop_key="shop-a",
        file_format="csv",
        mapping=None,
        index=support.index(),
    )
    assert preview.state == "DISCOVERED"
    with pytest.raises(dto.LedgerRejected) as caught:
        store.save_preview(shop_a, preview, request_key=uuid4())
    assert caught.value.code == "NOT_CONFIRMABLE"
    assert _count_receipts(owner) == 0


def test_preview_confirm_receipt_and_replay(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _preview("shop-a", "shop-a-2026-10.csv")
    assert preview.state == "READY"
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    assert job.state == "READY" and job.row_count == 6
    request_key = uuid4()
    assert store.lookup(shop_a, request_key).status == "UNKNOWN"
    command = dto.ConfirmLedgerImport(
        shop_id=shop_a,
        request_key=request_key,
        job_id=job.job_id,
        expected_job_digest=preview.job_digest,
    )
    receipt = store.confirm(command)
    assert receipt.row_count == 6
    assert receipt.job_id == job.job_id and receipt.request_key == request_key
    lookup = store.lookup(shop_a, request_key)
    assert lookup.status == "COMMITTED"
    assert lookup.receipt is not None and lookup.receipt.receipt_id == receipt.receipt_id
    replay = store.confirm(command)
    assert replay.receipt_id == receipt.receipt_id
    assert store.job(job.job_id) is not None
    assert store.job(job.job_id).state == "COMMITTED"  # type: ignore[union-attr]
    with connect(owner) as db:
        refund = db.execute(
            """SELECT amount, quantity, source_ref FROM business.r5_settlement_rows
            WHERE shop_id=%s AND transaction_id='TXN-A-004' AND fee_code='refund'""",
            (shop_a,),
        ).fetchone()
        receipts = db.execute("SELECT count(*) AS n FROM business.r5_import_receipts").fetchone()
    assert refund is not None
    assert refund["amount"] == Decimal("-150")
    assert refund["quantity"] == -1
    assert refund["source_ref"]["kind"] == "imported_synthetic"
    assert refund["source_ref"]["job_id"] == str(job.job_id)
    assert receipts == {"n": 1}


def test_same_file_second_import_is_blocked(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _preview("shop-a", "shop-a-2026-10.csv")
    first = store.save_preview(shop_a, preview, request_key=uuid4())
    store.confirm(
        dto.ConfirmLedgerImport(
            shop_id=shop_a,
            request_key=uuid4(),
            job_id=first.job_id,
            expected_job_digest=preview.job_digest,
        )
    )
    second = store.save_preview(shop_a, preview, request_key=uuid4())
    with pytest.raises(dto.LedgerRejected) as caught:
        store.confirm(
            dto.ConfirmLedgerImport(
                shop_id=shop_a,
                request_key=uuid4(),
                job_id=second.job_id,
                expected_job_digest=preview.job_digest,
            )
        )
    assert caught.value.code == "DUPLICATE_IMPORT"
    assert _count_rows(owner, shop_a) == 6
    assert _count_receipts(owner) == 1
    second_state = store.job(second.job_id)
    assert second_state is not None and second_state.state == "READY"


def test_overlapping_file_is_rolled_back_atomically(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _preview("shop-a", "shop-a-2026-10.csv")
    first = store.save_preview(shop_a, preview, request_key=uuid4())
    store.confirm(
        dto.ConfirmLedgerImport(
            shop_id=shop_a,
            request_key=uuid4(),
            job_id=first.job_id,
            expected_job_digest=preview.job_digest,
        )
    )
    variant_data = (
        support.settlement("shop-a-2026-10.csv")
        + b"TXN-A-999,SKU-A1,sale,1,100,TWD,2026-10-18T02:00:00Z\n"
    )
    variant = preview_settlement(
        variant_data,
        shop_key="shop-a",
        file_format="csv",
        mapping=support.MAPPING,
        index=support.index(),
    )
    assert variant.state == "READY" and variant.row_count == 7
    second = store.save_preview(shop_a, variant, request_key=uuid4())
    with pytest.raises(dto.LedgerRejected) as caught:
        store.confirm(
            dto.ConfirmLedgerImport(
                shop_id=shop_a,
                request_key=uuid4(),
                job_id=second.job_id,
                expected_job_digest=variant.job_digest,
            )
        )
    assert caught.value.code == "LEDGER_CONFLICT"
    assert _count_rows(owner, shop_a) == 6
    assert _count_receipts(owner) == 1
    second_state = store.job(second.job_id)
    assert second_state is not None and second_state.state == "READY"


def test_invalid_preview_is_not_confirmable(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _preview("shop-a", "shop-a-cross-shop.csv")
    assert preview.state == "INVALID"
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    assert job.state == "INVALID"
    with pytest.raises(dto.LedgerRejected) as caught:
        store.confirm(
            dto.ConfirmLedgerImport(
                shop_id=shop_a,
                request_key=uuid4(),
                job_id=job.job_id,
                expected_job_digest=preview.job_digest,
            )
        )
    assert caught.value.code == "NOT_CONFIRMABLE"
    assert _count_receipts(owner) == 0
    assert _count_rows(owner, shop_a) == 0


def test_expired_job_is_rejected_without_effects(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _preview("shop-a", "shop-a-2026-10.csv")
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    with connect(owner) as db:
        # 0027 守卫禁止运行角色改写期限；owner 夹具显式绕过以模拟过期任务。
        db.execute("ALTER TABLE business.r5_import_jobs DISABLE TRIGGER r5_job_write")
        try:
            db.execute(
                """UPDATE business.r5_import_jobs
            SET created_at = clock_timestamp() - interval '20 minutes',
                expires_at = clock_timestamp() - interval '10 minutes'
            WHERE id=%s""",
                (job.job_id,),
            )
        finally:
            db.execute("ALTER TABLE business.r5_import_jobs ENABLE TRIGGER r5_job_write")
    with pytest.raises(dto.LedgerRejected) as caught:
        store.confirm(
            dto.ConfirmLedgerImport(
                shop_id=shop_a,
                request_key=uuid4(),
                job_id=job.job_id,
                expected_job_digest=preview.job_digest,
            )
        )
    assert caught.value.code == "IMPORT_EXPIRED"
    assert _count_receipts(owner) == 0
    assert _count_rows(owner, shop_a) == 0


def test_request_key_reuse_across_jobs_conflicts(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, shop_b = database
    store = R5LedgerStore(owner)
    preview_a = _preview("shop-a", "shop-a-2026-10.csv")
    job_a = store.save_preview(shop_a, preview_a, request_key=uuid4())
    key = uuid4()
    store.confirm(
        dto.ConfirmLedgerImport(
            shop_id=shop_a,
            request_key=key,
            job_id=job_a.job_id,
            expected_job_digest=preview_a.job_digest,
        )
    )
    preview_b = _preview("shop-b", "shop-b-2026-10.csv")
    job_b = store.save_preview(shop_b, preview_b, request_key=uuid4())
    with pytest.raises(dto.LedgerRejected) as caught:
        store.confirm(
            dto.ConfirmLedgerImport(
                shop_id=shop_a,
                request_key=key,
                job_id=job_b.job_id,
                expected_job_digest=preview_b.job_digest,
            )
        )
    assert caught.value.code == "IDEMPOTENCY_CONFLICT"


def test_second_shop_books_independently(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, shop_b = database
    store = R5LedgerStore(owner)
    preview_b = _preview("shop-b", "shop-b-2026-10.csv")
    job = store.save_preview(shop_b, preview_b, request_key=uuid4())
    receipt = store.confirm(
        dto.ConfirmLedgerImport(
            shop_id=shop_b,
            request_key=uuid4(),
            job_id=job.job_id,
            expected_job_digest=preview_b.job_digest,
        )
    )
    assert receipt.row_count == 3
    assert _count_rows(owner, shop_b) == 3
    with connect(owner) as db:
        sample = db.execute(
            """SELECT amount, currency FROM business.r5_settlement_rows
            WHERE shop_id=%s AND transaction_id='TXN-B-001' AND fee_code='commission'""",
            (shop_b,),
        ).fetchone()
    assert sample is not None
    assert sample["amount"] == Decimal("-30")
    assert sample["currency"] == "CNY"
