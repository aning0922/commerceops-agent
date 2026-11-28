"""R5 A4: action drafts/confirmations/evidence, R5 evidence path for M1 tables, and
Gate0 money precision plus r5 ledger invariants.

Existing M1 evidence kinds (p2_original / p3_observation) keep their NOT NULL, CHECK and
row semantics: every replaced trigger function keeps its original branches verbatim and
only gains an isolated r5_action branch. Downgrade is destructive-disabled like 0005/0007.
"""

from alembic import op

revision = "0027_r5_actions"
down_revision = "0026_r5_ledger"
branch_labels = None
depends_on = None

PRECISION = r"""
ALTER TABLE business.r5_settlement_rows
 ALTER COLUMN amount TYPE numeric(25,5);
"""

FUNCTIONS = r"""
CREATE FUNCTION business.r5_job_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,business AS $$
BEGIN
 IF TG_OP='DELETE' THEN
  RAISE EXCEPTION 'r5 import jobs are never deleted' USING ERRCODE='23514';
 END IF;
 IF NEW.id<>OLD.id OR NEW.organization_id<>OLD.organization_id
  OR NEW.shop_id<>OLD.shop_id OR NEW.preview_key<>OLD.preview_key
  OR NEW.kind<>OLD.kind OR NEW.file_digest<>OLD.file_digest
  OR NEW.job_digest<>OLD.job_digest OR NEW.canonical_preview<>OLD.canonical_preview
  OR NEW.row_count<>OLD.row_count OR NEW.issue_count<>OLD.issue_count
  OR NEW.created_at<>OLD.created_at OR NEW.expires_at<>OLD.expires_at
  OR NEW.committed_at IS DISTINCT FROM OLD.committed_at AND OLD.committed_at IS NOT NULL
 THEN
  RAISE EXCEPTION 'r5 import job identity is immutable' USING ERRCODE='23514';
 END IF;
 IF OLD.state='COMMITTED' OR NEW.state<>'COMMITTED' OR NEW.committed_at IS NULL THEN
  RAISE EXCEPTION 'r5 import job update may only commit once' USING ERRCODE='23514';
 END IF;
 RETURN NEW; END $$;

CREATE FUNCTION business.r5_no_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'r5 ledger rows and receipts are immutable' USING ERRCODE='23514';
END $$;

CREATE FUNCTION business.r5_receipt_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,business AS $$
DECLARE job record;
BEGIN
 SELECT * INTO job FROM business.r5_import_jobs WHERE id=NEW.job_id;
 IF job IS NULL OR job.shop_id<>NEW.shop_id OR job.organization_id<>NEW.organization_id
  OR job.file_digest<>NEW.file_digest OR job.job_digest<>NEW.payload_digest
  OR job.row_count<>NEW.row_count OR job.state NOT IN ('READY','COMMITTED') THEN
  RAISE EXCEPTION 'r5 receipt does not match its import job' USING ERRCODE='23514';
 END IF;
 RETURN NEW; END $$;

CREATE FUNCTION business.r5_settlement_guard() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,business AS $$
DECLARE job record;
BEGIN
 SELECT * INTO job FROM business.r5_import_jobs WHERE id=NEW.job_id;
 IF job IS NULL OR job.shop_id<>NEW.shop_id OR job.organization_id<>NEW.organization_id
  OR NEW.source_ref->>'kind' IS DISTINCT FROM 'imported_synthetic'
  OR NEW.source_ref->>'job_id' IS DISTINCT FROM NEW.job_id::text
  OR NEW.source_ref->>'file_digest' IS DISTINCT FROM job.file_digest
  OR (NEW.source_ref->>'row')::integer IS DISTINCT FROM NEW.row_number THEN
  RAISE EXCEPTION 'r5 settlement row source does not match its import job'
   USING ERRCODE='23514';
 END IF;
 IF (NEW.fee_code='sale' AND NOT (NEW.quantity>0 AND NEW.amount>0))
  OR (NEW.fee_code='refund' AND NOT (NEW.quantity<0 AND NEW.amount<0))
  OR (NEW.fee_code IN ('commission','fulfillment')
   AND NOT (NEW.quantity=0 AND NEW.amount<0)) THEN
  RAISE EXCEPTION 'r5 settlement row sign rules violated' USING ERRCODE='23514';
 END IF;
 RETURN NEW; END $$;

CREATE FUNCTION business.r5_receipt_commit_guard() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,business AS $$
DECLARE job record; total integer; foreign_rows integer;
BEGIN
 SELECT * INTO job FROM business.r5_import_jobs WHERE id=NEW.job_id;
 SELECT count(*) AS total,
  count(*) FILTER (WHERE r.organization_id<>NEW.organization_id
   OR r.shop_id<>NEW.shop_id) AS foreign_rows
  INTO total, foreign_rows
  FROM business.r5_settlement_rows r WHERE r.job_id=NEW.job_id;
 IF job IS NULL OR job.state<>'COMMITTED' OR total<>NEW.row_count
  OR foreign_rows<>0 THEN
  RAISE EXCEPTION 'r5 receipt row count or job state mismatch at commit'
   USING ERRCODE='23514';
 END IF;
 RETURN NEW; END $$;
"""

