"""R5 A6a: sku cost and freight batch imports on the existing preview/confirm pipeline.

Additive only: 0026/0027 history is untouched. New import kinds reuse the job, receipt
and receipt-commit invariants; every new ledger row is immutable and source-bound to its
import job. `version`/`supersedes_job_id` reserve the append-only historical-correction
path for A6b without a second migration.
"""

from alembic import op

revision = "0028_r5_cost_freight_recon"
down_revision = "0027_r5_actions"
branch_labels = None
depends_on = None

KINDS = r"""
ALTER TABLE business.r5_import_jobs
 DROP CONSTRAINT IF EXISTS r5_import_jobs_kind_check;
ALTER TABLE business.r5_import_jobs
 ADD CONSTRAINT r5_import_jobs_kind_check
 CHECK (kind IN ('settlement_transactions','sku_cost','freight_batch'));
"""

SKU_COSTS = r"""
CREATE TABLE business.r5_sku_costs (
 job_id uuid NOT NULL,
 row_number integer NOT NULL CHECK (row_number BETWEEN 2 AND 501),
 organization_id uuid NOT NULL,
 shop_id uuid NOT NULL,
 sku text NOT NULL CHECK (sku ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'),
 sku_key text NOT NULL
  CHECK (sku_key ~ '^[a-z0-9][a-z0-9-]{0,31}/[a-z0-9][a-z0-9_.-]{0,63}$'),
 unit_cost numeric(25,5) NOT NULL CHECK (unit_cost >= 0),
 currency text NOT NULL CHECK (currency IN ('TWD','CNY')),
 provenance text NOT NULL CHECK (provenance IN ('imported','reference','manual')),
 basis text NOT NULL CHECK (basis IN ('imported_synthetic','reference_rate','manual')),
 cost_key text NOT NULL CHECK (
  length(cost_key) BETWEEN 1 AND 300
  AND cost_key = sku_key || '|' || basis || '|'
   || coalesce(to_char(effective_from,'YYYY-MM-DD'),'') || '|'
   || coalesce(to_char(effective_to,'YYYY-MM-DD'),'')),
 effective_from date,
 effective_to date,
 version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
 supersedes_job_id uuid,
 source_ref jsonb NOT NULL CHECK (jsonb_typeof(source_ref) = 'object'),
 PRIMARY KEY (job_id, row_number),
 CONSTRAINT r5_sku_costs_shop_cost_key UNIQUE (shop_id, cost_key, version),
 CONSTRAINT r5_sku_costs_job_fk FOREIGN KEY (job_id, shop_id)
  REFERENCES business.r5_import_jobs(id, shop_id),
 CONSTRAINT r5_sku_costs_org_fk
  FOREIGN KEY (organization_id) REFERENCES business.organizations(id),
 CONSTRAINT r5_sku_costs_supersedes_fk
  FOREIGN KEY (supersedes_job_id) REFERENCES business.r5_import_jobs(id),
 CHECK (basis = CASE provenance
  WHEN 'imported' THEN 'imported_synthetic'
  WHEN 'reference' THEN 'reference_rate'
  ELSE 'manual' END),
 CHECK ((effective_from IS NULL) = (effective_to IS NULL)),
 CHECK (effective_from IS NULL OR effective_from <= effective_to),
 CHECK ((basis = 'reference_rate') = (effective_from IS NOT NULL)),
 CHECK ((version = 1) = (supersedes_job_id IS NULL))
);
CREATE INDEX r5_sku_costs_shop_sku ON business.r5_sku_costs(shop_id, sku_key);

CREATE TABLE business.r5_freight_lines (
 job_id uuid NOT NULL,
 row_number integer NOT NULL CHECK (row_number BETWEEN 2 AND 501),
 organization_id uuid NOT NULL,
 shop_id uuid NOT NULL,
 shipment_id text NOT NULL CHECK (shipment_id ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'),
 sku text NOT NULL CHECK (sku ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'),
 sku_key text NOT NULL
  CHECK (sku_key ~ '^[a-z0-9][a-z0-9-]{0,31}/[a-z0-9][a-z0-9_.-]{0,63}$'),
 quantity integer NOT NULL CHECK (quantity BETWEEN 1 AND 100000),
 weight_kg numeric(25,5) NOT NULL CHECK (weight_kg >= 0),
 volume_m3 numeric(25,5) NOT NULL CHECK (volume_m3 >= 0),
 goods_value numeric(25,5) NOT NULL CHECK (goods_value >= 0),
 freight_total numeric(25,5) NOT NULL CHECK (freight_total >= 0),
 currency text NOT NULL CHECK (currency IN ('TWD','CNY')),
 allocation_basis text NOT NULL
  CHECK (allocation_basis IN ('quantity','billed_weight','billed_volume','value')),
 provenance text NOT NULL CHECK (provenance IN ('imported','manual')),
 occurred_at timestamptz NOT NULL,
 freight_key text NOT NULL CHECK (
  length(freight_key) BETWEEN 1 AND 200
  AND freight_key = shipment_id || '|' || sku_key),
 version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
 supersedes_job_id uuid,
 source_ref jsonb NOT NULL CHECK (jsonb_typeof(source_ref) = 'object'),
 PRIMARY KEY (job_id, row_number),
 CONSTRAINT r5_freight_lines_shop_line_key UNIQUE (shop_id, freight_key, version),
 CONSTRAINT r5_freight_lines_job_fk FOREIGN KEY (job_id, shop_id)
  REFERENCES business.r5_import_jobs(id, shop_id),
 CONSTRAINT r5_freight_lines_org_fk
  FOREIGN KEY (organization_id) REFERENCES business.organizations(id),
 CONSTRAINT r5_freight_lines_supersedes_fk
  FOREIGN KEY (supersedes_job_id) REFERENCES business.r5_import_jobs(id),
 CHECK ((version = 1) = (supersedes_job_id IS NULL))
);
CREATE INDEX r5_freight_lines_shop_shipment
 ON business.r5_freight_lines(shop_id, shipment_id);
"""

