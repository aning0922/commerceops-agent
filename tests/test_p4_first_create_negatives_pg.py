"""下一次 Root 自有 PG 窗口候选：真实 SQL/锁，transport Fake；本源码批未执行。"""

import asyncio
import hashlib
import json
import re
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal
from uuid import uuid4

import psycopg
import pytest
from commerceops.application.feishu_business.sdk_window import SDKScope
from commerceops.application.feishu_business.worker_window import ControlledWorkerWindow
from commerceops.entrypoints.database import grant_runtime, migrate, setup_checkpointer
from commerceops.entrypoints.feishu_worker_child import trusted_scope
from commerceops.infrastructure.database import connect
from commerceops.infrastructure.feishu_sdk_ledger import PersistentSDKLedger
from commerceops.infrastructure.worker_lock import WorkerSession
from psycopg import sql
from psycopg.errors import CheckViolation
from psycopg.types.json import Jsonb

from tests.diagnostic_plugin import emit
from tests.p3_support import P3Fixture
from tests.p4_legacy_c0_d97 import LegacyC0Failure, extract_legacy, run_legacy_c0
from tests.p4_recovery_support import settings
from tests.test_p3_pg import fixture as fixture
from tests.test_p4_first_create_pg import original_c0

pytestmark = pytest.mark.integration
SEND = """UPDATE business.p4_base_deliveries SET status='sending',last_operation='create',
attempts=2,claimed_by=%s WHERE outbox_id=%s"""

MigrationStage = Literal[
    "prepare-migrations",
    "create-db",
    "migrate0012",
    "checkpointer",
    "grant-runtime",
    "initialize_p3",
    "original_c0",
    "snapshot-before",
    "migrate0013",
    "snapshot-after",
    "compare",
    "revision-check",
    "migrate-current",
    "snapshot-current",
    "compare-current",
    "grant-current",
    "current-grant-check",
    "current-revision-check",
    "cleanup-client",
    "cleanup-db",
    "cleanup-admin",
]
MIGRATION_STAGES: tuple[MigrationStage, ...] = (
    "prepare-migrations",
    "create-db",
    "migrate0012",
    "checkpointer",
    "grant-runtime",
    "initialize_p3",
    "original_c0",
    "snapshot-before",
    "migrate0013",
    "snapshot-after",
    "compare",
    "revision-check",
    "migrate-current",
    "snapshot-current",
    "compare-current",
    "grant-current",
    "current-grant-check",
    "current-revision-check",
    "cleanup-client",
    "cleanup-db",
    "cleanup-admin",
)


def migration_sqlstate(error: BaseException) -> str | None:
    """仅受限真实异常链与 psycopg 属性；不用 message/orig/SQL/fixture 标识。"""
    pending = [error]
    seen: set[int] = set()
    while pending and len(seen) < 8:
        current = pending.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, psycopg.Error):
            try:
                value = current.sqlstate
            except BaseException:
                value = None  # 分类读取失败不能替换/吞掉原测试异常。
            if type(value) is str and re.fullmatch(r"[0-9A-Z]{5}", value):
                return value
        links: tuple[BaseException | None, ...]
        try:
            links = (current.__cause__, current.__context__)
        except BaseException:
            links = ()
        for linked in links:
            if isinstance(linked, BaseException) and id(linked) not in seen:
                pending.append(linked)
    return None


def migration_diag(stage: MigrationStage, error: BaseException | None = None) -> None:
    if stage not in MIGRATION_STAGES:
        raise ValueError("INVALID_MIGRATION_DIAGNOSTIC_STAGE")
    name = type(error).__name__ if error is not None else None
    if name is not None and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", name) is None:
        name = "BaseException"
    emit(
        "c0_migration_stage",
        stage=stage,
        exception_class=name,
        sqlstate=migration_sqlstate(error) if error is not None else None,
    )


