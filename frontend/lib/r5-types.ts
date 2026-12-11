/** R5 A5 wire types. Shapes mirror A4 (`entrypoints/r5_http.py` + `application/r5/actions.py`);
 *  everything here is parsed from the real API by `r5-client.ts`, never derived locally. */

export type R5Principal={principal_id:string;organization_id:string;auth_version:number};

export type R5ShopGrant={shop_id:string;role:string;timezone:string;currency:string};

export type R5Context={principal:R5Principal;shops:R5ShopGrant[]};

export type R5SourceKind='profit'|'inventory'|'orders'|'report'|'ledger'|'internal';
export const R5_SOURCE_KINDS:readonly R5SourceKind[]=['profit','inventory','orders','report','ledger','internal'];

export type R5DraftStatus='draft'|'confirmed'|'rejected'|'expired';
export type R5Decision='confirm'|'reject';

export type R5DraftItem={sku_key:string;stock_pool_key:string;quantity:number};
export type R5DraftSourceRef={kind:R5SourceKind;ref:string};

export type R5Draft={
  draft_id:string;
  organization_id:string;
  shop_id:string;
  principal_id:string;
  kind:'internal_task';
  title:string;
  reason:string;
  facts_hash:string;
  plan_version:number;
  payload:{schema_version:'r5-action-draft-v1';item:R5DraftItem};
  payload_digest:string;
  source_refs:R5DraftSourceRef[];
  demo_tenant:boolean;
  status:R5DraftStatus;
  approval_ref:string|null;
  created_at:string;
  expires_at:string;
};

export type R5Receipt={
  request_key:string;
  draft_id:string;
  decision:R5Decision;
  task_id:string|null;
  approval_id:string|null;
  execution_id:string|null;
  item_id:string|null;
  duplicate:boolean;
  committed_at:string;
};

export type R5LookupStatus='UNKNOWN'|'CONFIRMED'|'REJECTED';
export type R5Lookup={status:R5LookupStatus;receipt:R5Receipt|null};

export type R5CreateDraftInput={
  schema_version:'r5-action-draft-v1';
  shop_id:string;
  title:string;
  reason:string;
  facts_hash:string;
  plan_version:number;
  payload:{schema_version:'r5-action-draft-v1';item:R5DraftItem};
  source_refs:R5DraftSourceRef[];
};

export type R5ConfirmInput={
  schema_version:'r5-action-draft-v1';
  draft_id:string;
  request_key:string;
  expected_facts_hash:string;
  expected_version:number;
  decision:R5Decision;
  reason?:string;
};

/** Minimal existing M3 web session (same principal/grants the V4 identity model uses). */
export type R5SessionInfo={
  principal_id:string;
  organization_id:string;
  auth_version:number;
  csrf_token:string;
  absolute_expires_at:string;
  idle_expires_at:string;
};

/** Form state is request input only; it never renders the business card. */
export type R5DraftForm={
  title:string;
  reason:string;
  sku_key:string;
  stock_pool_key:string;
  quantity:string;
  facts_hash:string;
  plan_version:string;
  source_kind:R5SourceKind;
  source_ref:string;
};

export const R5_EMPTY_FORM:R5DraftForm={
  title:'',
  reason:'',
  sku_key:'',
  stock_pool_key:'',
  quantity:'12',
  facts_hash:'',
  plan_version:'1',
  source_kind:'profit',
  source_ref:'',
};

/** M-04 `POST /api/v5/r5/agent/turns` wire types (`application/r5/agent/http_contracts.py`);
 *  every rendered field is parsed from the strict response, never derived locally. */

export type R5AgentStatus=
  'complete'|'clarify'|'unsupported'|'insufficient_evidence'|'invalid_response'|
  'source_incomplete'|'access_denied'|'budget_exceeded'|'timeout'|'tool_denied';
export const R5_AGENT_STATUSES:readonly R5AgentStatus[]=[
  'complete','clarify','unsupported','insufficient_evidence','invalid_response',
  'source_incomplete','access_denied','budget_exceeded','timeout','tool_denied',
];