FUNCTIONS = r"""
CREATE FUNCTION business.r5_cost_guard() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,business AS $$
DECLARE job record;
BEGIN
 IF TG_OP IN ('UPDATE','DELETE') THEN
  RAISE EXCEPTION 'r5 sku cost rows are immutable' USING ERRCODE='23514';
 END IF;
 SELECT * INTO job FROM business.r5_import_jobs WHERE id=NEW.job_id;
 IF job IS NULL OR job.kind<>'sku_cost' OR job.shop_id<>NEW.shop_id
  OR job.organization_id<>NEW.organization_id
  OR NEW.source_ref->>'kind' IS DISTINCT FROM NEW.basis
  OR NEW.source_ref->>'job_id' IS DISTINCT FROM NEW.job_id::text
  OR NEW.source_ref->>'file_digest' IS DISTINCT FROM job.file_digest
  OR (NEW.source_ref->>'row')::integer IS DISTINCT FROM NEW.row_number
 THEN
  RAISE EXCEPTION 'r5 sku cost source does not match its import job'
   USING ERRCODE='23514';
 END IF;
 IF NEW.provenance='reference' AND (
  NEW.source_ref->>'reference_id' IS NULL OR NEW.source_ref->>'source_url' IS NULL
  OR NEW.source_ref->>'retrieved_at' IS NULL
  OR NEW.source_ref->>'policy_version' IS NULL) THEN
  RAISE EXCEPTION 'r5 reference cost requires its reference fields'
   USING ERRCODE='23514';
 END IF;
 IF NEW.provenance='manual' AND (
  NEW.source_ref->>'reference_id' IS NULL
  OR NEW.source_ref->>'retrieved_at' IS NULL) THEN
  RAISE EXCEPTION 'r5 manual cost requires its entry reference'
   USING ERRCODE='23514';
 END IF;
 RETURN NEW; END $$;

CREATE FUNCTION business.r5_freight_guard() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,business AS $$
DECLARE job record;
BEGIN
 IF TG_OP IN ('UPDATE','DELETE') THEN
  RAISE EXCEPTION 'r5 freight rows are immutable' USING ERRCODE='23514';
 END IF;
 SELECT * INTO job FROM business.r5_import_jobs WHERE id=NEW.job_id;
 IF job IS NULL OR job.kind<>'freight_batch' OR job.shop_id<>NEW.shop_id
  OR job.organization_id<>NEW.organization_id
  OR NEW.source_ref->>'kind' IS DISTINCT FROM
   (CASE NEW.provenance WHEN 'imported' THEN 'imported_synthetic' ELSE 'manual' END)
  OR NEW.source_ref->>'job_id' IS DISTINCT FROM NEW.job_id::text
  OR NEW.source_ref->>'file_digest' IS DISTINCT FROM job.file_digest
  OR (NEW.source_ref->>'row')::integer IS DISTINCT FROM NEW.row_number
 THEN
  RAISE EXCEPTION 'r5 freight source does not match its import job'
   USING ERRCODE='23514';
 END IF;
 IF NEW.provenance='manual' AND (
  NEW.source_ref->>'reference_id' IS NULL
  OR NEW.source_ref->>'retrieved_at' IS NULL) THEN
  RAISE EXCEPTION 'r5 manual freight requires its entry reference'
   USING ERRCODE='23514';
 END IF;
 RETURN NEW; END $$;

CREATE FUNCTION business.r5_freight_batch_commit_guard() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,business AS $$
DECLARE job record; conflicts integer;
BEGIN
 SELECT * INTO job FROM business.r5_import_jobs WHERE id=NEW.job_id;
 IF job IS NULL OR job.kind IS DISTINCT FROM 'freight_batch' THEN RETURN NEW; END IF;
 SELECT count(*) INTO conflicts FROM (
  SELECT n.shipment_id FROM business.r5_freight_lines n
  JOIN business.r5_freight_lines o ON o.shop_id=n.shop_id
   AND o.shipment_id=n.shipment_id AND o.job_id<>n.job_id
  WHERE n.job_id=NEW.job_id AND
   (o.currency,o.freight_total,o.allocation_basis,o.occurred_at)
   IS DISTINCT FROM (n.currency,n.freight_total,n.allocation_basis,n.occurred_at)
  UNION
  SELECT shipment_id FROM business.r5_freight_lines WHERE job_id=NEW.job_id
  GROUP BY shipment_id
  HAVING count(DISTINCT (currency,freight_total,allocation_basis,occurred_at))>1
 ) x;
 IF conflicts>0 THEN
  RAISE EXCEPTION 'r5 freight batch shipment fields must agree' USING ERRCODE='23514';
 END IF;
 RETURN NEW; END $$;

CREATE OR REPLACE FUNCTION business.r5_receipt_commit_guard() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,business AS $$
DECLARE job record; total integer; foreign_rows integer;
BEGIN
 SELECT * INTO job FROM business.r5_import_jobs WHERE id=NEW.job_id;
 IF job.kind='sku_cost' THEN
  SELECT count(*) AS total,
   count(*) FILTER (WHERE r.organization_id<>NEW.organization_id
    OR r.shop_id<>NEW.shop_id) AS foreign_rows
   INTO total, foreign_rows
   FROM business.r5_sku_costs r WHERE r.job_id=NEW.job_id;
 ELSIF job.kind='freight_batch' THEN
  SELECT count(*) AS total,
   count(*) FILTER (WHERE r.organization_id<>NEW.organization_id
    OR r.shop_id<>NEW.shop_id) AS foreign_rows
   INTO total, foreign_rows
   FROM business.r5_freight_lines r WHERE r.job_id=NEW.job_id;
 ELSE
  SELECT count(*) AS total,
   count(*) FILTER (WHERE r.organization_id<>NEW.organization_id
    OR r.shop_id<>NEW.shop_id) AS foreign_rows
   INTO total, foreign_rows
   FROM business.r5_settlement_rows r WHERE r.job_id=NEW.job_id;
 END IF;
 IF job IS NULL OR job.state<>'COMMITTED' OR total<>NEW.row_count
  OR foreign_rows<>0 THEN
  RAISE EXCEPTION 'r5 receipt row count or job state mismatch at commit'
   USING ERRCODE='23514';
 END IF;
 RETURN NEW; END $$;
"""

