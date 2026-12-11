/** A6c: strict, read-only validator and formatters for `/ledger/reconciliation`.
 *  The page renders only what this module accepts; amounts stay strings and `null`
 *  is surfaced as UNKNOWN, never coerced to 0. */

const STATES=['COMPLETE','PARTIAL','UNKNOWN'];
const COMPONENTS=['net_sales','marketplace_fees','cogs','inbound_freight'];
const AMOUNT=/^-?(0|[1-9][0-9]{0,19})(\.[0-9]{0,5}[1-9])?$/;
const LOCATOR=/^(revenue|fee|cogs|cost|freight|allocated|unallocated):[A-Za-z0-9_.:/-]{1,190}$/;
const SHOP_KEY=/^[a-z0-9][a-z0-9-]{0,31}$/;
const SKU_KEY=/^[a-z0-9][a-z0-9-]{0,31}\/[a-z0-9][a-z0-9_.-]{0,63}$/;
const DATE=/^\d{4}-\d{2}-\d{2}$/;
const BASIS=/^[a-z_]{1,32}$/;

export const R5_RECONCILIATION_LIMITS=Object.freeze({
  rows:500,unallocated:100,unexplained:500,sources:1000,rowUnexplained:100,
});

const REPORT_KEYS=['shop_key','period_from','period_to','currency','state','rows','unallocated',
  'unexplained','contribution','rules_version'];
const ROW_KEYS=['sku_key','state','net_sales','marketplace_fees','cogs','inbound_freight',
  'contribution','sources','unexplained'];
const SOURCE_KEYS=['component','amount','basis','locator'];
const UNALLOCATED_KEYS=['shipment_id','mode','reason','sku_keys','amount','currency',
  'occurred_at','locator'];
const CONTRIBUTION_KEYS=['shop_key','period_from','period_to','currency','net_sales','cogs',
  'marketplace_fees','inbound_freight_allocated','advertising_allocated','out_of_scope_components',
  'contribution','known_subtotal','completeness','unknown_components','cost_basis_refs',
  'provenance_summary','conflicts','rules_version'];
const MODES=['quantity','billed_weight','billed_volume','value'];

function obj(value){
  return typeof value==='object'&&value!==null&&!Array.isArray(value);
}
function exactKeys(value,keys){
  const actual=Object.keys(value);
  return actual.length===keys.length&&keys.every(key=>Object.hasOwn(value,key));
}
function text(value,min,max){
  return typeof value==='string'&&value.length>=min&&value.length<=max;
}
function amount(value){
  return typeof value==='string'&&AMOUNT.test(value);
}
function nullableAmount(value){
  return value===null||amount(value);
}
function locator(value){
  return typeof value==='string'&&LOCATOR.test(value);
}
function locatorList(value,max){
  return Array.isArray(value)&&value.length<=max&&value.every(locator);
}

function source(value){
  return obj(value)&&exactKeys(value,SOURCE_KEYS)&&COMPONENTS.includes(value.component)&&
    amount(value.amount)&&typeof value.basis==='string'&&BASIS.test(value.basis)&&
    locator(value.locator);
}

function row(value){
  if(!obj(value)||!exactKeys(value,ROW_KEYS)) return false;
  if(typeof value.sku_key!=='string'||!SKU_KEY.test(value.sku_key)) return false;
  if(!STATES.includes(value.state)) return false;
  if(!nullableAmount(value.net_sales)||!nullableAmount(value.marketplace_fees)||
    !nullableAmount(value.cogs)||!nullableAmount(value.inbound_freight)||
    !nullableAmount(value.contribution)) return false;
  if(!Array.isArray(value.sources)||value.sources.length>R5_RECONCILIATION_LIMITS.sources||
    !value.sources.every(source)) return false;
  const seen=new Set();
  for(const entry of value.sources){
    if(seen.has(entry.locator)) return false;
    seen.add(entry.locator);
  }
  return locatorList(value.unexplained,R5_RECONCILIATION_LIMITS.rowUnexplained);
}

function unallocated(value){
  if(!obj(value)||!exactKeys(value,UNALLOCATED_KEYS)) return false;
  if(!text(value.shipment_id,1,64)||!MODES.includes(value.mode)||
    value.reason!=='ALLOCATION_DENOMINATOR') return false;
  if(!Array.isArray(value.sku_keys)||value.sku_keys.length<1||value.sku_keys.length>100) return false;
  const seen=new Set(value.sku_keys);
  if(seen.size!==value.sku_keys.length||!value.sku_keys.every(sku=>typeof sku==='string'&&SKU_KEY.test(sku))) return false;
  return amount(value.amount)&&['TWD','CNY'].includes(value.currency)&&
    text(value.occurred_at,1,64)&&value.locator===`unallocated:${value.shipment_id}`;
}

