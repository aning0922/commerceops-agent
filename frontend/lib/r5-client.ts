/** Strict client for the A4 `/api/v5/r5` boundary. Every rendered value is parsed here from the
 *  real API; invalid responses are rejected instead of being half-rendered. */

import type {
  R5AgentTurn,R5AgentTurnInput,R5ConfirmInput,R5Context,R5CreateDraftInput,R5Draft,
  R5DraftSourceRef,R5Lookup,R5Receipt,R5ReconciliationInput,R5ReconciliationReport,
} from './r5-types';
import {isReconciliationReport,reconciliationQuery} from './r5-reconciliation.mjs';

export type R5FailureOutcome='rejected'|'unknown';

export class R5ApiError extends Error{
  status:number;
  code:string;
  traceId:string|null;
  outcome:R5FailureOutcome;
  constructor(status:number,code:string,traceId:string|null,outcome:R5FailureOutcome){
    super(code);
    this.name='R5ApiError';
    this.status=status;
    this.code=code;
    this.traceId=traceId;
    this.outcome=outcome;
  }
}

const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const DIGEST=/^[a-f0-9]{64}$/;
const ISO=/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;
const STATUSES:readonly string[]=['draft','confirmed','rejected','expired'];
// Kept local (not imported) so this module stays importable by `node --test` type stripping.
const SOURCE_KINDS:readonly string[]=['profit','inventory','orders','report','ledger','internal'];
const AGENT_SCHEMA='r5-agent-v1';
const AGENT_STATUSES:readonly string[]=[
  'complete','clarify','unsupported','insufficient_evidence','invalid_response',
  'source_incomplete','access_denied','budget_exceeded','timeout','tool_denied',
];
const AGENT_MODES:readonly string[]=['offline_stub','actual_provider'];
const AGENT_TOOL_NAMES:readonly string[]=[
  'commerce.read_products','commerce.read_orders','commerce.read_inventory','reports.read','r5.read_profit',
];
const AGENT_DOMAINS:readonly string[]=['profit','orders','inventory','catalog','reports'];
const STOP_REASON=/^[A-Za-z0-9_.:-]{1,128}$/;
const AGENT_KEYS:readonly string[]=[
  'schema_version','server_time','trace_id','status','run_id','model_calls','tool_calls',
  'scanned_rows','evidence_mode','traces','claims','evidence_refs','budget','stop_reason',
  'observer_error',
];
const TRACE_KEYS:readonly string[]=['tool_call_id','name','args_hash','domain','based_on','result_ref'];
const CLAIM_KEYS:readonly string[]=['kind','refs'];
const BUDGET_KEYS:readonly string[]=['model_calls_limit','tool_calls_limit','elapsed_ms'];

function obj(value:unknown):value is Record<string,unknown>{
  return typeof value==='object'&&value!==null&&!Array.isArray(value);
}
function uuid(value:unknown):value is string{return typeof value==='string'&&UUID.test(value);}
function digest(value:unknown):value is string{return typeof value==='string'&&DIGEST.test(value);}
function iso(value:unknown):value is string{return typeof value==='string'&&ISO.test(value);}
function int(value:unknown,min:number,max:number):value is number{
  return typeof value==='number'&&Number.isInteger(value)&&value>=min&&value<=max;
}
function text(value:unknown,min:number,max:number):value is string{
  return typeof value==='string'&&value.length>=min&&value.length<=max;
}

function shop(value:unknown):value is {shop_id:string;role:string;timezone:string;currency:string}{
  return obj(value)&&uuid(value.shop_id)&&text(value.role,1,32)&&text(value.timezone,1,64)&&text(value.currency,1,8);
}

function sourceRef(value:unknown):value is R5DraftSourceRef{
  return obj(value)&&typeof value.kind==='string'&&SOURCE_KINDS.includes(value.kind)&&text(value.ref,1,300);
}