TRIGGERS = r"""
CREATE TRIGGER r5_job_write BEFORE UPDATE OR DELETE ON business.r5_import_jobs
 FOR EACH ROW EXECUTE FUNCTION business.r5_job_guard();
CREATE TRIGGER r5_receipt_write BEFORE UPDATE OR DELETE ON business.r5_import_receipts
 FOR EACH ROW EXECUTE FUNCTION business.r5_no_mutation();
CREATE TRIGGER r5_settlement_write BEFORE UPDATE OR DELETE ON business.r5_settlement_rows
 FOR EACH ROW EXECUTE FUNCTION business.r5_no_mutation();
CREATE TRIGGER r5_receipt_insert BEFORE INSERT ON business.r5_import_receipts
 FOR EACH ROW EXECUTE FUNCTION business.r5_receipt_guard();
CREATE TRIGGER r5_settlement_insert BEFORE INSERT ON business.r5_settlement_rows
 FOR EACH ROW EXECUTE FUNCTION business.r5_settlement_guard();
CREATE CONSTRAINT TRIGGER r5_receipt_commit AFTER INSERT ON business.r5_import_receipts
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION business.r5_receipt_commit_guard();
"""

R5_TABLES = r"""
CREATE TABLE business.r5_action_drafts (
 draft_id uuid PRIMARY KEY,
 organization_id uuid NOT NULL,
 shop_id uuid NOT NULL,
 principal_id uuid NOT NULL,
 kind text NOT NULL CHECK(kind='internal_task'),
 title text NOT NULL CHECK(length(title) BETWEEN 1 AND 200 AND title=btrim(title)),
 reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 1000 AND reason=btrim(reason)),
 facts_hash text NOT NULL CHECK(facts_hash ~ '^[a-f0-9]{64}$'),
 plan_version integer NOT NULL CHECK(plan_version>0),
 payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
 payload_digest text NOT NULL CHECK(payload_digest ~ '^[a-f0-9]{64}$'),
 source_refs jsonb NOT NULL CHECK(jsonb_typeof(source_refs)='array'
  AND jsonb_array_length(source_refs)<=20),
 demo_tenant boolean NOT NULL,
 status text NOT NULL DEFAULT 'draft'
  CHECK(status IN ('draft','confirmed','rejected','expired')),
 approval_ref uuid,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL,
 CHECK(expires_at>created_at),
 CHECK((status='confirmed')=(approval_ref IS NOT NULL)),
 FOREIGN KEY(organization_id,shop_id) REFERENCES business.shops(organization_id,id),
 FOREIGN KEY(organization_id,principal_id) REFERENCES business.principals(organization_id,id),
 FOREIGN KEY(approval_ref) REFERENCES business.approvals(id)
);
CREATE INDEX r5_action_drafts_shop
 ON business.r5_action_drafts(organization_id,shop_id,status,created_at);

CREATE TABLE business.r5_action_evidence (
 evidence_id uuid PRIMARY KEY,
 draft_id uuid NOT NULL UNIQUE,
 organization_id uuid NOT NULL,
 shop_id uuid NOT NULL,
 principal_id uuid NOT NULL,
 task_id uuid NOT NULL UNIQUE,
 plan_id uuid NOT NULL UNIQUE,
 approval_id uuid NOT NULL UNIQUE,
 facts_hash text NOT NULL CHECK(facts_hash ~ '^[a-f0-9]{64}$'),
 payload_digest text NOT NULL CHECK(payload_digest ~ '^[a-f0-9]{64}$'),
 plan_version integer NOT NULL CHECK(plan_version>0),
 source_refs jsonb NOT NULL CHECK(jsonb_typeof(source_refs)='array'
  AND jsonb_array_length(source_refs)<=20),
 demo_tenant boolean NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL,
 CHECK(expires_at>created_at),
 FOREIGN KEY(draft_id) REFERENCES business.r5_action_drafts(draft_id),
 FOREIGN KEY(organization_id,shop_id) REFERENCES business.shops(organization_id,id),
 FOREIGN KEY(organization_id,principal_id) REFERENCES business.principals(organization_id,id),
 FOREIGN KEY(organization_id,shop_id,task_id)
  REFERENCES business.business_tasks(organization_id,shop_id,id),
 FOREIGN KEY(organization_id,shop_id,task_id,plan_id)
  REFERENCES business.replenishment_plans(organization_id,shop_id,task_id,id),
 FOREIGN KEY(organization_id,shop_id,task_id,approval_id)
  REFERENCES business.approvals(organization_id,shop_id,task_id,id)
);

CREATE TABLE business.r5_action_confirmations (
 draft_id uuid PRIMARY KEY,
 organization_id uuid NOT NULL,
 shop_id uuid NOT NULL,
 principal_id uuid NOT NULL,
 request_key uuid NOT NULL,
 request_hash text NOT NULL CHECK(request_hash ~ '^[a-f0-9]{64}$'),
 decision text NOT NULL CHECK(decision IN ('confirm','reject')),
 expected_facts_hash text NOT NULL CHECK(expected_facts_hash ~ '^[a-f0-9]{64}$'),
 expected_version integer NOT NULL CHECK(expected_version>0),
 reason text CHECK(reason IS NULL OR (length(reason) BETWEEN 1 AND 1000
  AND reason=btrim(reason))),
 evidence_id uuid UNIQUE,
 demo_tenant boolean NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK((decision='confirm')=(evidence_id IS NOT NULL)),
 UNIQUE(principal_id,request_key),
 FOREIGN KEY(draft_id) REFERENCES business.r5_action_drafts(draft_id),
 FOREIGN KEY(organization_id,shop_id) REFERENCES business.shops(organization_id,id),
 FOREIGN KEY(organization_id,principal_id) REFERENCES business.principals(organization_id,id),
 FOREIGN KEY(evidence_id) REFERENCES business.r5_action_evidence(evidence_id)
);
"""