function contribution(value){
  if(!obj(value)||!exactKeys(value,CONTRIBUTION_KEYS)) return false;
  if(!nullableAmount(value.net_sales)||!nullableAmount(value.cogs)||
    !nullableAmount(value.marketplace_fees)||!nullableAmount(value.inbound_freight_allocated)||
    !nullableAmount(value.contribution)||!amount(value.known_subtotal)) return false;
  if(value.advertising_allocated!==null) return false;
  if(!Array.isArray(value.out_of_scope_components)||value.out_of_scope_components.length!==1||
    value.out_of_scope_components[0]!=='advertising') return false;
  if(value.completeness!=='COMPLETE'&&value.completeness!=='PARTIAL') return false;
  if(!Array.isArray(value.unknown_components)||value.unknown_components.length>500||
    !value.unknown_components.every(item=>text(item,1,128))) return false;
  if(!Array.isArray(value.cost_basis_refs)||value.cost_basis_refs.length>1000) return false;
  if(!Array.isArray(value.provenance_summary)||value.provenance_summary.length>8) return false;
  if(!Array.isArray(value.conflicts)||value.conflicts.length>500) return false;
  return value.rules_version==='r5-rules-1';
}

/** Full report guard; unknown keys, bad amounts or out-of-range lists fail closed. */
export function isReconciliationReport(value){
  if(!obj(value)||!exactKeys(value,REPORT_KEYS)) return false;
  if(!SHOP_KEY.test(value.shop_key)||!DATE.test(value.period_from)||!DATE.test(value.period_to)) return false;
  if(!['TWD','CNY'].includes(value.currency)||!STATES.includes(value.state)) return false;
  if(value.rules_version!=='r5-recon-1') return false;
  if(!Array.isArray(value.rows)||value.rows.length>R5_RECONCILIATION_LIMITS.rows||
    !value.rows.every(row)) return false;
  const skus=value.rows.map(entry=>entry.sku_key);
  if(new Set(skus).size!==skus.length) return false;
  if(!Array.isArray(value.unallocated)||value.unallocated.length>R5_RECONCILIATION_LIMITS.unallocated||
    !value.unallocated.every(unallocated)) return false;
  if(!locatorList(value.unexplained,R5_RECONCILIATION_LIMITS.unexplained)) return false;
  return contribution(value.contribution);
}

/** Client-side request pre-check; the server still re-validates period and shop grant.
 *  @param {unknown} input
 *  @returns {{ok:true,value:{shop_key:string,period_from:string,period_to:string}}|{ok:false,issue:string}}
 */
export function validateReconciliationInput(input){
  if(!obj(input)) return {ok:false,issue:'请求不合法'};
  const shopKey=typeof input.shop_key==='string'?input.shop_key:'';
  const from=typeof input.period_from==='string'?input.period_from:'';
  const to=typeof input.period_to==='string'?input.period_to:'';
  if(!SHOP_KEY.test(shopKey)) return {ok:false,issue:'店铺键需为 1–32 位小写字母、数字或连字符'};
  if(!DATE.test(from)||!DATE.test(to)) return {ok:false,issue:'期间需为 YYYY-MM-DD'};
  if(from>to) return {ok:false,issue:'期间起不能晚于期间止'};
  return {ok:true,value:{shop_key:shopKey,period_from:from,period_to:to}};
}

export function reconciliationQuery(input){
  return `shop_key=${encodeURIComponent(input.shop_key)}`+
    `&period_from=${encodeURIComponent(input.period_from)}`+
    `&period_to=${encodeURIComponent(input.period_to)}`;
}

export function reconciliationStateLabel(state){
  return state==='COMPLETE'?'完整':state==='PARTIAL'?'部分未知':'未知';
}

/** A null component is never rendered as zero. */
export function reconciliationAmount(value){
  return value===null?'UNKNOWN（不按 0 计）':value;
}

export function reconciliationErrorText(code){
  if(code==='REPORT_TOO_LARGE') return '对账数据超出单次上限（行/来源/未解释），请缩小期间或分批查询。';
  if(code==='ACCESS_DENIED') return '当前身份无该店铺的对账权限。';
  if(code==='RESOURCE_NOT_FOUND') return '未找到该店铺，或该部署未开放此店铺。';
  if(code==='INVALID_REQUEST') return '店铺键或期间不合法。';
  if(code==='SESSION_INVALID') return '会话已失效，请重新登录。';
  if(code==='INVALID_RESPONSE') return '服务端返回的对账结构不符合合同，已拒绝渲染。';
  if(code==='NETWORK_REJECTED'||code==='NETWORK_UNKNOWN') return '网络请求失败，请手动重试。';
  return '对账读取失败。';
}