function draft(value:unknown):value is R5Draft{
  if(!obj(value)||!obj(value.payload)||!obj(value.payload.item)) return false;
  const item=value.payload.item;
  return uuid(value.draft_id)&&uuid(value.organization_id)&&uuid(value.shop_id)&&uuid(value.principal_id)&&
    value.kind==='internal_task'&&text(value.title,1,200)&&text(value.reason,1,1000)&&
    digest(value.facts_hash)&&int(value.plan_version,1,Number.MAX_SAFE_INTEGER)&&
    value.payload.schema_version==='r5-action-draft-v1'&&text(item.sku_key,1,97)&&
    text(item.stock_pool_key,1,256)&&int(item.quantity,1,100000)&&
    digest(value.payload_digest)&&Array.isArray(value.source_refs)&&value.source_refs.every(sourceRef)&&
    typeof value.demo_tenant==='boolean'&&typeof value.status==='string'&&STATUSES.includes(value.status)&&
    (value.approval_ref===null||uuid(value.approval_ref))&&iso(value.created_at)&&iso(value.expires_at);
}

function receipt(value:unknown):value is R5Receipt{
  if(!obj(value)) return false;
  const links=[value.task_id,value.approval_id,value.execution_id,value.item_id];
  const all=links.every(uuid),none=links.every(link=>link===null);
  return uuid(value.request_key)&&uuid(value.draft_id)&&
    (value.decision==='confirm'||value.decision==='reject')&&
    (value.decision==='confirm'?all:none)&&typeof value.duplicate==='boolean'&&iso(value.committed_at);
}

function envelope(value:unknown,schema:string='r5-action-v1'):value is Record<string,unknown>&{trace_id:string;server_time:string|null}{
  return obj(value)&&value.schema_version===schema&&uuid(value.trace_id)&&
    (value.server_time===null||iso(value.server_time));
}

function exactKeys(value:Record<string,unknown>,names:readonly string[]):boolean{
  const keys=Object.keys(value);
  return keys.length===names.length&&names.every(name=>Object.hasOwn(value,name));
}

function agentTrace(value:unknown):boolean{
  if(!obj(value)||!exactKeys(value,TRACE_KEYS)) return false;
  return text(value.tool_call_id,1,128)&&typeof value.name==='string'&&
    AGENT_TOOL_NAMES.includes(value.name)&&digest(value.args_hash)&&
    typeof value.domain==='string'&&AGENT_DOMAINS.includes(value.domain)&&
    Array.isArray(value.based_on)&&value.based_on.length<=4&&
    value.based_on.every(key=>text(key,1,128))&&text(value.result_ref,1,128);
}

function agentClaim(value:unknown):boolean{
  if(!obj(value)||!exactKeys(value,CLAIM_KEYS)) return false;
  const refs=value.refs;
  if(value.kind!=='fact'&&value.kind!=='compare') return false;
  return Array.isArray(refs)&&refs.length===(value.kind==='fact'?1:2)&&
    refs.every(key=>text(key,1,128));
}

/** Full-field strict view of the M-04 response: unknown/missing keys fail closed. */
function agentTurn(value:unknown):value is R5AgentTurn{
  if(!obj(value)||!exactKeys(value,AGENT_KEYS)||value.schema_version!==AGENT_SCHEMA) return false;
  if(!iso(value.server_time)||!uuid(value.trace_id)||!uuid(value.run_id)) return false;
  if(typeof value.status!=='string'||!AGENT_STATUSES.includes(value.status)) return false;
  if(!int(value.model_calls,0,3)||!int(value.tool_calls,0,4)||
    !int(value.scanned_rows,0,Number.MAX_SAFE_INTEGER)) return false;
  if(typeof value.evidence_mode!=='string'||!AGENT_MODES.includes(value.evidence_mode)) return false;
  if(!Array.isArray(value.traces)||value.traces.length>4||!value.traces.every(agentTrace)) return false;
  if(!Array.isArray(value.claims)||value.claims.length>100||!value.claims.every(agentClaim)) return false;
  if(!Array.isArray(value.evidence_refs)||value.evidence_refs.length>100||
    !value.evidence_refs.every(ref=>text(ref,1,128))) return false;
  if(!obj(value.budget)||!exactKeys(value.budget,BUDGET_KEYS)||
    !int(value.budget.model_calls_limit,0,3)||!int(value.budget.tool_calls_limit,0,4)||
    !int(value.budget.elapsed_ms,0,Number.MAX_SAFE_INTEGER)) return false;
  if(value.stop_reason!==null&&!(typeof value.stop_reason==='string'&&STOP_REASON.test(value.stop_reason)))
    return false;
  if(value.observer_error!==null&&!text(value.observer_error,1,128)) return false;
  return true;
}