export type R5AgentEvidenceMode='offline_stub'|'actual_provider';
export type R5AgentToolName=
  'commerce.read_products'|'commerce.read_orders'|'commerce.read_inventory'|
  'reports.read'|'r5.read_profit';
export type R5AgentDomain='profit'|'orders'|'inventory'|'catalog'|'reports';

export type R5AgentTrace={
  tool_call_id:string;
  name:R5AgentToolName;
  args_hash:string;
  domain:R5AgentDomain;
  based_on:string[];
  result_ref:string;
};

export type R5AgentClaim={kind:'fact'|'compare';refs:string[]};

export type R5AgentBudget={model_calls_limit:number;tool_calls_limit:number;elapsed_ms:number};

export type R5AgentTurn={
  schema_version:'r5-agent-v1';
  server_time:string;
  trace_id:string;
  status:R5AgentStatus;
  run_id:string;
  model_calls:number;
  tool_calls:number;
  scanned_rows:number;
  evidence_mode:R5AgentEvidenceMode;
  traces:R5AgentTrace[];
  claims:R5AgentClaim[];
  evidence_refs:string[];
  budget:R5AgentBudget;
  stop_reason:string|null;
  observer_error:string|null;
};

/** Request input only; `shop_key` is the deployment's `external_shop_key` and is re-checked by
 *  the server against the session's shop grants. */
export type R5AgentTurnInput={
  shop_key:string;
  question:string;
  period_from:string;
  period_to:string;
  skus?:string[];
};

export type R5AgentForm={
  shop_key:string;
  question:string;
  period_from:string;
  period_to:string;
  skus:string;
};

export const R5_EMPTY_AGENT_FORM:R5AgentForm={
  shop_key:'',
  question:'',
  period_from:'',
  period_to:'',
  skus:'',
};

/** Last failed Agent request as rendered: server status/code/trace only, never a result. */
export type R5AgentFailure={code:string;status:number;traceId:string|null};

/** A6c read-only reconciliation: mirrors the backend ReconciliationReport fields the page renders. */
export type R5ReconciliationState='COMPLETE'|'PARTIAL'|'UNKNOWN';
export type R5ReconciliationComponent='net_sales'|'marketplace_fees'|'cogs'|'inbound_freight';
export type R5ReconciliationInput={shop_key:string;period_from:string;period_to:string};
export type R5ReconciliationForm=R5ReconciliationInput;
export const R5_EMPTY_RECONCILIATION_FORM:R5ReconciliationForm={
  shop_key:'',
  period_from:'',
  period_to:'',
};
export type R5ReconciliationSource={
  component:R5ReconciliationComponent;
  amount:string;
  basis:string;
  locator:string;
};
export type R5ReconciliationRow={
  sku_key:string;
  state:R5ReconciliationState;
  net_sales:string|null;
  marketplace_fees:string|null;
  cogs:string|null;
  inbound_freight:string|null;
  contribution:string|null;
  sources:R5ReconciliationSource[];
  unexplained:string[];
};
export type R5ReconciliationUnallocated={
  shipment_id:string;
  mode:'quantity'|'billed_weight'|'billed_volume'|'value';
  reason:'ALLOCATION_DENOMINATOR';
  sku_keys:string[];
  amount:string;
  currency:string;
  occurred_at:string;
  locator:string;
};
export type R5ReconciliationContribution={
  net_sales:string|null;
  cogs:string|null;
  marketplace_fees:string|null;
  inbound_freight_allocated:string|null;
  contribution:string|null;
  known_subtotal:string;
  completeness:'COMPLETE'|'PARTIAL';
  unknown_components:string[];
};
export type R5ReconciliationReport={
  shop_key:string;
  period_from:string;
  period_to:string;
  currency:string;
  state:R5ReconciliationState;
  rows:R5ReconciliationRow[];
  unallocated:R5ReconciliationUnallocated[];
  unexplained:string[];
  contribution:R5ReconciliationContribution;
  rules_version:string;
};
export type R5ReconciliationFailure={code:string;status:number;traceId:string|null};
