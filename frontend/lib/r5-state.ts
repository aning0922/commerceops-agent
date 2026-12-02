/** Pure R5 A5 decision logic: fixed messages, identity fingerprints, cleanup triggers,
 *  request-form validation. No I/O, no clock, no derivation of business state. */

import type {R5AgentForm,R5AgentTurnInput,R5Context,R5CreateDraftInput,R5Draft,R5DraftForm,R5Principal,R5ShopGrant} from './r5-types';

const MESSAGES:Readonly<Record<string,string>>={
  SESSION_INVALID:'会话无效，请重新登录',
  ACCESS_DENIED:'当前身份无此操作权限',
  ORIGIN_DENIED:'请求来源不允许',
  CSRF_INVALID:'请求校验失败，请刷新后重试',
  RESOURCE_NOT_FOUND:'无法访问该资源',
  DRAFT_EXPIRED:'草稿已过期，请重新创建',
  DRAFT_ALREADY_DECIDED:'草稿已被裁决，请重新读取',
  DRAFT_TAMPERED:'草稿校验失败，已停止',
  VERSION_CONFLICT:'草稿版本已变化，请重新读取',
  STALE_SOURCE:'来源事实已变化，请重新读取',
  IDEMPOTENCY_CONFLICT:'请求键与原操作不一致',
  CONCURRENT_CONFLICT:'服务冲突，请核对原操作',
  OPEN_ITEM_CONFLICT:'该库存池已有未关闭的内部任务',
  INVALID_REQUEST:'请求内容不符合合同',
  SERVICE_UNAVAILABLE:'服务暂不可用，请核实原请求',
  MODEL_NOT_ENABLED:'模型未启用，本次未生成结果',
  INVALID_RESPONSE:'服务响应无法验证',
  NETWORK_UNKNOWN:'网络异常，提交结果未知',
  NETWORK_REJECTED:'网络异常，未完成请求',
  LOGIN_REJECTED:'账号或密码不正确',
  LOGIN_LIMITED:'尝试过多，请稍后再试',
  LOGIN_UNAVAILABLE:'登录服务暂不可用',
};

export function errorMessage(code:string):string{
  return Object.hasOwn(MESSAGES,code)?MESSAGES[code]:'请求未能完成';
}

export function identityKey(principal:R5Principal|null|undefined):string|null{
  if(!principal) return null;
  return `${principal.principal_id}|${principal.organization_id}|${principal.auth_version}`;
}

/** Compare two principals including auth_version; used to discard late responses after a
 *  session expiry, revocation or re-login. */
export function samePrincipal(a:R5Principal|null|undefined,b:R5Principal|null|undefined):boolean{
  return !!a&&!!b&&identityKey(a)===identityKey(b);
}

export type R5ScopeSnapshot={principal:R5Principal;shop:string};
export type R5ScopeNow={principal:R5Principal|null;shop:string|null;context:R5Context|null};

/** A confirm/readback result may repaint the UI only while the session principal (including
 *  auth_version), the selected shop and that shop's operator grant are all unchanged. */
export function stillCurrentInScope(snapshot:R5ScopeSnapshot|null|undefined,current:R5ScopeNow):boolean{
  return !!snapshot&&!!current.principal&&current.shop===snapshot.shop&&
    samePrincipal(snapshot.principal,current.principal)&&hasOperator(current.context,snapshot.shop);
}

export function operatorShops(context:R5Context|null):R5ShopGrant[]{
  return context?context.shops.filter(shop=>shop.role==='operator'):[];
}

export function hasOperator(context:R5Context|null,shop:string|null|undefined):boolean{
  return !!context&&typeof shop==='string'&&context.shops.some(item=>item.shop_id===shop&&item.role==='operator');
}

/** A draft may be decided only when it still belongs to the current identity, shop and live status.
 *  The server re-checks all of this; this gate only keeps stale UI from submitting. */
export function draftReadyForDecision(draft:R5Draft|null,context:R5Context|null):boolean{
  if(!draft||!context) return false;
  const principal=context.principal;
  return draft.status==='draft'&&draft.principal_id===principal.principal_id&&
    draft.organization_id===principal.organization_id&&hasOperator(context,draft.shop_id);
}

export type ScopeChange='identity'|'shop'|null;

/** Context/focus revalidation outcome: identity change clears everything, lost shop grant
 *  clears the draft bound to that shop. */
export function scopeChange(previous:R5Context|null,next:R5Context|null,selectedShop:string|null):ScopeChange{
  if(previous&&next&&identityKey(previous.principal)!==identityKey(next.principal)) return 'identity';
  if(selectedShop&&(!next||!hasOperator(next,selectedShop))) return 'shop';
  return null;
}

