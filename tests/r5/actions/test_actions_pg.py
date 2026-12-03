"""A4 主体真实 PG：草稿→确认/拒绝→唯一内部项→原键回执，复用 M1 审批/执行/工作项表。"""

import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from commerceops.application.r5 import actions as dto
from commerceops.application.replenishment.contracts import WebFailure
from commerceops.infrastructure.database import connect

from tests.r5.actions import support

pytestmark = pytest.mark.integration


def test_confirm_creates_single_internal_chain() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"].actor
        draft = store.create_draft(creator, owned.draft())
        assert draft.status == "draft" and draft.demo_tenant is False

        request = owned.confirm(draft)
        receipt = store.confirm(creator, request)

        assert receipt.decision == "confirm" and not receipt.duplicate
        assert None not in (
            receipt.task_id,
            receipt.approval_id,
            receipt.execution_id,
            receipt.item_id,
        )
        with connect(owned.owner) as db:
            task = db.execute(
                "SELECT * FROM business.business_tasks WHERE id=%s", (receipt.task_id,)
            ).fetchone()
            plan = db.execute(
                """SELECT * FROM business.replenishment_plans
                WHERE id=(SELECT plan_id FROM business.approvals WHERE id=%s)""",
                (receipt.approval_id,),
            ).fetchone()
            approval = db.execute(
                "SELECT * FROM business.approvals WHERE id=%s", (receipt.approval_id,)
            ).fetchone()
            execution = db.execute(
                "SELECT * FROM business.executions WHERE id=%s", (receipt.execution_id,)
            ).fetchone()
            item = db.execute(
                "SELECT * FROM business.replenishment_items WHERE id=%s", (receipt.item_id,)
            ).fetchone()
            evidence = db.execute(
                "SELECT * FROM business.r5_action_evidence WHERE draft_id=%s",
                (draft.draft_id,),
            ).fetchone()
        assert task is not None and plan is not None and approval is not None
        assert execution is not None and item is not None and evidence is not None
        assert (task["kind"], task["workflow_version"], task["state"]) == (
            "r5_action",
            "r5-action-v1",
            "completed",
        )
        assert task["active_plan_id"] == plan["id"]
        assert plan["evidence_kind"] == "r5_action"
        assert plan["r5_draft_id"] == draft.draft_id and plan["status"] == "executed"
        assert plan["report_id"] is None and plan["snapshot_id"] is None
        assert approval["status"] == "approved"
        assert approval["decided_by"] == owned.users["creator"].principal
        assert approval["decision_source"] == "web"
        assert approval["decision_request_key"] == request.request_key
        assert approval["consumed_at"] is not None
        assert execution["evidence_kind"] == "r5_action"
        assert execution["r5_evidence_id"] == evidence["evidence_id"]
        assert execution["revalidation_snapshot_id"] is None
        assert execution["item_ids"] == [receipt.item_id]
        assert item["evidence_kind"] == "r5_action"
        assert item["status"] == "open" and item["quantity"] == 12
        assert item["source_snapshot_id"] is None
        assert owned.count("replenishment_items") == 1
        assert owned.count("executions") == 1
        assert owned.count("v41_action_receipts") == 0
        assert owned.count("p3_observations") == 0
        assert owned.count("analysis_reports") == 0
        assert owned.count("commerce_snapshots") == 0
        assert owned.count("r5_action_confirmations") == 1
        lookup = store.lookup(creator, request.request_key)
        assert lookup.status == "CONFIRMED" and lookup.receipt is not None
        assert lookup.receipt.item_id == receipt.item_id


def test_same_key_ten_concurrent_confirms_create_one_item() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"].actor
        draft = store.create_draft(creator, owned.draft())
        request = owned.confirm(draft)

        def run(_: int) -> dto.ConfirmReceipt:
            return owned.store().confirm(creator, request)

        with ThreadPoolExecutor(max_workers=10) as pool:
            receipts = list(pool.map(run, range(10)))
        assert owned.count("replenishment_items") == 1
        assert owned.count("executions") == 1
        assert owned.count("r5_action_evidence") == 1
        assert owned.count("r5_action_confirmations") == 1
        identifiers = {(r.task_id, r.approval_id, r.execution_id, r.item_id) for r in receipts}
        assert len(identifiers) == 1
        assert sum(1 for receipt in receipts if not receipt.duplicate) == 1


def test_second_request_key_same_draft_is_rejected() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"].actor
        draft = store.create_draft(creator, owned.draft())
        store.confirm(creator, owned.confirm(draft))
        with pytest.raises(dto.ActionRejected) as caught:
            store.confirm(creator, owned.confirm(draft))
        assert caught.value.code == "DRAFT_ALREADY_DECIDED"
        assert owned.count("replenishment_items") == 1


