/** Strict client for the A4 `/api/v5/r5` boundary. Every rendered value is parsed here from the
 *  real API; invalid responses are rejected instead of being half-rendered. */

import type {R5ConfirmInput,R5Context,R5CreateDraftInput,R5Draft,R5DraftSourceRef,R5Lookup,R5Receipt} from './r5-types';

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
    value.payload.schema_version==='r5-action-draft-v1'&&text(item.sku_key,1,96)&&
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

function envelope(value:unknown):value is Record<string,unknown>&{trace_id:string;server_time:string|null}{
  return obj(value)&&value.schema_version==='r5-action-v1'&&uuid(value.trace_id)&&
    (value.server_time===null||iso(value.server_time));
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

  async #send(path:string,init:RequestInit,write:boolean,signal?:AbortSignal|null):Promise<Record<string,unknown>&{trace_id:string;server_time:string|null}>{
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
    if(!envelope(body)) throw new R5ApiError(response.status,'INVALID_RESPONSE',null,write?'unknown':'rejected');
    return body;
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
}
