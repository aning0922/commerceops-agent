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
