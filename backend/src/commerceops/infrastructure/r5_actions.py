"""R5 A4 ActionDraft 落库：草稿、确认/拒绝、原键回执。

确认在同一事务内创建 business_tasks(r5_action) → p3_task_sources → replenishment_plans
(evidence_kind='r5_action') → approvals（人工确认即 decide）→ r5_action_evidence →
executions → replenishment_items；不写 p3_observations/analysis_reports/commerce_snapshots，
不写 v41_action_receipts。M1 表约束由 0027 的 r5_action 分支隔离。
"""

import hashlib
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from psycopg import errors
from psycopg.types.json import Jsonb

from commerceops.application.r5 import actions as dto
from commerceops.application.replenishment.contracts import WebActor
from commerceops.domain.commerce_values import canonical_bytes, facts_hash
from commerceops.infrastructure.database import DatabaseSettings, connect
from commerceops.infrastructure.web_sessions import DB, actor_guard, now, role_scope

RETRYABLE = (errors.DeadlockDetected, errors.SerializationFailure, errors.LockNotAvailable)
DRAFT_CONFLICTS = frozenset(
    {
        "r5_action_confirmations_pkey",
        "r5_action_confirmations_evidence_id_key",
        "r5_action_evidence_draft_id_key",
        "r5_action_evidence_task_id_key",
        "r5_action_evidence_plan_id_key",
        "r5_action_evidence_approval_id_key",
        "executions_task_id_key",
        "executions_plan_id_key",
        "executions_approval_id_key",
        "executions_operation_key_key",
        "approvals_plan_id_key",
        "replenishment_plans_task_id_version_key",
        "replenishment_items_execution_id_sku_key_key",
    }
)


def _draft(row: dict[str, Any]) -> dto.DraftView:
    return dto.DraftView(
        draft_id=row["draft_id"],
        organization_id=row["organization_id"],
        shop_id=row["shop_id"],
        principal_id=row["principal_id"],
        kind=row["kind"],
        title=row["title"],
        reason=row["reason"],
        facts_hash=row["facts_hash"],
        plan_version=row["plan_version"],
        payload=dto.ActionPayload.model_validate(row["payload"]),
        payload_digest=row["payload_digest"],
        source_refs=tuple(dto.DraftSourceRef.model_validate(item) for item in row["source_refs"]),
        demo_tenant=row["demo_tenant"],
        status=row["status"],
        approval_ref=row["approval_ref"],
        created_at=row["created_at"],
        expires_at=row["expires_at"],
    )


def _receipt(row: dict[str, Any], *, duplicate: bool) -> dto.ConfirmReceipt:
    # 回执只含 R5 证据域字段；task/approval/execution/item 由 evidence 行关联。
    links = row.get("evidence_links")
    return dto.ConfirmReceipt(
        request_key=row["request_key"],
        draft_id=row["draft_id"],
        decision=row["decision"],
        task_id=UUID(links["task_id"]) if links else None,
        approval_id=UUID(links["approval_id"]) if links else None,
        execution_id=UUID(links["execution_id"]) if links else None,
        item_id=UUID(links["item_id"]) if links else None,
        duplicate=duplicate,
        committed_at=row["created_at"],
    )


RECEIPT_SQL = """
SELECT c.*, CASE WHEN c.evidence_id IS NULL THEN NULL ELSE jsonb_build_object(
 'task_id',v.task_id,'approval_id',v.approval_id,'execution_id',e.id,'item_id',i.id)
 END AS evidence_links
FROM business.r5_action_confirmations c
LEFT JOIN business.r5_action_evidence v ON v.evidence_id=c.evidence_id
LEFT JOIN business.executions e ON e.plan_id=v.plan_id
LEFT JOIN business.replenishment_items i ON i.execution_id=e.id
"""