R5_M1_EXTENSION = r"""
ALTER TABLE business.replenishment_plans
 ADD COLUMN r5_draft_id uuid REFERENCES business.r5_action_drafts(draft_id),
 ALTER COLUMN report_id DROP NOT NULL,
 ALTER COLUMN snapshot_id DROP NOT NULL;
ALTER TABLE business.approvals
 ADD COLUMN r5_draft_id uuid REFERENCES business.r5_action_drafts(draft_id);
ALTER TABLE business.executions
 ADD COLUMN evidence_kind text NOT NULL DEFAULT 'p3_observation'
  CHECK(evidence_kind IN ('p3_observation','r5_action')),
 ADD COLUMN r5_evidence_id uuid REFERENCES business.r5_action_evidence(evidence_id),
 ALTER COLUMN revalidation_snapshot_id DROP NOT NULL;
ALTER TABLE business.executions ADD CONSTRAINT executions_evidence_binding CHECK(
 (evidence_kind='p3_observation' AND revalidation_snapshot_id IS NOT NULL
  AND r5_evidence_id IS NULL)
 OR (evidence_kind='r5_action' AND revalidation_snapshot_id IS NULL
  AND r5_evidence_id IS NOT NULL));
ALTER TABLE business.replenishment_items
 ADD COLUMN evidence_kind text NOT NULL DEFAULT 'p3_observation'
  CHECK(evidence_kind IN ('p3_observation','r5_action')),
 ADD COLUMN r5_evidence_id uuid REFERENCES business.r5_action_evidence(evidence_id),
 ALTER COLUMN source_snapshot_id DROP NOT NULL;
ALTER TABLE business.replenishment_items ADD CONSTRAINT items_evidence_binding CHECK(
 (evidence_kind='p3_observation' AND source_snapshot_id IS NOT NULL
  AND r5_evidence_id IS NULL)
 OR (evidence_kind='r5_action' AND source_snapshot_id IS NULL
  AND r5_evidence_id IS NOT NULL));
ALTER TABLE business.replenishment_plans DROP CONSTRAINT p3_evidence_exclusive;
ALTER TABLE business.replenishment_plans ADD CONSTRAINT p3_evidence_exclusive CHECK(
 (evidence_kind='p2_original' AND p2_report_id IS NOT NULL AND p2_snapshot_id IS NOT NULL
  AND p3_observation_id IS NULL AND version=1 AND r5_draft_id IS NULL)
 OR (evidence_kind='p3_observation' AND p2_report_id IS NULL AND p2_snapshot_id IS NULL
  AND p3_observation_id IS NOT NULL AND version>1 AND r5_draft_id IS NULL)
 OR (evidence_kind='r5_action' AND p2_report_id IS NULL AND p2_snapshot_id IS NULL
  AND p3_observation_id IS NULL AND version=1 AND r5_draft_id IS NOT NULL));
ALTER TABLE business.business_tasks DROP CONSTRAINT p3_active_plan_only;
ALTER TABLE business.business_tasks ADD CONSTRAINT p3_active_plan_only CHECK(
 active_plan_id IS NULL
 OR (kind='inventory_replenishment' AND workflow_version='p3-inventory-replenishment-v1')
 OR (kind='r5_action' AND workflow_version='r5-action-v1'));
"""