/** The endpoint's single "not configured" signal; never implies a produced result. */
export function modelNotEnabled(error:unknown):boolean{
  return error instanceof R5ApiError&&error.status===503&&error.code==='MODEL_NOT_ENABLED';
}

function failureCode(value:unknown):string|null{
  if(!obj(value)||!obj(value.error)||!text(value.error.code,1,64)) return null;
  return value.error.code;
}

export class R5Client{
  readonly #origin:string|null;
  constructor(origin:string|null){this.#origin=origin;}

  #url(path:string):string{
    if(!this.#origin) throw new R5ApiError(0,'SERVICE_UNAVAILABLE',null,'rejected');
    return `${this.#origin}/api/v5/r5${path}`;
  }

  async #send(path:string,init:RequestInit,write:boolean,signal?:AbortSignal|null,
    schema:string='r5-action-v1'):Promise<Record<string,unknown>&{trace_id:string;server_time:string|null}>{
    const url=this.#url(path);
    const deadline=AbortSignal.timeout(15000);
    let response:Response;
    try{
      response=await fetch(url,{
        ...init,credentials:'include',cache:'no-store',
        signal:signal?AbortSignal.any([signal,deadline]):deadline,
      });
    }catch{
      throw new R5ApiError(0,write?'NETWORK_UNKNOWN':'NETWORK_REJECTED',null,write?'unknown':'rejected');
    }
    let body:unknown;
    try{
      if(!/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type')??'')) throw new Error('CONTENT_TYPE');
      body=await response.json();
    }catch{
      const unknown=write&&(response.ok||response.status>=500);
      throw new R5ApiError(response.status,unknown?'SERVICE_UNAVAILABLE':'INVALID_RESPONSE',null,unknown?'unknown':'rejected');
    }
    const code=failureCode(body);
    if(!response.ok){
      const trace=obj(body)&&uuid(body.trace_id)?body.trace_id:null;
      const unknown=write&&(response.status>=500||code==='SERVICE_UNAVAILABLE');
      throw new R5ApiError(response.status,code??'INVALID_RESPONSE',trace,unknown?'unknown':'rejected');
    }
    if(!envelope(body,schema)) throw new R5ApiError(response.status,'INVALID_RESPONSE',null,write?'unknown':'rejected');
    return body;
  }

  /** Read-only Agent turn. POST carries the CSRF token but produces no business write, so every
   *  failure is a rejected outcome: nothing was committed and a manual retry is safe. */
  async agentTurn(input:R5AgentTurnInput,csrf:string,signal?:AbortSignal|null):Promise<{turn:R5AgentTurn;trace_id:string}>{
    const body=await this.#send('/agent/turns',{
      method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify(input),
    },false,signal,AGENT_SCHEMA);
    if(!agentTurn(body)) throw new R5ApiError(200,'INVALID_RESPONSE',body.trace_id,'rejected');
    return {turn:body,trace_id:body.trace_id};
  }

  async context(signal?:AbortSignal|null):Promise<R5Context&{server_time:string|null;trace_id:string}>{
    const body=await this.#send('/actions/context',{method:'GET'},false,signal);
    const principal=body.principal,shops=body.shops;
    if(body.identity_mode!=='session'||!obj(principal)||!uuid(principal.principal_id)||
      !uuid(principal.organization_id)||!int(principal.auth_version,0,Number.MAX_SAFE_INTEGER)||
      !Array.isArray(shops)||!shops.every(shop))
      throw new R5ApiError(200,'INVALID_RESPONSE',body.trace_id,'rejected');
    return {
      principal:{principal_id:principal.principal_id,organization_id:principal.organization_id,auth_version:principal.auth_version},
      shops:shops.map(item=>({shop_id:item.shop_id,role:item.role,timezone:item.timezone,currency:item.currency})),
      server_time:body.server_time as string|null,
      trace_id:body.trace_id,
    };
  }

  async createDraft(input:R5CreateDraftInput,csrf:string,signal?:AbortSignal|null):Promise<{draft:R5Draft;trace_id:string}>{
    const body=await this.#send('/actions/drafts',{
      method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify(input),
    },true,signal);
    if(!draft(body.draft)) throw new R5ApiError(200,'INVALID_RESPONSE',body.trace_id,'unknown');
    return {draft:body.draft,trace_id:body.trace_id};
  }

  async draft(draftId:string,signal?:AbortSignal|null):Promise<{draft:R5Draft;trace_id:string}>{
    const body=await this.#send(`/actions/drafts/${encodeURIComponent(draftId)}`,{method:'GET'},false,signal);
    if(!draft(body.draft)||body.draft.draft_id!==draftId) throw new R5ApiError(200,'INVALID_RESPONSE',body.trace_id,'rejected');
    return {draft:body.draft,trace_id:body.trace_id};
  }

  async confirm(draftId:string,input:R5ConfirmInput,csrf:string,signal?:AbortSignal|null):Promise<{receipt:R5Receipt;trace_id:string}>{
    const body=await this.#send(`/actions/drafts/${encodeURIComponent(draftId)}/confirm`,{
      method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify(input),
    },true,signal);
    if(!receipt(body.receipt)||body.receipt.request_key!==input.request_key||body.receipt.draft_id!==draftId)
      throw new R5ApiError(200,'INVALID_RESPONSE',body.trace_id,'unknown');
    return {receipt:body.receipt,trace_id:body.trace_id};
  }

  async lookup(requestKey:string,signal?:AbortSignal|null):Promise<{lookup:R5Lookup;trace_id:string}>{
    const body=await this.#send(`/actions/confirmations/${encodeURIComponent(requestKey)}`,{method:'GET'},false,signal);
    const status=body.status;
    if(status!=='UNKNOWN'&&status!=='CONFIRMED'&&status!=='REJECTED')
      throw new R5ApiError(200,'INVALID_RESPONSE',body.trace_id,'rejected');
    if(status==='UNKNOWN'?body.receipt!==null:!receipt(body.receipt)||body.receipt.request_key!==requestKey)
      throw new R5ApiError(200,'INVALID_RESPONSE',body.trace_id,'rejected');
    return {lookup:{status,receipt:status==='UNKNOWN'?null:body.receipt as R5Receipt},trace_id:body.trace_id};
  }

  /** Read-only reconciliation of committed imports; every failure is a rejected outcome. */
  async reconciliation(input:R5ReconciliationInput,signal?:AbortSignal|null):
    Promise<{report:R5ReconciliationReport;server_time:string|null;trace_id:string}>{
    const body=await this.#send(`/ledger/reconciliation?${reconciliationQuery(input)}`,
      {method:'GET'},false,signal);
    if(!isReconciliationReport(body.reconciliation))
      throw new R5ApiError(200,'INVALID_RESPONSE',body.trace_id,'rejected');
    return {
      report:body.reconciliation as R5ReconciliationReport,
      server_time:body.server_time as string|null,
      trace_id:body.trace_id,
    };
  }
}
