"""R5 A-min ledger: import jobs, receipts and settlement rows. No business rule in SQL."""

from alembic import op

revision = "0026_r5_ledger"
down_revision = "0025_v41_catalog_operations"
branch_labels = None
depends_on = None

DDL = r"""
CREATE TABLE business.r5_import_jobs (
 id uuid PRIMARY KEY,
 organization_id uuid NOT NULL,
 shop_id uuid NOT NULL,
 preview_key uuid NOT NULL,
 kind text NOT NULL DEFAULT 'settlement_transactions'
  CHECK (kind IN ('settlement_transactions')),
 file_digest text NOT NULL CHECK (file_digest ~ '^[a-f0-9]{64}$'),
 job_digest text NOT NULL CHECK (job_digest ~ '^[a-f0-9]{64}$'),
 state text NOT NULL CHECK (state IN ('READY','INVALID','COMMITTED','SUPERSEDED')),
 row_count integer NOT NULL CHECK (row_count BETWEEN 0 AND 500),
 issue_count integer NOT NULL CHECK (issue_count >= 0),
 canonical_preview text NOT NULL CHECK (octet_length(canonical_preview) <= 1048576),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL,
 committed_at timestamptz,
 CONSTRAINT r5_import_jobs_shop_preview_key UNIQUE (shop_id, preview_key),
 CONSTRAINT r5_import_jobs_shop_identity UNIQUE (id, shop_id),
 CONSTRAINT r5_import_jobs_shop_fk FOREIGN KEY (shop_id) REFERENCES business.shops(id),
 CONSTRAINT r5_import_jobs_org_fk
  FOREIGN KEY (organization_id) REFERENCES business.organizations(id),
 CHECK (jsonb_typeof(canonical_preview::jsonb) = 'object'),
 CHECK (expires_at > created_at),
 CHECK ((state = 'COMMITTED') = (committed_at IS NOT NULL))
);
CREATE UNIQUE INDEX r5_import_jobs_committed_file
 ON business.r5_import_jobs(shop_id, file_digest) WHERE state = 'COMMITTED';

CREATE TABLE business.r5_import_receipts (
 id uuid PRIMARY KEY,
 job_id uuid NOT NULL,
 organization_id uuid NOT NULL,
 shop_id uuid NOT NULL,
 request_key uuid NOT NULL,
 file_digest text NOT NULL CHECK (file_digest ~ '^[a-f0-9]{64}$'),
 payload_digest text NOT NULL CHECK (payload_digest ~ '^[a-f0-9]{64}$'),
 row_count integer NOT NULL CHECK (row_count BETWEEN 1 AND 500),
 committed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT r5_import_receipts_job_key UNIQUE (job_id),
 CONSTRAINT r5_import_receipts_shop_request_key UNIQUE (shop_id, request_key),
 CONSTRAINT r5_import_receipts_job_fk FOREIGN KEY (job_id, shop_id)
  REFERENCES business.r5_import_jobs(id, shop_id),
 CONSTRAINT r5_import_receipts_org_fk
  FOREIGN KEY (organization_id) REFERENCES business.organizations(id)
);

CREATE TABLE business.r5_settlement_rows (
 job_id uuid NOT NULL,
 row_number integer NOT NULL CHECK (row_number BETWEEN 2 AND 501),
 organization_id uuid NOT NULL,
 shop_id uuid NOT NULL,
 transaction_id text NOT NULL CHECK (transaction_id ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'),
 sku text NOT NULL CHECK (sku ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'),
 sku_key text NOT NULL
  CHECK (sku_key ~ '^[a-z0-9][a-z0-9-]{0,31}/[a-z0-9][a-z0-9_.-]{0,63}$'),
 fee_code text NOT NULL
  CHECK (fee_code IN ('sale','refund','commission','fulfillment')),
 quantity integer NOT NULL CHECK (quantity BETWEEN -100000 AND 100000),
 amount numeric(24,5) NOT NULL,
 currency text NOT NULL CHECK (currency IN ('TWD','CNY')),
 occurred_at timestamptz NOT NULL,
 source_ref jsonb NOT NULL CHECK (jsonb_typeof(source_ref) = 'object'),
 PRIMARY KEY (job_id, row_number),
 CONSTRAINT r5_settlement_rows_shop_ledger_key
  UNIQUE (shop_id, transaction_id, fee_code),
 CONSTRAINT r5_settlement_rows_job_fk FOREIGN KEY (job_id, shop_id)
  REFERENCES business.r5_import_jobs(id, shop_id),
 CONSTRAINT r5_settlement_rows_org_fk
  FOREIGN KEY (organization_id) REFERENCES business.organizations(id)
);
CREATE INDEX r5_settlement_rows_shop_fee ON business.r5_settlement_rows(shop_id, fee_code);

REVOKE ALL ON business.r5_import_jobs, business.r5_import_receipts,
 business.r5_settlement_rows FROM PUBLIC;
DO $$ BEGIN IF to_regrole('commerceops_app') IS NOT NULL THEN
 GRANT SELECT, INSERT ON business.r5_import_jobs, business.r5_import_receipts,
  business.r5_settlement_rows TO commerceops_app;
 GRANT UPDATE(state, committed_at) ON business.r5_import_jobs TO commerceops_app;
END IF; END $$;
"""

DOWN = r"""
DROP TABLE business.r5_settlement_rows;
DROP TABLE business.r5_import_receipts;
DROP TABLE business.r5_import_jobs;
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute(DOWN)