async def current_sender(f: P3Fixture, window: ControlledWorkerWindow) -> WorkerSession:
    await trusted_scope(f.config, settings(f), window)
    session = WorkerSession(f.config.database, window.organization_id)
    await session.start()
    try:
        ledger = PersistentSDKLedger(session, window.window(settings(f)))

        async def fake_auth() -> Any:
            return SimpleNamespace(raw=SimpleNamespace(status_code=200), code=0)

        with ledger.scope(SDKScope(window.window_id, None, "preflight")):
            await ledger.invoke("auth.v3.tenant_access_token.internal", fake_auth)
        assert session.connection
        with connect(f.config.database) as db:
            # 原 BaseDeliveryStore 同形 observer，绑定实际专用锁连接；不作 SDK 发送。
            db.execute(
                """INSERT INTO business.p4_sender_state
            (organization_id,shop_id,destination_alias,configured_enabled,expires_at,
            worker_owner,worker_backend_pid,verification_mode)
            VALUES(%s,%s,'Base',true,%s,%s,%s,'controlled_sdk')
            ON CONFLICT(organization_id,shop_id,destination_alias) DO UPDATE SET
            configured_enabled=EXCLUDED.configured_enabled,expires_at=EXCLUDED.expires_at,
            worker_owner=EXCLUDED.worker_owner,worker_backend_pid=EXCLUDED.worker_backend_pid,
            verification_mode=EXCLUDED.verification_mode,checked_at=clock_timestamp()""",
                (
                    window.organization_id,
                    window.shop_id,
                    window.expires_at,
                    session.owner,
                    session.connection.info.backend_pid,
                ),
            )
        return session
    except BaseException:
        await session.close(clean=True)
        raise


def assert_rollback_control(
    f: P3Fixture, window: ControlledWorkerWindow, session: WorkerSession
) -> None:
    assert window.first_create
    with connect(f.config.database) as db, db.transaction(force_rollback=True):
        assert db.execute(SEND, (session.owner, window.first_create.outbox_id)).rowcount == 1
    # SQL control已回滚；原 unknown/attempts1/history/SDK create0保持，非实际SDK create。
    with connect(f.config.database) as db:
        assert db.execute("SELECT status,attempts FROM business.p4_base_deliveries").fetchone() == {
            "status": "unknown",
            "attempts": 1,
        }


def denied_update(f: P3Fixture, statement: str | sql.Composed, params: tuple[Any, ...]) -> None:
    with connect(f.config.database) as db:
        with pytest.raises(CheckViolation):
            db.execute(statement, params)
        db.rollback()


@pytest.mark.parametrize("status", ["started", "raised", "returned", "not_called"])
def test_c0_trigger_rejects_any_exact_outbox_create_ledger_status(
    fixture: P3Fixture,
    status: str,
) -> None:
    f = fixture
    with original_c0(f) as window:

        async def run() -> None:
            session = await current_sender(f, window)
            try:
                assert_rollback_control(f, window, session)
                projection = window.first_create
                assert projection
                with connect(f.inventory.owner) as db:
                    prior = uuid4()
                    db.execute(
                        """INSERT INTO business.p4_sdk_windows
                    (id,organization_id,shop_id,expires_at,configured_enabled,method_caps,
                    verification_mode) VALUES(%s,%s,%s,clock_timestamp()-interval '1 second',
                    true,%s,'controlled_sdk')""",
                        (
                            prior,
                            window.organization_id,
                            window.shop_id,
                            Jsonb({"bitable.v1.app_table_record.create": 1}),
                        ),
                    )
                    # 明示人工构造的可能调用历史；没有调用SDK，也不篡改已有历史行。
                    db.execute(
                        """INSERT INTO business.p4_sdk_calls
                    (id,window_id,subject_id,task_id,scope_kind,method,status,completed_at)
                    VALUES(%s,%s,%s,%s,'base_projection','bitable.v1.app_table_record.create',
                    %s,CASE WHEN %s='started' THEN NULL ELSE clock_timestamp() END)""",
                        (
                            uuid4(),
                            prior,
                            projection.outbox_id,
                            next(iter(window.task_ids)),
                            status,
                            status,
                        ),
                    )
                denied_update(f, SEND, (session.owner, projection.outbox_id))
            finally:
                await session.close(clean=True)

        asyncio.run(run())