R5_FUNCTIONS = r"""
CREATE FUNCTION business.valid_r5_execution(ref uuid) RETURNS boolean
LANGUAGE sql STABLE AS $$ SELECT EXISTS(
 SELECT 1 FROM business.executions e
 JOIN business.replenishment_plans p ON p.id=e.plan_id AND p.evidence_kind='r5_action'
 JOIN business.approvals a ON a.id=e.approval_id AND a.plan_id=p.id
 JOIN business.r5_action_evidence v ON v.evidence_id=e.r5_evidence_id
  AND v.draft_id=p.r5_draft_id AND v.task_id=e.task_id AND v.plan_id=e.plan_id
  AND v.approval_id=e.approval_id
 WHERE e.id=ref AND e.evidence_kind='r5_action' AND e.status='completed'
 AND e.completed_at IS NOT NULL AND p.status IN ('current','executed')
 AND p.organization_id=e.organization_id AND p.shop_id=e.shop_id
 AND p.task_id=e.task_id AND p.version=e.plan_version AND p.plan_hash=e.plan_hash
 AND a.status='approved' AND a.decided_by=e.actor_id
 AND (a.decided_identity_id)=(e.identity_id) AND (a.decided_auth_version)=(e.auth_version)
 AND a.plan_version=p.version AND a.plan_hash=p.plan_hash
 AND a.consumed_at=e.completed_at AND e.completed_at<a.expires_at
 AND e.operation_key='r5-action:'||p.r5_draft_id::text
 AND jsonb_array_length(p.content->'items') BETWEEN 1 AND 20
 AND cardinality(e.item_ids)=jsonb_array_length(p.content->'items')
 AND e.item_ids=(SELECT array_agg(i.id ORDER BY i.id) FROM
  business.replenishment_items i WHERE i.execution_id=e.id)
 AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(p.content->'items') x WHERE NOT
  EXISTS(
  SELECT 1 FROM business.replenishment_items i WHERE i.execution_id=e.id
  AND i.organization_id=e.organization_id AND i.shop_id=e.shop_id
  AND i.task_id=e.task_id AND i.sku_key=x->>'sku_key'
  AND i.stock_pool_key=x->>'stock_pool_key'
  AND i.quantity=(x->>'quantity')::numeric AND i.approved_plan_id=p.id
  AND i.approved_by=a.decided_by))
) $$;

CREATE OR REPLACE FUNCTION business.bind_p3_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.mode='new_cycle' AND NEW.source_task_id=NEW.task_id
 AND NEW.source_report_id IS NULL AND NEW.snapshot_id IS NULL AND NEW.facts_hash IS NULL
 AND EXISTS(SELECT 1 FROM business.business_tasks t WHERE t.id=NEW.task_id
 AND t.organization_id=NEW.organization_id AND t.shop_id=NEW.shop_id
 AND t.kind='r5_action' AND t.workflow_version='r5-action-v1') THEN
  RETURN NEW;
 END IF;
 IF NOT EXISTS(SELECT 1 FROM business.business_tasks t JOIN business.business_tasks s
 ON s.id=NEW.source_task_id AND s.organization_id=t.organization_id AND s.shop_id=t.shop_id
 AND s.requester_id=t.requester_id WHERE t.id=NEW.task_id AND t.organization_id=NEW.organization_id
 AND t.shop_id=NEW.shop_id AND t.kind='inventory_replenishment'
 AND t.workflow_version='p3-inventory-replenishment-v1' AND s.kind='inventory_analysis_only'
 AND s.workflow_version='p203-inventory-analysis-v1') THEN
  RAISE EXCEPTION 'P3 source binding mismatch' USING ERRCODE='23514';
 END IF;
 IF NEW.source_report_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM business.analysis_reports r
 WHERE r.id=NEW.source_report_id AND r.task_id=NEW.source_task_id AND r.snapshot_id=NEW.snapshot_id
 AND r.organization_id=NEW.organization_id AND r.shop_id=NEW.shop_id
 AND r.facts_hash=NEW.facts_hash) THEN
  RAISE EXCEPTION 'P3 report binding mismatch' USING ERRCODE='23514';
 END IF;
 IF TG_OP='UPDATE' AND ((NEW.organization_id,NEW.shop_id,NEW.task_id,NEW.source_task_id,
 NEW.mode,NEW.parameters,NEW.config_version) IS DISTINCT FROM
 (OLD.organization_id,OLD.shop_id,OLD.task_id,OLD.source_task_id,OLD.mode,OLD.parameters,OLD.config_version)
 OR (OLD.source_report_id IS NOT NULL AND NEW IS DISTINCT FROM OLD)) THEN
  RAISE EXCEPTION 'P3 source is immutable once bound' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION business.p3_plan_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='INSERT' AND NEW.evidence_kind='p2_original' AND NEW.p2_report_id IS NULL
 AND NEW.p2_snapshot_id IS NULL AND NEW.p3_observation_id IS NULL THEN
 NEW.p2_report_id:=NEW.report_id; NEW.p2_snapshot_id:=NEW.snapshot_id; END IF;
 IF TG_OP='UPDATE' AND OLD.status<>'current' AND NEW.status<>OLD.status THEN
 RAISE EXCEPTION 'P3 plan terminal status is immutable' USING ERRCODE='23514'; END IF;
 IF TG_OP='UPDATE' AND (NEW.evidence_kind,NEW.p2_report_id,NEW.p2_snapshot_id,
 NEW.p3_observation_id,NEW.r5_draft_id)
 IS DISTINCT FROM (OLD.evidence_kind,OLD.p2_report_id,OLD.p2_snapshot_id,
 OLD.p3_observation_id,OLD.r5_draft_id) THEN
 RAISE EXCEPTION 'P3 evidence discriminator is immutable' USING ERRCODE='23514'; END IF;
 IF NOT EXISTS(SELECT 1 FROM business.p3_task_sources b WHERE b.task_id=NEW.task_id
 AND b.organization_id=NEW.organization_id AND b.shop_id=NEW.shop_id
 AND b.source_task_id=NEW.source_task_id AND (
 (NEW.evidence_kind='p2_original' AND NEW.report_id=b.source_report_id
 AND NEW.snapshot_id=b.snapshot_id AND NEW.facts_hash=b.facts_hash
 AND NEW.p2_report_id=NEW.report_id AND NEW.p2_snapshot_id=NEW.snapshot_id) OR
 (NEW.evidence_kind='p3_observation' AND EXISTS(SELECT 1 FROM business.p3_observations o
 WHERE o.id=NEW.p3_observation_id AND o.organization_id=NEW.organization_id AND
 o.shop_id=NEW.shop_id
 AND o.task_id=NEW.task_id AND o.source_task_id=NEW.source_task_id AND
 o.report_id=NEW.report_id
 AND o.id=NEW.snapshot_id AND o.facts_hash=NEW.facts_hash AND
 o.generation_plan_id=NEW.id
 AND o.generation_plan_version=NEW.version)) OR
 (NEW.evidence_kind='r5_action' AND NEW.r5_draft_id IS NOT NULL
 AND NEW.report_id IS NULL AND NEW.snapshot_id IS NULL
 AND b.mode='new_cycle' AND b.source_report_id IS NULL)))
 OR (NEW.content->'source'->>'source_task_id',NEW.content->'source'->>'report_id',
 NEW.content->'source'->>'snapshot_id',NEW.content->'source'->>'facts_hash') IS
 DISTINCT FROM
 (NEW.source_task_id::text,NEW.report_id::text,NEW.snapshot_id::text,NEW.facts_hash)
 THEN
 RAISE EXCEPTION 'P3 plan source must be its exact typed evidence' USING
 ERRCODE='23514'; END IF;
 RETURN NEW; END $$;

CREATE OR REPLACE FUNCTION business.p3_execution_seal() RETURNS trigger LANGUAGE plpgsql
AS $$
BEGIN
 IF NEW.status='completed' AND (OLD.status<>'completed' OR TG_OP='INSERT') THEN
 IF NEW.evidence_kind='r5_action' THEN
 IF NOT business.valid_r5_execution(NEW.id) THEN
 RAISE EXCEPTION 'R5 action execution seal requires its evidence chain' USING
 ERRCODE='23514'; END IF;
 ELSIF NOT business.valid_p3_execution(NEW.id) OR NOT business.lock_p3_permission(
 NEW.actor_id,NEW.organization_id,NEW.shop_id,NEW.identity_id,NEW.auth_version,
 'approver') THEN
 RAISE EXCEPTION 'P3 execution seal requires all items and current authority' USING
 ERRCODE='23514';
 END IF; END IF; RETURN NEW; END $$;

CREATE OR REPLACE FUNCTION business.p3_item_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='INSERT' THEN
 IF NEW.evidence_kind='r5_action' THEN
 IF NEW.status<>'open' OR NEW.source_snapshot_id IS NOT NULL OR NOT EXISTS(
 SELECT 1 FROM business.executions e
 JOIN business.replenishment_plans p ON p.id=e.plan_id
 JOIN business.approvals a ON a.id=e.approval_id
 CROSS JOIN LATERAL jsonb_array_elements(p.content->'items') x
 WHERE e.id=NEW.execution_id AND e.status='building' AND e.evidence_kind='r5_action'
 AND e.r5_evidence_id=NEW.r5_evidence_id AND e.task_id=NEW.task_id
 AND e.organization_id=NEW.organization_id AND e.shop_id=NEW.shop_id
 AND e.plan_id=NEW.approved_plan_id AND e.revalidation_snapshot_id IS NULL
 AND a.decided_by=NEW.approved_by AND x->>'sku_key'=NEW.sku_key
 AND (x->>'stock_pool_key')=(NEW.stock_pool_key) AND
 (x->>'quantity')::numeric=NEW.quantity) THEN
 RAISE EXCEPTION 'R5 item requires its exact transactional execution plan' USING
 ERRCODE='23514';
 END IF; RETURN NEW; END IF;
 IF NEW.status<>'open' OR NOT EXISTS(SELECT 1 FROM business.executions e
 JOIN business.replenishment_plans p ON p.id=e.plan_id
 JOIN business.approvals a ON a.id=e.approval_id
 CROSS JOIN LATERAL jsonb_array_elements(p.content->'items') x
 WHERE e.id=NEW.execution_id AND e.status='building' AND e.task_id=NEW.task_id
 AND e.organization_id=NEW.organization_id AND e.shop_id=NEW.shop_id
 AND e.revalidation_snapshot_id=NEW.source_snapshot_id AND
 e.plan_id=NEW.approved_plan_id
 AND a.decided_by=NEW.approved_by AND x->>'sku_key'=NEW.sku_key
 AND (x->>'stock_pool_key')=(NEW.stock_pool_key) AND
 (x->>'quantity')::numeric=NEW.quantity) THEN
 RAISE EXCEPTION 'P3 item requires its exact transactional execution plan' USING
 ERRCODE='23514';
 END IF; RETURN NEW; END IF;
 IF (NEW.id,NEW.organization_id,NEW.shop_id,NEW.task_id,NEW.execution_id,NEW.sku_key,
 NEW.stock_pool_key,NEW.quantity,NEW.source_snapshot_id,NEW.approved_plan_id,
 NEW.approved_by,
 NEW.created_at) IS DISTINCT FROM (OLD.id,OLD.organization_id,OLD.shop_id,OLD.task_id,
 OLD.execution_id,OLD.sku_key,OLD.stock_pool_key,OLD.quantity,OLD.source_snapshot_id,
 OLD.approved_plan_id,OLD.approved_by,OLD.created_at) OR
 (OLD.status<>'open' AND NEW IS DISTINCT FROM OLD) OR
 (NEW IS DISTINCT FROM OLD AND NOT (OLD.status='open' AND NEW.status IN ('completed',
 'closed')
 AND NEW.version=OLD.version+1 AND NEW.resolved_at=NEW.updated_at)) THEN
 RAISE EXCEPTION 'P3 item immutable identity or terminal state' USING
 ERRCODE='23514'; END IF;
 IF NEW.status<>OLD.status AND NOT business.lock_p3_permission(NEW.resolved_by,
 NEW.organization_id,NEW.shop_id,NEW.resolved_identity_id,NEW.resolved_auth_version,
 'approver') THEN
 RAISE EXCEPTION 'P3 item resolution requires current same-shop approver' USING
 ERRCODE='23514';
 END IF; RETURN NEW; END $$;

CREATE OR REPLACE FUNCTION business.p3_execution_committed() RETURNS trigger LANGUAGE
plpgsql AS $$
DECLARE e business.executions; BEGIN
 SELECT * INTO e FROM business.executions WHERE id=NEW.id;
 IF e.evidence_kind='r5_action' THEN
 IF NOT business.valid_r5_execution(e.id) OR NOT EXISTS(
 SELECT 1 FROM business.business_tasks t JOIN business.approvals a ON a.id=e.approval_id
 JOIN business.replenishment_plans p ON p.id=e.plan_id AND p.status='executed'
 WHERE t.id=e.task_id AND t.state='completed' AND t.active_plan_id=e.plan_id
 AND a.consumed_at=e.completed_at AND clock_timestamp()<a.expires_at) THEN
 RAISE EXCEPTION 'R5 action must commit execution/task/consume atomically' USING
 ERRCODE='23514';
 END IF; RETURN NULL; END IF;
 IF NOT business.valid_p3_execution(e.id) OR NOT EXISTS(
 SELECT 1 FROM business.business_tasks t JOIN business.approvals a ON a.id=e.approval_id
 JOIN business.replenishment_plans p ON p.id=e.plan_id AND p.status='executed'
 WHERE t.id=e.task_id AND t.state='completed' AND t.active_plan_id=e.plan_id
 AND a.consumed_at=e.completed_at AND clock_timestamp()<a.expires_at
 AND clock_timestamp()-(SELECT collected_at FROM business.p3_observations
 WHERE id=e.revalidation_snapshot_id)<=e.freshness_seconds*interval '1 second') OR
 NOT EXISTS(
 SELECT 1 FROM business.audit_events a WHERE a.task_id=e.task_id AND
 a.actor_id=e.actor_id
 AND a.action='execution_committed' AND a.entity_type='execution' AND
 a.entity_id=e.id::text)
 OR EXISTS(SELECT 1 FROM business.replenishment_items i WHERE i.execution_id=e.id AND
 NOT EXISTS(
 SELECT 1 FROM business.outbox o WHERE o.task_id=i.task_id AND o.aggregate_id=i.id
 AND o.aggregate_version=1 AND o.operation='item_projection' AND NOT
 o.sender_enabled)) THEN
 RAISE EXCEPTION
 'P3 T4 must commit execution/items/consume/task/audit/outbox atomically'
 USING ERRCODE='23514'; END IF; RETURN NULL; END $$;
"""

