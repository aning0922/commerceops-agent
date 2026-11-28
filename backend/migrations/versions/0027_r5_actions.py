"""R5 A4 Gate0: amount precision widened to the DTO 20-digit bound; r5 row invariants.

Triggers mirror the 0025 guard pattern: the runtime role may INSERT self-consistent rows
through the application, but direct writes must still satisfy job/receipt/row invariants.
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

DOWN = r"""
DROP TRIGGER IF EXISTS r5_receipt_commit ON business.r5_import_receipts;
DROP TRIGGER IF EXISTS r5_settlement_insert ON business.r5_settlement_rows;
DROP TRIGGER IF EXISTS r5_receipt_insert ON business.r5_import_receipts;
DROP TRIGGER IF EXISTS r5_settlement_write ON business.r5_settlement_rows;
DROP TRIGGER IF EXISTS r5_receipt_write ON business.r5_import_receipts;
DROP TRIGGER IF EXISTS r5_job_write ON business.r5_import_jobs;
DROP FUNCTION IF EXISTS business.r5_receipt_commit_guard();
DROP FUNCTION IF EXISTS business.r5_settlement_guard();
DROP FUNCTION IF EXISTS business.r5_receipt_guard();
DROP FUNCTION IF EXISTS business.r5_no_mutation();
DROP FUNCTION IF EXISTS business.r5_job_guard();
ALTER TABLE business.r5_settlement_rows
 ALTER COLUMN amount TYPE numeric(24,5);
"""


def upgrade() -> None:
    op.execute(PRECISION)
    op.execute(FUNCTIONS)
    op.execute(TRIGGERS)


def downgrade() -> None:
    op.execute(DOWN)