TRIGGERS = r"""
CREATE TRIGGER r5_cost_write BEFORE INSERT OR UPDATE OR DELETE
 ON business.r5_sku_costs
 FOR EACH ROW EXECUTE FUNCTION business.r5_cost_guard();
CREATE TRIGGER r5_freight_write BEFORE INSERT OR UPDATE OR DELETE
 ON business.r5_freight_lines
 FOR EACH ROW EXECUTE FUNCTION business.r5_freight_guard();
CREATE CONSTRAINT TRIGGER r5_freight_batch_commit AFTER INSERT
 ON business.r5_import_receipts
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION business.r5_freight_batch_commit_guard();
"""

GRANTS = r"""
REVOKE ALL ON business.r5_sku_costs, business.r5_freight_lines FROM PUBLIC;
DO $$ BEGIN IF to_regrole('commerceops_app') IS NOT NULL THEN
 GRANT SELECT, INSERT ON business.r5_sku_costs, business.r5_freight_lines
  TO commerceops_app;
END IF; END $$;
"""

DOWN = r"""
DROP TRIGGER IF EXISTS r5_freight_batch_commit ON business.r5_import_receipts;
DROP TABLE business.r5_freight_lines;
DROP TABLE business.r5_sku_costs;
DROP FUNCTION business.r5_freight_batch_commit_guard();
DROP FUNCTION business.r5_freight_guard();
DROP FUNCTION business.r5_cost_guard();
"""


def upgrade() -> None:
    op.execute(KINDS)
    op.execute(SKU_COSTS)
    op.execute(FUNCTIONS)
    op.execute(TRIGGERS)
    op.execute(GRANTS)


def downgrade() -> None:
    raise RuntimeError("destructive downgrade disabled; restore verified backup")