def test_c0_trigger_keeps_neighbor_bindings_unknown_history_and_revoked_permission_denied(
    fixture: P3Fixture,
) -> None:
    f = fixture
    with original_c0(f) as window:

        async def run() -> None:
            session = await current_sender(f, window)
            try:
                assert_rollback_control(f, window, session)
                projection = window.first_create
                assert projection
                statements: list[tuple[str, sql.Composable]] = [
                    ("client_token", sql.SQL("gen_random_uuid()")),
                    ("item_id", sql.SQL("gen_random_uuid()")),
                    ("projection_hash", sql.Literal("c" * 64)),
                    ("version", sql.Literal(2)),
                    ("attempts", sql.Literal(3)),
                    ("unknown_since", sql.Literal(None)),
                    ("first_attempt_at", sql.Literal(None)),
                    ("last_operation", sql.Literal("update")),
                    ("external_id", sql.Literal("synthetic-anchor")),
                    ("claimed_by", sql.Literal("wrong-current-owner")),
                ]
                for field, expression in statements:
                    # 固定测试语句集合，没有入站/外部输入；不改共享源码状态机。
                    assignments = {
                        "status": sql.Literal("sending"),
                        "last_operation": sql.Literal("create"),
                        "attempts": sql.Literal(2),
                        "claimed_by": sql.Literal(session.owner),
                        field: expression,
                    }
                    query = sql.SQL(
                        "UPDATE business.p4_base_deliveries SET {} WHERE outbox_id=%s"
                    ).format(
                        sql.SQL(",").join(
                            sql.SQL("{}={}").format(sql.Identifier(column), value)
                            for column, value in assignments.items()
                        )
                    )
                    denied_update(f, query, (projection.outbox_id,))
                with connect(f.inventory.owner) as db:
                    db.execute(
                        "UPDATE business.principals SET auth_version=auth_version+1 WHERE id=%s",
                        (f.actor.principal_id,),
                    )
                denied_update(f, SEND, (session.owner, projection.outbox_id))
            finally:
                await session.close(clean=True)

        asyncio.run(run())


def test_c0_trigger_rejects_actual_current_window_expiry_without_reset(fixture: P3Fixture) -> None:
    f = fixture
    with original_c0(f) as original:
        value = original.model_dump(mode="json")
        expiry = datetime.now(UTC) + timedelta(seconds=18)
        value["expires_at"] = expiry.isoformat()
        value["workflow_recovery"]["expires_at"] = expiry.isoformat()
        window = ControlledWorkerWindow.model_validate_json(json.dumps(value))

        async def run() -> None:
            session = await current_sender(f, window)
            try:
                assert_rollback_control(f, window, session)
                await asyncio.sleep(max(0, (expiry - datetime.now(UTC)).total_seconds()) + 0.02)
                assert window.first_create
                denied_update(f, SEND, (session.owner, window.first_create.outbox_id))
            finally:
                await session.close(clean=True)

        asyncio.run(run())