def test_confirmed_draft_cannot_be_rejected() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"].actor
        draft = store.create_draft(creator, owned.draft())
        store.confirm(creator, owned.confirm(draft))
        with pytest.raises(dto.ActionRejected) as caught:
            store.confirm(creator, owned.confirm(draft, decision="reject"))
        assert caught.value.code == "DRAFT_ALREADY_DECIDED"


def test_reject_path_creates_no_business_chain() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"].actor
        draft = store.create_draft(creator, owned.draft())
        request = owned.confirm(draft, decision="reject")
        receipt = store.confirm(creator, request)

        assert receipt.decision == "reject"
        assert receipt.task_id is None and receipt.item_id is None
        assert store.draft(creator, draft.draft_id).status == "rejected"
        assert store.lookup(creator, request.request_key).status == "REJECTED"
        for table in (
            "business_tasks",
            "replenishment_plans",
            "approvals",
            "executions",
            "replenishment_items",
            "r5_action_evidence",
        ):
            assert owned.count(table) == 0, table


def test_version_and_facts_mismatch_rejected() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"].actor
        draft = store.create_draft(creator, owned.draft())
        with pytest.raises(dto.ActionRejected) as caught:
            store.confirm(creator, owned.confirm(draft, expected_version=2))
        assert caught.value.code == "VERSION_CONFLICT"
        with pytest.raises(dto.ActionRejected) as caught:
            store.confirm(creator, owned.confirm(draft, expected_facts_hash="e" * 64))
        assert caught.value.code == "STALE_SOURCE"
        assert store.draft(creator, draft.draft_id).status == "draft"
        assert owned.count("business_tasks") == 0


def test_expired_draft_is_rejected() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"].actor
        draft = store.create_draft(creator, owned.draft())
        with connect(owned.owner) as db:
            db.execute("ALTER TABLE business.r5_action_drafts DISABLE TRIGGER r5_draft_write")
            try:
                db.execute(
                    """UPDATE business.r5_action_drafts
                    SET created_at=clock_timestamp()-interval '20 minutes',
                        expires_at=clock_timestamp()-interval '1 minute'
                    WHERE draft_id=%s""",
                    (draft.draft_id,),
                )
            finally:
                db.execute("ALTER TABLE business.r5_action_drafts ENABLE TRIGGER r5_draft_write")
        with pytest.raises(dto.ActionRejected) as caught:
            store.confirm(creator, owned.confirm(draft))
        assert caught.value.code == "DRAFT_EXPIRED"
        # 过期检查只拒绝，不在失败事务里改状态；草稿保持 draft，可被后续清理/重试读取。
        assert store.draft(creator, draft.draft_id).status == "draft"
        assert owned.count("business_tasks") == 0


def test_cross_shop_peer_and_approver_cannot_confirm() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        draft = store.create_draft(owned.users["creator"].actor, owned.draft())
        for name in ("peer", "approver", "other", "demo"):
            with pytest.raises(dto.ActionRejected) as caught:
                store.confirm(owned.users[name].actor, owned.confirm(draft))
            assert caught.value.code == "RESOURCE_NOT_FOUND", name
        with pytest.raises(dto.ActionRejected) as caught:
            store.create_draft(owned.users["other"].actor, owned.draft(shop=owned.shop_a))
        assert caught.value.code == "ACCESS_DENIED"
        with pytest.raises(dto.ActionRejected) as caught:
            store.create_draft(owned.users["demo"].actor, owned.draft(shop=owned.shop_a))
        assert caught.value.code == "RESOURCE_NOT_FOUND"
        assert owned.count("business_tasks") == 0


def test_revoked_role_and_auth_version_are_denied() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"]
        draft = store.create_draft(creator.actor, owned.draft())
        with connect(owned.owner) as db:
            db.execute(
                """UPDATE business.principal_role_shop_grants SET enabled=false
                WHERE principal_id=%s AND shop_id=%s AND role='operator'""",
                (creator.principal, owned.shop_a),
            )
        with pytest.raises(WebFailure) as revoked:
            store.confirm(creator.actor, owned.confirm(draft))
        # 0005 的 scope 触发器在撤权时递增 auth_version，会话随即失效（撤权生效）。
        assert revoked.value.code == "SESSION_INVALID"
        with connect(owned.owner) as db:
            db.execute(
                """UPDATE business.principal_role_shop_grants SET enabled=true
                WHERE principal_id=%s AND shop_id=%s AND role='operator'""",
                (creator.principal, owned.shop_a),
            )
            db.execute(
                "UPDATE business.principals SET auth_version=auth_version+1 WHERE id=%s",
                (creator.principal,),
            )
        with pytest.raises(WebFailure) as session_error:
            store.confirm(creator.actor, owned.confirm(draft))
        assert session_error.value.code == "SESSION_INVALID"
        assert owned.count("business_tasks") == 0