R5_GUARDS = r"""
CREATE FUNCTION business.r5_demo_tenant(org uuid) RETURNS boolean LANGUAGE sql STABLE
SECURITY DEFINER SET search_path=pg_catalog,business AS $$
 SELECT EXISTS(SELECT 1 FROM business.v4_demo_tenants WHERE organization_id=org)
$$;
REVOKE ALL ON FUNCTION business.r5_demo_tenant(uuid) FROM PUBLIC;

CREATE FUNCTION business.r5_draft_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN
  RAISE EXCEPTION 'r5 action drafts are never deleted' USING ERRCODE='23514';
 END IF;
 IF NEW.draft_id<>OLD.draft_id OR NEW.organization_id<>OLD.organization_id
  OR NEW.shop_id<>OLD.shop_id OR NEW.principal_id<>OLD.principal_id
  OR NEW.kind<>OLD.kind OR NEW.title<>OLD.title OR NEW.reason<>OLD.reason
  OR NEW.facts_hash<>OLD.facts_hash OR NEW.plan_version<>OLD.plan_version
  OR NEW.payload<>OLD.payload OR NEW.payload_digest<>OLD.payload_digest
  OR NEW.source_refs<>OLD.source_refs OR NEW.demo_tenant<>OLD.demo_tenant
  OR NEW.created_at<>OLD.created_at OR NEW.expires_at<>OLD.expires_at
  OR NEW.approval_ref IS DISTINCT FROM OLD.approval_ref
   AND (OLD.approval_ref IS NOT NULL OR NEW.status<>'confirmed') THEN
  RAISE EXCEPTION 'r5 action draft identity is immutable' USING ERRCODE='23514';
 END IF;
 IF OLD.status<>'draft' AND NEW.status<>OLD.status THEN
  RAISE EXCEPTION 'r5 action draft status is terminal' USING ERRCODE='23514';
 END IF;
 IF OLD.status='draft' AND NEW.status NOT IN ('draft','confirmed','rejected','expired') THEN
  RAISE EXCEPTION 'r5 action draft status transition invalid' USING ERRCODE='23514';
 END IF;
 RETURN NEW; END $$;
CREATE TRIGGER r5_draft_write BEFORE UPDATE OR DELETE ON business.r5_action_drafts
 FOR EACH ROW EXECUTE FUNCTION business.r5_draft_guard();
CREATE TRIGGER r5_draft_truncate BEFORE TRUNCATE ON business.r5_action_drafts
 FOR EACH STATEMENT EXECUTE FUNCTION business.r5_no_mutation();
CREATE TRIGGER r5_evidence_write BEFORE UPDATE OR DELETE ON business.r5_action_evidence
 FOR EACH ROW EXECUTE FUNCTION business.r5_no_mutation();
CREATE TRIGGER r5_evidence_truncate BEFORE TRUNCATE ON business.r5_action_evidence
 FOR EACH STATEMENT EXECUTE FUNCTION business.r5_no_mutation();
CREATE TRIGGER r5_confirmation_write BEFORE UPDATE OR DELETE
 ON business.r5_action_confirmations
 FOR EACH ROW EXECUTE FUNCTION business.r5_no_mutation();
CREATE TRIGGER r5_confirmation_truncate BEFORE TRUNCATE
 ON business.r5_action_confirmations
 FOR EACH STATEMENT EXECUTE FUNCTION business.r5_no_mutation();
DO $$ BEGIN IF to_regrole('commerceops_app') IS NOT NULL THEN
 GRANT SELECT,INSERT ON business.r5_action_drafts TO commerceops_app;
 GRANT UPDATE(status,approval_ref) ON business.r5_action_drafts TO commerceops_app;
 GRANT SELECT,INSERT ON business.r5_action_evidence TO commerceops_app;
 GRANT SELECT,INSERT ON business.r5_action_confirmations TO commerceops_app;
 GRANT EXECUTE ON FUNCTION business.r5_demo_tenant(uuid) TO commerceops_app;
END IF; END $$;
"""


def upgrade() -> None:
    op.execute(PRECISION)
    op.execute(FUNCTIONS)
    op.execute(TRIGGERS)
    op.execute(R5_TABLES)
    op.execute(R5_M1_EXTENSION)
    op.execute(R5_FUNCTIONS)
    op.execute(R5_GUARDS)


def downgrade() -> None:
    raise RuntimeError("destructive downgrade disabled; restore verified backup")