def test_forward_0012_upgrade_preserves_original_c0_rows_and_checkpoint_bytes(
    fixture: P3Fixture,
    tmp_path: Path,
) -> None:
    # 固定d97完整源码闭包在独立子进程真实创建原0012 C0，不借当前0014缓存。
    stage: MigrationStage = "prepare-migrations"
    reported = False
    try:
        migration_diag(stage)
        historical = extract_legacy(tmp_path / "source-d97")
        old_migrations = tmp_path / "schema-0012"
        first_create_migrations = historical / "backend/migrations"
        shutil.copytree(first_create_migrations, old_migrations)
        (old_migrations / "versions/0013_p4_first_create.py").unlink()
        name = "p4_c0_preserve_" + uuid4().hex
        owner = fixture.inventory.owner.model_copy(update={"name": name})
        app = fixture.config.database.model_copy(update={"name": name})
        stage = "create-db"
        migration_diag(stage)
        with psycopg.connect(**fixture.inventory.owner.kwargs(), autocommit=True) as admin:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            try:
                stage = "migrate0012"
                migration_diag(stage)
                migrate(owner, migrations=old_migrations)
                stage = "checkpointer"
                migration_diag(stage)
                asyncio.run(setup_checkpointer(owner))
                stage = "grant-runtime"
                # 旧grant/init/C0及client close由固定d97子进程完整执行并分类。
                run_legacy_c0(owner, app, tmp_path / "legacy-private", historical)

                def snapshot() -> dict[str, tuple[int, str]]:
                    with connect(owner) as db:
                        names = db.execute("""SELECT schemaname,tablename FROM pg_tables
                            WHERE schemaname IN ('business','checkpoints')
                            AND tablename<>'alembic_version'
                            ORDER BY schemaname,tablename""").fetchall()
                        result = {}
                        for row in names:
                            # 0027 adds r5_* columns to existing M1 tables; compare the
                            # original column values, not the additive extension.
                            rows = db.execute(
                                sql.SQL(
                                    "SELECT (to_jsonb(t) - 'r5_draft_id' - 'evidence_kind'"
                                    " - 'r5_evidence_id')::text AS body FROM {} t"
                                ).format(sql.Identifier(row["schemaname"], row["tablename"]))
                            ).fetchall()
                            encoded = "\n".join(sorted(r["body"] for r in rows)).encode()
                            result[row["schemaname"] + "." + row["tablename"]] = (
                                len(rows),
                                hashlib.sha256(encoded).hexdigest(),
                            )
                        return result

                stage = "snapshot-before"
                migration_diag(stage)
                before = snapshot()
                stage = "migrate0013"
                migration_diag(stage)
                migrate(owner, migrations=first_create_migrations)
                stage = "snapshot-after"
                migration_diag(stage)
                after = snapshot()
                stage = "compare"
                migration_diag(stage)
                assert after == before
                stage = "revision-check"
                migration_diag(stage)
                with connect(owner) as db:
                    assert db.execute(
                        "SELECT version_num FROM business.alembic_version"
                    ).fetchone() == {"version_num": "0013_p4_first_create"}
                stage = "migrate-current"
                migration_diag(stage)
                migrate(owner)
                stage = "snapshot-current"
                migration_diag(stage)
                current = snapshot()
                stage = "compare-current"
                migration_diag(stage)
                assert set(current) - set(before) == {
                    "business.p3_template_results",
                    "business.p4_read_replies",
                    "business.p4_clarification_requests",
                    "business.p4_history_recoveries",
                    "business.p4_history_messages",
                    "business.p4_read_message_sources",
                    "business.p5_commerce_source_bindings",
                    "business.p6_daily_source_bindings",
                    "business.p6_daily_snapshots",
                    "business.p6_daily_reports",
                    "business.p6_knowledge_documents",
                    "business.p6_knowledge_authorizations",
                    "business.p6_knowledge_chunks",
                    "business.p6_knowledge_embeddings",
                    "business.p6_knowledge_registries",
                    "business.readonly_inquiries",
                    "business.p6_daily_destinations",
                    "business.p6_daily_schedules",
                    "business.p6_daily_schedule_runs",
                    "business.p6_daily_questions",
                    "business.p6_daily_deliveries",
                    "business.p6_daily_fake_receipts",
                    "business.p6_copy_products",
                    "business.p6_copy_candidates",
                    "business.p6_copy_decisions",
                    "business.p6_copy_drafts",
                    "business.v4_demo_fixture_versions",
                    "business.v4_demo_tenants",
                    "business.v4_demo_shops",
                    "business.v4_demo_personas",
                    "business.v4_demo_bootstraps",
                    "business.v4_demo_sessions",
                    "business.v4_demo_receipts",
                    "business.v4_demo_events",
                    "business.v4_demo_overlays",
                    "business.v4_demo_rate_attempts",
                    "business.v41_product_tags",
                    "business.v41_order_fulfillments",
                    "business.v41_import_jobs",
                    "business.v41_import_products",
                    "business.v41_action_receipts",
                    "business.v41_action_events",
                    "business.v41_security_policy",
                    "business.r5_action_confirmations",
                    "business.r5_action_drafts",
                    "business.r5_action_evidence",
                    "business.r5_freight_lines",
                    "business.r5_import_jobs",
                    "business.r5_import_receipts",
                    "business.r5_settlement_rows",
                    "business.r5_sku_costs",
                }
                assert {key: current[key] for key in before} == before
                assert current["business.p3_template_results"][0] == 0
                assert current["business.p4_read_replies"][0] == 0
                assert current["business.p4_clarification_requests"][0] == 0
                assert all(
                    current["business." + table][0] == 0
                    for table in (
                        "p4_history_recoveries",
                        "p4_history_messages",
                        "p4_read_message_sources",
                        "p5_commerce_source_bindings",
                        "p6_daily_source_bindings",
                        "p6_daily_snapshots",
                        "p6_daily_reports",
                        "p6_knowledge_documents",
                        "p6_knowledge_authorizations",
                        "p6_knowledge_chunks",
                        "p6_knowledge_embeddings",
                        "p6_knowledge_registries",
                        "readonly_inquiries",
                        "p6_daily_destinations",
                        "p6_daily_schedules",
                        "p6_daily_schedule_runs",
                        "p6_daily_questions",
                        "p6_daily_deliveries",
                        "p6_daily_fake_receipts",
                        "p6_copy_products",
                        "p6_copy_candidates",
                        "p6_copy_decisions",
                        "p6_copy_drafts",
                        "r5_action_confirmations",
                        "r5_action_drafts",
                        "r5_action_evidence",
                        "r5_freight_lines",
                        "r5_import_jobs",
                        "r5_import_receipts",
                        "r5_settlement_rows",
                        "r5_sku_costs",
                        "v4_demo_fixture_versions",
                        "v4_demo_tenants",
                        "v4_demo_shops",
                        "v4_demo_personas",
                        "v4_demo_bootstraps",
                        "v4_demo_sessions",
                        "v4_demo_receipts",
                        "v4_demo_events",
                        "v4_demo_overlays",
                        "v4_demo_rate_attempts",
                        "v41_product_tags",
                        "v41_order_fulfillments",
                        "v41_import_jobs",
                        "v41_import_products",
                        "v41_action_receipts",
                        "v41_action_events",
                        "v41_security_policy",
                    )
                )
                stage = "grant-current"
                migration_diag(stage)
                grant_runtime(owner)
                stage = "current-grant-check"
                migration_diag(stage)
                with connect(owner) as db:
                    for table in (
                        "p3_template_results",
                        "p4_read_replies",
                        "p4_clarification_requests",
                        "p4_history_recoveries",
                        "p4_history_messages",
                        "p4_read_message_sources",
                    ):
                        for privilege in ("SELECT", "INSERT"):
                            assert db.execute(
                                "SELECT has_table_privilege('commerceops_app',%s,%s) AS allowed",
                                ("business." + table, privilege),
                            ).fetchone() == {"allowed": True}
                        for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
                            assert db.execute(
                                "SELECT has_table_privilege('commerceops_app',%s,%s) AS allowed",
                                ("business." + table, privilege),
                            ).fetchone() == {"allowed": False}
                    for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                        assert db.execute(
                            "SELECT has_table_privilege('commerceops_app',%s,%s) AS allowed",
                            ("business.p5_commerce_source_bindings", privilege),
                        ).fetchone() == {"allowed": privilege == "SELECT"}
                    for column in (
                        "status",
                        "attempts",
                        "claimed_by",
                        "first_attempt_at",
                        "message_id",
                        "last_error",
                    ):
                        assert db.execute(
                            "SELECT has_column_privilege('commerceops_app',"
                            "'business.p4_read_replies',%s,'UPDATE') AS allowed",
                            (column,),
                        ).fetchone() == {"allowed": True}
                    assert db.execute(
                        "SELECT has_column_privilege('commerceops_app',"
                        "'business.p4_read_replies','payload','UPDATE') AS allowed"
                    ).fetchone() == {"allowed": False}
                    columns = db.execute("""SELECT column_name,has_column_privilege(
                        'commerceops_app','business.p4_clarification_requests',
                        column_name,'UPDATE') AS allowed FROM information_schema.columns
                        WHERE table_schema='business'
                        AND table_name='p4_clarification_requests'""").fetchall()
                    assert {row["column_name"] for row in columns if row["allowed"]} == {
                        "round",
                        "candidate",
                        "candidate_hash",
                        "state",
                        "task_id",
                        "confirmed_inbox_id",
                        "updated_at",
                    }
                    assert db.execute(
                        "SELECT rolsuper,rolcreatedb,rolcreaterole FROM pg_roles "
                        "WHERE rolname='commerceops_app'"
                    ).fetchone() == {
                        "rolsuper": False,
                        "rolcreatedb": False,
                        "rolcreaterole": False,
                    }
                stage = "current-revision-check"
                migration_diag(stage)
                with connect(owner) as db:
                    assert db.execute(
                        "SELECT version_num FROM business.alembic_version"
                    ).fetchone() == {"version_num": "0028_r5_cost_freight_recon"}
                emit(
                    "c0_migration_preserved",
                    source_sha="d97c6ae8007eb5b69024e514210860f42359673d",
                    original_tables=len(before),
                    original_rows=sum(v[0] for v in before.values()),
                    checkpoints=before["checkpoints.checkpoints"][0],
                    new_tables_empty=43,
                    original_all_bytes_equal=True,
                    first_create_head="0013_p4_first_create",
                    current_head="0028_r5_cost_freight_recon",
                    current_grants_verified=True,
                )
            except BaseException as error:
                if isinstance(error, LegacyC0Failure):
                    reported = True  # 子进程已分类原历史失败，不能冒称当前API失败。
                if not reported:
                    migration_diag(stage, error)
                    reported = True
                raise
            finally:
                migration_diag("cleanup-db")
                try:
                    admin.execute(
                        sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
                    )
                except BaseException as error:
                    migration_diag("cleanup-db", error)
                    reported = True
                    raise
            stage = "cleanup-admin"
            migration_diag(stage)
    except BaseException as error:
        if not reported:
            migration_diag(stage, error)
        raise
