/** R5 pending confirmation records. A pending record only preserves the original request key and
 *  expected binding so an unknown result can be looked up read-only; it is never business state. */

import type {R5Decision} from './r5-types';

export const PENDING_PREFIX='commerceops-r5-pending:';

export type R5Storage={
  readonly length:number;
  key(index:number):string|null;
  getItem(key:string):string|null;
  setItem(key:string,value:string):void;
  removeItem(key:string):void;
};

export type R5PendingRecord={
  request_key:string;
  draft_id:string;
  shop_id:string;
  identity:string;
  decision:R5Decision;
  expected_facts_hash:string;
  expected_version:number;
  reason:string|null;
};

const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const DIGEST=/^[a-f0-9]{64}$/;

export function pendingScopeKey(identity:string,shopId:string):string{
  return `${PENDING_PREFIX}${encodeURIComponent(identity)}::${encodeURIComponent(shopId)}`;
}

function valid(value:unknown,identity:string,shopId:string):value is R5PendingRecord{
  if(typeof value!=='object'||value===null) return false;
  const record=value as Record<string,unknown>;
  return typeof record.request_key==='string'&&UUID.test(record.request_key)&&
    typeof record.draft_id==='string'&&UUID.test(record.draft_id)&&
    record.shop_id===shopId&&record.identity===identity&&
    (record.decision==='confirm'||record.decision==='reject')&&
    typeof record.expected_facts_hash==='string'&&DIGEST.test(record.expected_facts_hash)&&
    typeof record.expected_version==='number'&&Number.isInteger(record.expected_version)&&record.expected_version>=1&&
    (record.reason===null||typeof record.reason==='string');
}

export function loadPending(storage:R5Storage,identity:string,shopId:string):R5PendingRecord|null{
  const key=pendingScopeKey(identity,shopId);
  let raw:string|null;
  try{raw=storage.getItem(key);}catch{return null;}
  if(raw===null) return null;
  try{
    const parsed:unknown=JSON.parse(raw);
    if(!valid(parsed,identity,shopId)){storage.removeItem(key);return null;}
    return parsed;
  }catch{try{storage.removeItem(key);}catch{/* unreadable slot: treat as absent */}return null;}
}

export function savePending(storage:R5Storage,identity:string,shopId:string,record:R5PendingRecord):boolean{
  if(record.identity!==identity||record.shop_id!==shopId) return false;
  try{storage.setItem(pendingScopeKey(identity,shopId),JSON.stringify(record));return true;}
  catch{return false;}
}

export function clearPending(storage:R5Storage,identity:string,shopId:string):void{
  try{storage.removeItem(pendingScopeKey(identity,shopId));}catch{/* nothing to clear */}
}

export function clearAllPending(storage:R5Storage):void{
  try{
    const keys:string[]=[];
    for(let index=0;index<storage.length;index++){
      const key=storage.key(index);
      if(key!==null&&key.startsWith(PENDING_PREFIX)) keys.push(key);
    }
    for(const key of keys) storage.removeItem(key);
  }catch{/* storage unavailable: no keys were written by this helper either */}
}