export type FormIssue={field:keyof R5DraftForm;message:string};

const SKU=/^[a-z0-9][a-z0-9-]{0,31}\/[a-z0-9][a-z0-9_.-]{0,63}$/;
const DIGEST=/^[a-f0-9]{64}$/;

export function validateDraftForm(form:R5DraftForm):FormIssue|null{
  if(!form.title.trim()||form.title!==form.title.trim()||form.title.length>200)
    return {field:'title',message:'标题需为 1–200 字且首尾无空格'};
  if(!form.reason.trim()||form.reason!==form.reason.trim()||form.reason.length>1000)
    return {field:'reason',message:'理由需为 1–1000 字且首尾无空格'};
  if(!SKU.test(form.sku_key)) return {field:'sku_key',message:'SKU 键需形如 shop/sku（小写字母、数字、-_.）'};
  if(!form.stock_pool_key.trim()||form.stock_pool_key!==form.stock_pool_key.trim()||form.stock_pool_key.length>256)
    return {field:'stock_pool_key',message:'库存池键需为 1–256 字且首尾无空格'};
  if(!/^\d{1,6}$/.test(form.quantity)||Number(form.quantity)<1||Number(form.quantity)>100000)
    return {field:'quantity',message:'数量需为 1–100000 的整数'};
  if(!DIGEST.test(form.facts_hash)) return {field:'facts_hash',message:'事实摘要需为 64 位小写十六进制'};
  if(!/^\d{1,9}$/.test(form.plan_version)||Number(form.plan_version)<1)
    return {field:'plan_version',message:'计划版本需为 ≥1 的整数'};
  if(!form.source_ref.trim()||form.source_ref!==form.source_ref.trim()||form.source_ref.length>300)
    return {field:'source_ref',message:'来源引用需为 1–300 字且首尾无空格'};
  return null;
}

export function draftBodyFromForm(form:R5DraftForm,shopId:string):R5CreateDraftInput{
  return {
    schema_version:'r5-action-draft-v1',
    shop_id:shopId,
    title:form.title,
    reason:form.reason,
    facts_hash:form.facts_hash,
    plan_version:Number(form.plan_version),
    payload:{schema_version:'r5-action-draft-v1',item:{sku_key:form.sku_key,stock_pool_key:form.stock_pool_key,quantity:Number(form.quantity)}},
    source_refs:[{kind:form.source_kind,ref:form.source_ref}],
  };
}

/** Agent turn request input (`POST /api/v5/r5/agent/turns`); server re-validates everything. */
export type AgentFormIssue={field:keyof R5AgentForm;message:string};

const SHOP_KEY=/^[a-z0-9][a-z0-9-]{0,31}$/;
const TURN_SKU=/^[a-z0-9][a-z0-9-]{0,31}(?:\/[a-z0-9][a-z0-9._-]{0,63}){1,7}$/;
const DATE=/^\d{4}-\d{2}-\d{2}$/;

function calendarDate(value:string):boolean{
  if(!DATE.test(value)) return false;
  const parsed=new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime())&&parsed.toISOString().slice(0,10)===value;
}

function splitSkus(value:string):string[]{
  return value.split(/[\s,]+/).filter(item=>item.length>0);
}

export function validateAgentForm(form:R5AgentForm):AgentFormIssue|null{
  if(!SHOP_KEY.test(form.shop_key))
    return {field:'shop_key',message:'店铺键需为 1–32 位小写字母、数字或 -'};
  if(!form.question.trim()||form.question!==form.question.trim()||form.question.length>2000)
    return {field:'question',message:'问题需为 1–2000 字且首尾无空格'};
  if(!calendarDate(form.period_from)||!calendarDate(form.period_to))
    return {field:'period_from',message:'期间需为有效日期（YYYY-MM-DD）'};
  if(form.period_from>form.period_to)
    return {field:'period_to',message:'期间止不得早于期间起'};
  const skus=splitSkus(form.skus);
  if(skus.length>20) return {field:'skus',message:'SKU 列表最多 20 个'};
  if(!skus.every(sku=>TURN_SKU.test(sku)))
    return {field:'skus',message:'SKU 需形如 shop/sku（小写字母、数字、-_.），以逗号或空白分隔'};
  if(new Set(skus).size!==skus.length) return {field:'skus',message:'SKU 列表不得重复'};
  return null;
}

export function agentTurnBodyFromForm(form:R5AgentForm):R5AgentTurnInput{
  const skus=splitSkus(form.skus);
  return {
    shop_key:form.shop_key,
    question:form.question,
    period_from:form.period_from,
    period_to:form.period_to,
    ...(skus.length>0?{skus}:{}),
  };
}