class R5ActionsStore:
    def __init__(
        self,
        settings: DatabaseSettings,
        *,
        ttl_seconds: int = 900,
        key_version: str = "r5-action-v1",
    ) -> None:
        if type(ttl_seconds) is not int or not 60 <= ttl_seconds <= 3600:
            raise ValueError("INVALID_DRAFT_TTL")
        self.settings, self.ttl_seconds, self.key_version = (
            settings,
            ttl_seconds,
            key_version,
        )

    def create_draft(self, actor: WebActor, request: dto.CreateDraftRequest) -> dto.DraftView:
        digest = dto.payload_digest(request.payload)
        with connect(self.settings) as db:
            actor_guard(db, actor)
            if (
                db.execute(
                    "SELECT 1 FROM business.shops WHERE id=%s AND organization_id=%s",
                    (request.shop_id, actor.organization_id),
                ).fetchone()
                is None
            ):
                raise dto.ActionRejected("RESOURCE_NOT_FOUND")
            if not role_scope(db, actor, request.shop_id, "operator"):
                raise dto.ActionRejected("ACCESS_DENIED")
            stamp = now(db)
            draft_id = uuid4()
            row = db.execute(
                """INSERT INTO business.r5_action_drafts
                (draft_id,organization_id,shop_id,principal_id,kind,title,reason,
                 facts_hash,plan_version,payload,payload_digest,source_refs,demo_tenant,
                 created_at,expires_at)
                VALUES (%s,%s,%s,%s,'internal_task',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING *""",
                (
                    draft_id,
                    actor.organization_id,
                    request.shop_id,
                    actor.principal_id,
                    request.title,
                    request.reason,
                    request.facts_hash,
                    request.plan_version,
                    Jsonb(request.payload.model_dump(mode="json")),
                    digest,
                    Jsonb([ref.model_dump(mode="json") for ref in request.source_refs]),
                    self._demo(db, actor.organization_id),
                    stamp,
                    stamp + timedelta(seconds=self.ttl_seconds),
                ),
            ).fetchone()
        if row is None:
            raise dto.ActionRejected("SERVICE_UNAVAILABLE")
        return _draft(row)

    def draft(self, actor: WebActor, draft_id: UUID) -> dto.DraftView:
        with connect(self.settings) as db:
            actor_guard(db, actor)
            row = db.execute(
                """SELECT * FROM business.r5_action_drafts
                WHERE draft_id=%s AND organization_id=%s""",
                (draft_id, actor.organization_id),
            ).fetchone()
            if row is None:
                raise dto.ActionRejected("RESOURCE_NOT_FOUND")
            visible = row["principal_id"] == actor.principal_id and role_scope(
                db, actor, row["shop_id"], "operator"
            )
            if not visible and not role_scope(db, actor, row["shop_id"], "approver"):
                raise dto.ActionRejected("RESOURCE_NOT_FOUND")
        return _draft(row)

    def confirm(
        self, actor: WebActor, request: dto.ConfirmRequest, *, duplicate: bool = False
    ) -> dto.ConfirmReceipt:
        request_hash = dto.request_hash(request)
        try:
            with connect(self.settings) as db:
                actor_guard(db, actor)
                self._locks(
                    db,
                    (
                        f"r5:confirm:{actor.principal_id}:{request.request_key}",
                        f"r5:draft:{request.draft_id}",
                    ),
                )
                draft = db.execute(
                    """SELECT * FROM business.r5_action_drafts
                    WHERE draft_id=%s AND organization_id=%s FOR UPDATE""",
                    (request.draft_id, actor.organization_id),
                ).fetchone()
                if draft is None:
                    raise dto.ActionRejected("RESOURCE_NOT_FOUND")
                replay = self._replay_key(db, actor, request, request_hash)
                if replay is not None:
                    return replay
                # 非创建人一律 404：不得通过 DRAFT_ALREADY_DECIDED 泄露草稿存在/状态。
                if draft["principal_id"] != actor.principal_id:
                    raise dto.ActionRejected("RESOURCE_NOT_FOUND")
                if not role_scope(db, actor, draft["shop_id"], "operator"):
                    raise dto.ActionRejected("ACCESS_DENIED")
                decided = db.execute(
                    "SELECT 1 FROM business.r5_action_confirmations WHERE draft_id=%s",
                    (request.draft_id,),
                ).fetchone()
                if decided is not None:
                    raise dto.ActionRejected("DRAFT_ALREADY_DECIDED")
                stamp = now(db)
                if draft["status"] != "draft":
                    raise dto.ActionRejected("DRAFT_ALREADY_DECIDED")
                if request.expected_version != draft["plan_version"]:
                    raise dto.ActionRejected("VERSION_CONFLICT")
                if request.expected_facts_hash != draft["facts_hash"]:
                    raise dto.ActionRejected("STALE_SOURCE")
                payload = dto.ActionPayload.model_validate(draft["payload"])
                if dto.payload_digest(payload) != draft["payload_digest"]:
                    raise dto.ActionRejected("DRAFT_TAMPERED")
                if stamp >= draft["expires_at"]:
                    # 过期草稿保持只读状态，任何确认/拒绝都拒绝；不在此事务内改状态。
                    raise dto.ActionRejected("DRAFT_EXPIRED")
                if request.decision == "reject":
                    self._reject(db, actor, request, draft, request_hash)
                else:
                    self._build(db, actor, request, draft, payload, request_hash, stamp)
                row = db.execute(
                    RECEIPT_SQL + " WHERE c.principal_id=%s AND c.request_key=%s",
                    (actor.principal_id, request.request_key),
                ).fetchone()
        except errors.UniqueViolation as error:
            return self._conflict(error, actor, request)
        except RETRYABLE:
            raise dto.ActionRejected("CONCURRENT_CONFLICT") from None
        if row is None:
            raise dto.ActionRejected("SERVICE_UNAVAILABLE")
        return _receipt(row, duplicate=duplicate)

    def lookup(self, actor: WebActor, request_key: UUID) -> dto.ConfirmLookup:
        with connect(self.settings) as db:
            actor_guard(db, actor)
            row = db.execute(
                RECEIPT_SQL + " WHERE c.principal_id=%s AND c.request_key=%s"
                " AND c.organization_id=%s",
                (actor.principal_id, request_key, actor.organization_id),
            ).fetchone()
        if row is None:
            return dto.ConfirmLookup(request_key=request_key, status="UNKNOWN")
        if row["decision"] == "confirm":
            return dto.ConfirmLookup(
                request_key=request_key,
                status="CONFIRMED",
                receipt=_receipt(row, duplicate=False),
            )
        return dto.ConfirmLookup(
            request_key=request_key,
            status="REJECTED",
            receipt=_receipt(row, duplicate=False),
        )

    @staticmethod
    def _locks(db: DB, keys: tuple[str, ...]) -> None:
        for key in sorted(keys):
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))

    @staticmethod
    def _demo(db: DB, organization_id: UUID) -> bool:
        # 运行角色无权读 v4_demo_tenants；0027 的 SECURITY DEFINER 布尔探针只暴露存在性。
        row = db.execute(
            "SELECT business.r5_demo_tenant(%s) AS demo", (organization_id,)
        ).fetchone()
        return bool(row is not None and row["demo"])

    def _replay_key(
        self,
        db: DB,
        actor: WebActor,
        request: dto.ConfirmRequest,
        request_hash: str,
    ) -> dto.ConfirmReceipt | None:
        by_key = db.execute(
            RECEIPT_SQL + " WHERE c.principal_id=%s AND c.request_key=%s",
            (actor.principal_id, request.request_key),
        ).fetchone()
        if by_key is None:
            return None
        if (
            by_key["draft_id"] != request.draft_id
            or by_key["request_hash"] != request_hash
            or by_key["decision"] != request.decision
            or by_key["expected_facts_hash"] != request.expected_facts_hash
            or by_key["expected_version"] != request.expected_version
        ):
            raise dto.ActionRejected("IDEMPOTENCY_CONFLICT")
        return _receipt(by_key, duplicate=True)

    def _reject(
        self,
        db: DB,
        actor: WebActor,
        request: dto.ConfirmRequest,
        draft: dict[str, Any],
        request_hash: str,
    ) -> None:
        db.execute(
            """UPDATE business.r5_action_drafts SET status='rejected'
            WHERE draft_id=%s AND status='draft'""",
            (request.draft_id,),
        )
        db.execute(
            """INSERT INTO business.r5_action_confirmations
            (draft_id,organization_id,shop_id,principal_id,request_key,request_hash,
             decision,expected_facts_hash,expected_version,reason,evidence_id,demo_tenant)
            VALUES (%s,%s,%s,%s,%s,%s,'reject',%s,%s,%s,NULL,%s)""",
            (
                request.draft_id,
                actor.organization_id,
                draft["shop_id"],
                actor.principal_id,
                request.request_key,
                request_hash,
                request.expected_facts_hash,
                request.expected_version,
                request.reason,
                draft["demo_tenant"],
            ),
        )

    def _build(
        self,
        db: DB,
        actor: WebActor,
        request: dto.ConfirmRequest,
        draft: dict[str, Any],
        payload: dto.ActionPayload,
        request_hash: str,
        stamp: datetime,
    ) -> None:
        shop_id = draft["shop_id"]
        task_id, plan_id, approval_id, evidence_id = uuid4(), uuid4(), uuid4(), uuid4()
        execution_id, item_id = uuid4(), uuid4()
        conversation = self._conversation(db, actor)
        demo = bool(draft["demo_tenant"])
        item = {
            "sku_key": payload.item.sku_key,
            "stock_pool_key": payload.item.stock_pool_key,
            "quantity": payload.item.quantity,
        }
        plan_content = {
            "schema_version": "r5-action-plan-v1",
            "plan_id": str(plan_id),
            "plan_version": 1,
            "task_id": str(task_id),
            "shop_id": str(shop_id),
            "organization_id": str(actor.organization_id),
            "expires_at": draft["expires_at"].isoformat(),
            "draft": {
                "draft_id": str(request.draft_id),
                "title": draft["title"],
                "reason": draft["reason"],
                "facts_hash": draft["facts_hash"],
                "payload_digest": draft["payload_digest"],
                "demo_tenant": demo,
            },
            "source": {
                "source_task_id": str(task_id),
                "report_id": None,
                "snapshot_id": None,
                "facts_hash": draft["facts_hash"],
            },
            "items": [item],
        }
        canonical = canonical_bytes(plan_content).decode()
        plan_hash = hashlib.sha256(canonical.encode()).hexdigest()
        db.execute(
            """INSERT INTO business.business_tasks
            (id,organization_id,shop_id,conversation_id,requester_id,kind,
             normalized_request,workflow_version,thread_id,state)
            VALUES (%s,%s,%s,%s,%s,'r5_action',%s,'r5-action-v1',%s,'queued')""",
            (
                task_id,
                actor.organization_id,
                shop_id,
                conversation,
                actor.principal_id,
                Jsonb(
                    {
                        "schema_version": "r5-action-v1",
                        "draft_id": str(request.draft_id),
                        "shop_id": str(shop_id),
                        "facts_hash": draft["facts_hash"],
                        "demo_tenant": demo,
                    }
                ),
                str(task_id),
            ),
        )
        db.execute(
            """INSERT INTO business.p3_task_sources
            (organization_id,shop_id,task_id,source_task_id,source_report_id,snapshot_id,
             facts_hash,mode,parameters,config_version)
            VALUES (%s,%s,%s,%s,NULL,NULL,NULL,'new_cycle',%s,'r5-action-v1')""",
            (
                actor.organization_id,
                shop_id,
                task_id,
                task_id,
                Jsonb({"schema_version": "r5-action-v1", "draft_id": str(request.draft_id)}),
            ),
        )
        db.execute(
            """INSERT INTO business.replenishment_plans
            (id,organization_id,shop_id,task_id,version,status,source_task_id,
             report_id,snapshot_id,facts_hash,plan_hash,content,canonical_content,
             expires_at,evidence_kind,r5_draft_id)
            VALUES (%s,%s,%s,%s,1,'current',%s,NULL,NULL,%s,%s,%s,%s,%s,
             'r5_action',%s)""",
            (
                plan_id,
                actor.organization_id,
                shop_id,
                task_id,
                task_id,
                draft["facts_hash"],
                plan_hash,
                Jsonb(plan_content),
                canonical,
                draft["expires_at"],
                request.draft_id,
            ),
        )
        db.execute(
            """INSERT INTO business.approvals
            (id,organization_id,shop_id,task_id,plan_id,plan_version,plan_hash,status,
             eligible_principal_ids,nonce_hash,nonce_key_version,expires_at,decision_id,
             decision_action,decision_payload_hash,acknowledged_assumption_keys,
             decided_by,decided_at,decision_source,decision_request_key,consumed_at,
             r5_draft_id,decided_auth_version,decided_identity_id)
            VALUES (%s,%s,%s,%s,%s,1,%s,'approved',%s,%s,%s,%s,%s,'approve',%s,'{}',
             %s,%s,'web',%s,%s,%s,%s,%s)""",
            (
                approval_id,
                actor.organization_id,
                shop_id,
                task_id,
                plan_id,
                plan_hash,
                [actor.principal_id],
                facts_hash(
                    {
                        "schema_version": "r5-action-approval-v1",
                        "plan_id": str(plan_id),
                        "plan_hash": plan_hash,
                        "request_key": str(request.request_key),
                    }
                ),
                self.key_version,
                draft["expires_at"],
                uuid4(),
                facts_hash(
                    {
                        "decision": "confirm",
                        "draft_id": str(request.draft_id),
                        "facts_hash": draft["facts_hash"],
                        "payload_digest": draft["payload_digest"],
                    }
                ),
                actor.principal_id,
                stamp,
                request.request_key,
                stamp,
                request.draft_id,
                actor.auth_version,
                actor.identity_id,
            ),
        )
        db.execute(
            """INSERT INTO business.r5_action_evidence
            (evidence_id,draft_id,organization_id,shop_id,principal_id,task_id,plan_id,
             approval_id,facts_hash,payload_digest,plan_version,source_refs,demo_tenant,
             created_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1,%s,%s,%s,%s)""",
            (
                evidence_id,
                request.draft_id,
                actor.organization_id,
                shop_id,
                actor.principal_id,
                task_id,
                plan_id,
                approval_id,
                draft["facts_hash"],
                draft["payload_digest"],
                Jsonb(draft["source_refs"]),
                demo,
                stamp,
                draft["expires_at"],
            ),
        )
        db.execute(
            """INSERT INTO business.executions
            (id,organization_id,shop_id,task_id,plan_id,approval_id,operation_key,
             request_hash,revalidation_snapshot_id,actor_id,identity_id,auth_version,
             plan_version,plan_hash,freshness_seconds,status,started_at,evidence_kind,
             r5_evidence_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,NULL,%s,%s,%s,1,%s,1,'building',%s,
             'r5_action',%s)""",
            (
                execution_id,
                actor.organization_id,
                shop_id,
                task_id,
                plan_id,
                approval_id,
                f"r5-action:{request.draft_id}",
                facts_hash(
                    {
                        "operation_key": f"r5-action:{request.draft_id}",
                        "plan_hash": plan_hash,
                        "request_key": str(request.request_key),
                    }
                ),
                actor.principal_id,
                actor.identity_id,
                actor.auth_version,
                plan_hash,
                stamp,
                evidence_id,
            ),
        )
        db.execute(
            """INSERT INTO business.replenishment_items
            (id,organization_id,shop_id,task_id,execution_id,sku_key,stock_pool_key,
             quantity,status,source_snapshot_id,approved_plan_id,approved_by,
             created_at,updated_at,evidence_kind,r5_evidence_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'open',NULL,%s,%s,%s,%s,'r5_action',%s)""",
            (
                item_id,
                actor.organization_id,
                shop_id,
                task_id,
                execution_id,
                payload.item.sku_key,
                payload.item.stock_pool_key,
                payload.item.quantity,
                plan_id,
                actor.principal_id,
                stamp,
                stamp,
                evidence_id,
            ),
        )
        db.execute(
            """UPDATE business.executions SET status='completed',completed_at=%s,
            item_ids=%s WHERE id=%s""",
            (stamp, [item_id], execution_id),
        )
        db.execute(
            "UPDATE business.replenishment_plans SET status='executed' WHERE id=%s",
            (plan_id,),
        )
        db.execute(
            """UPDATE business.business_tasks SET state='completed',active_plan_id=%s,
            version=version+1,updated_at=%s WHERE id=%s""",
            (plan_id, stamp, task_id),
        )
        db.execute(
            """UPDATE business.r5_action_drafts SET status='confirmed',approval_ref=%s
            WHERE draft_id=%s AND status='draft'""",
            (approval_id, request.draft_id),
        )
        db.execute(
            """INSERT INTO business.r5_action_confirmations
            (draft_id,organization_id,shop_id,principal_id,request_key,request_hash,
             decision,expected_facts_hash,expected_version,reason,evidence_id,demo_tenant,
             created_at)
            VALUES (%s,%s,%s,%s,%s,%s,'confirm',%s,%s,%s,%s,%s,%s)""",
            (
                request.draft_id,
                actor.organization_id,
                shop_id,
                actor.principal_id,
                request.request_key,
                request_hash,
                request.expected_facts_hash,
                request.expected_version,
                request.reason,
                evidence_id,
                demo,
                stamp,
            ),
        )
        db.execute(
            """INSERT INTO business.audit_events
            (id,organization_id,task_id,actor_id,source,action,entity_type,entity_id,
             trace_id)
            VALUES (%s,%s,%s,%s,'r5_action','draft_confirmed','task',%s,%s)""",
            (
                uuid4(),
                actor.organization_id,
                task_id,
                actor.principal_id,
                str(task_id),
                uuid4(),
            ),
        )

    @staticmethod
    def _conversation(db: DB, actor: WebActor) -> UUID:
        proposed = uuid4()
        db.execute(
            """INSERT INTO business.conversations
            (id,organization_id,channel,chat_id,actor_id,topic_key)
            VALUES (%s,%s,'web',%s,%s,'r5-action') ON CONFLICT DO NOTHING""",
            (
                proposed,
                actor.organization_id,
                str(actor.principal_id),
                actor.principal_id,
            ),
        )
        row = db.execute(
            """SELECT id FROM business.conversations WHERE organization_id=%s
            AND channel='web' AND chat_id=%s AND actor_id=%s AND topic_key='r5-action'""",
            (actor.organization_id, str(actor.principal_id), actor.principal_id),
        ).fetchone()
        if row is None:
            raise dto.ActionRejected("SERVICE_UNAVAILABLE")
        return row["id"]  # type: ignore[no-any-return]

    def _conflict(
        self, error: errors.UniqueViolation, actor: WebActor, request: dto.ConfirmRequest
    ) -> dto.ConfirmReceipt:
        name = error.diag.constraint_name if error.diag is not None else None
        if name == "r5_action_confirmations_principal_id_request_key_key":
            replay = self._replay_by_key(actor, request)
            if replay is not None:
                return replay
            raise dto.ActionRejected("IDEMPOTENCY_CONFLICT") from None
        if name == "p3_one_open_pool":
            raise dto.ActionRejected("OPEN_ITEM_CONFLICT") from None
        if name in DRAFT_CONFLICTS:
            raise dto.ActionRejected("DRAFT_ALREADY_DECIDED") from None
        raise error

    def _replay_by_key(
        self, actor: WebActor, request: dto.ConfirmRequest
    ) -> dto.ConfirmReceipt | None:
        with connect(self.settings) as db:
            row = db.execute(
                RECEIPT_SQL + " WHERE c.principal_id=%s AND c.request_key=%s",
                (actor.principal_id, request.request_key),
            ).fetchone()
        if row is None:
            return None
        if (
            row["draft_id"] != request.draft_id
            or row["request_hash"] != dto.request_hash(request)
            or row["decision"] != request.decision
        ):
            raise dto.ActionRejected("IDEMPOTENCY_CONFLICT")
        return _receipt(row, duplicate=True)