def test_tampered_draft_payload_is_rejected() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"].actor
        draft = store.create_draft(creator, owned.draft())
        with connect(owned.owner) as db:
            db.execute("ALTER TABLE business.r5_action_drafts DISABLE TRIGGER r5_draft_write")
            try:
                payload = {
                    "schema_version": "r5-action-draft-v1",
                    "item": {
                        "sku_key": "shop-a/sku-a1",
                        "stock_pool_key": "pool-tampered",
                        "quantity": 999,
                    },
                }
                db.execute(
                    "UPDATE business.r5_action_drafts SET payload=%s WHERE draft_id=%s",
                    (json.dumps(payload), draft.draft_id),
                )
            finally:
                db.execute("ALTER TABLE business.r5_action_drafts ENABLE TRIGGER r5_draft_write")
        with pytest.raises(dto.ActionRejected) as caught:
            store.confirm(creator, owned.confirm(draft))
        assert caught.value.code == "DRAFT_TAMPERED"


def test_demo_tenant_marker_is_persisted_and_separated() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"].actor
        demo_user = owned.users["demo"].actor
        plain = store.create_draft(creator, owned.draft())
        store.confirm(creator, owned.confirm(plain))
        demo = store.create_draft(demo_user, owned.draft(shop=owned.demo_shop))
        demo_receipt = store.confirm(demo_user, owned.confirm(demo))

        assert plain.demo_tenant is False and demo.demo_tenant is True
        assert owned.count("r5_action_confirmations", "WHERE demo_tenant=true") == 1
        assert owned.count("r5_action_confirmations", "WHERE demo_tenant=false") == 1
        with connect(owned.owner) as db:
            row = db.execute(
                "SELECT demo_tenant FROM business.r5_action_evidence WHERE draft_id=%s",
                (demo_receipt.draft_id,),
            ).fetchone()
        assert row is not None and row["demo_tenant"] is True


def test_lookup_unknown_before_confirm() -> None:
    with support.owned_database() as owned:
        assert owned.store().lookup(owned.users["creator"].actor, uuid4()).status == "UNKNOWN"


def test_open_pool_conflict_is_classified() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"].actor
        pool = "pool-shared-" + uuid4().hex[:8]
        first = store.create_draft(creator, owned.draft(stock_pool=pool))
        store.confirm(creator, owned.confirm(first))
        second = store.create_draft(creator, owned.draft(stock_pool=pool))
        with pytest.raises(dto.ActionRejected) as caught:
            store.confirm(creator, owned.confirm(second))
        assert caught.value.code == "OPEN_ITEM_CONFLICT"
        assert owned.count("replenishment_items") == 1


def test_existing_m1_kinds_still_reject_evidence_gaps() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"].actor
        draft = store.create_draft(creator, owned.draft())
        receipt = store.confirm(creator, owned.confirm(draft))
        with connect(owned.owner) as db:
            # 默认 p3 item 缺少 observation 快照：既有 kind 的绑定 CHECK 仍拒绝。
            with pytest.raises(psycopg.errors.CheckViolation):
                db.execute(
                    """INSERT INTO business.replenishment_items
                    (id,organization_id,shop_id,task_id,execution_id,sku_key,
                     stock_pool_key,quantity,status,source_snapshot_id,approved_plan_id,
                     approved_by,created_at,updated_at)
                    VALUES (%s,%s,%s,%s,%s,'shop-a/sku-a1','pool-gap',1,'open',NULL,
                     %s,%s,clock_timestamp(),clock_timestamp())""",
                    (
                        uuid4(),
                        owned.organization,
                        owned.shop_a,
                        receipt.task_id,
                        receipt.execution_id,
                        uuid4(),
                        owned.users["creator"].principal,
                    ),
                )
        with connect(owned.owner) as db, pytest.raises(psycopg.errors.CheckViolation):
            db.execute(
                "UPDATE business.replenishment_plans SET r5_draft_id=NULL WHERE id="
                "(SELECT plan_id FROM business.approvals WHERE id=%s)",
                (receipt.approval_id,),
            )
        assert owned.count("replenishment_items") == 1
        assert owned.count("replenishment_plans") == 1


def test_decided_draft_does_not_leak_state_to_peers() -> None:
    with support.owned_database() as owned:
        store = owned.store()
        creator = owned.users["creator"].actor
        draft = store.create_draft(creator, owned.draft())
        store.confirm(creator, owned.confirm(draft))
        for name in ("peer", "approver"):
            with pytest.raises(dto.ActionRejected) as caught:
                store.confirm(owned.users[name].actor, owned.confirm(draft))
            assert caught.value.code == "RESOURCE_NOT_FOUND", name
