import test from 'node:test';
import assert from 'node:assert/strict';
import {R5ApiError,R5Client} from '../lib/r5-client.ts';

const TRACE='99999999-9999-4999-8999-999999999999';
const principal={
  principal_id:'11111111-1111-4111-8111-111111111111',
  organization_id:'22222222-2222-4222-8222-222222222222',
  auth_version:3,
};
const shop={shop_id:'33333333-3333-4333-8333-333333333333',role:'operator',timezone:'Asia/Taipei',currency:'TWD'};
const draft={
  draft_id:'55555555-5555-4555-8555-555555555555',
  organization_id:principal.organization_id,
  shop_id:shop.shop_id,
  principal_id:principal.principal_id,
  kind:'internal_task',
  title:'补货',
  reason:'库存偏低',
  facts_hash:'a'.repeat(64),
  plan_version:1,
  payload:{schema_version:'r5-action-draft-v1',item:{sku_key:'shop-a/sku-a1',stock_pool_key:'pool-1',quantity:12}},
  payload_digest:'b'.repeat(64),
  source_refs:[{kind:'profit',ref:'r5-golden-1/shop-a/2026-10'}],
  demo_tenant:false,
  status:'draft',
  approval_ref:null,
  created_at:'2026-11-28T00:00:00Z',
  expires_at:'2026-11-28T00:15:00Z',
};
const receipt={
  request_key:'66666666-6666-4666-8666-666666666666',
  draft_id:draft.draft_id,
  decision:'confirm',
  task_id:'77777777-7777-4777-8777-777777777777',
  approval_id:'88888888-8888-4888-8888-888888888888',
  execution_id:'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  item_id:'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  duplicate:false,
  committed_at:'2026-11-28T00:01:00Z',
};
const envelope=(data)=>JSON.stringify({schema_version:'r5-action-v1',server_time:'2026-11-28T00:00:00Z',trace_id:TRACE,...data});
const failure=(code,status)=>new Response(JSON.stringify({
  schema_version:'r5-action-v1',server_time:null,trace_id:TRACE,
  error:{code,safe_message:'x',retryable:false},
}),{status,headers:{'content-type':'application/json'}});
const json=(body,status=200)=>new Response(body,{status,headers:{'content-type':'application/json'}});

function stubFetch(context,implementation){
  const original=globalThis.fetch;
  globalThis.fetch=implementation;
  context.after(()=>{globalThis.fetch=original;});
}

test('context is parsed from the API; malformed identities are rejected',async(t)=>{
  const client=new R5Client('http://127.0.0.1:9999');
  stubFetch(t,async(url)=>{
    assert.equal(String(url),'http://127.0.0.1:9999/api/v5/r5/actions/context');
    return json(envelope({identity_mode:'session',principal,shops:[shop]}));
  });
  const context=await client.context();
  assert.deepEqual(context.principal,principal);
  assert.deepEqual(context.shops,[shop]);

  stubFetch(t,async()=>json(envelope({identity_mode:'session',principal:{...principal,auth_version:'3'},shops:[]})));
  await assert.rejects(()=>client.context(),(error)=>error instanceof R5ApiError&&error.code==='INVALID_RESPONSE'&&error.outcome==='rejected');
});

test('draft and receipt responses are fully validated before display',async(t)=>{
  const client=new R5Client('http://127.0.0.1:9999');
  stubFetch(t,async()=>json(envelope({draft})));
  const read=await client.draft(draft.draft_id);
  assert.deepEqual(read.draft,draft);

  stubFetch(t,async()=>json(envelope({draft:{...draft,payload:{...draft.payload,item:{...draft.payload.item,quantity:0}}}})));
  await assert.rejects(()=>client.draft(draft.draft_id),(error)=>error instanceof R5ApiError&&error.code==='INVALID_RESPONSE');

  // SkuKey contract maximum is 97 characters (32 + '/' + 64).
  const maxSku=`${'a'.repeat(32)}/${'b'.repeat(64)}`;
  stubFetch(t,async()=>json(envelope({draft:{...draft,payload:{...draft.payload,item:{...draft.payload.item,sku_key:maxSku}}}})));
  const boundary=await client.draft(draft.draft_id);
  assert.equal(boundary.draft.payload.item.sku_key.length,97);
  stubFetch(t,async()=>json(envelope({draft:{...draft,payload:{...draft.payload,item:{...draft.payload.item,sku_key:`${maxSku}c`}}}})));
  await assert.rejects(()=>client.draft(draft.draft_id),(error)=>error instanceof R5ApiError&&error.code==='INVALID_RESPONSE');

  stubFetch(t,async()=>json(envelope({receipt:{...receipt,item_id:null}})));
  await assert.rejects(
    ()=>client.confirm(draft.draft_id,{schema_version:'r5-action-draft-v1',draft_id:draft.draft_id,request_key:receipt.request_key,expected_facts_hash:draft.facts_hash,expected_version:1,decision:'confirm'},'csrf'),
    (error)=>error instanceof R5ApiError&&error.outcome==='unknown',
  );
});

test('rejected writes surface the server code and trace without retrying',async(t)=>{
  const client=new R5Client('http://127.0.0.1:9999');
  let calls=0;
  stubFetch(t,async()=>{calls++;return failure('ACCESS_DENIED',403);});
  await assert.rejects(
    ()=>client.createDraft({schema_version:'r5-action-draft-v1',shop_id:shop.shop_id,title:'t',reason:'r',facts_hash:'a'.repeat(64),plan_version:1,payload:{schema_version:'r5-action-draft-v1',item:{sku_key:'shop-a/sku-a1',stock_pool_key:'p',quantity:1}},source_refs:[]},'csrf'),
    (error)=>error instanceof R5ApiError&&error.status===403&&error.code==='ACCESS_DENIED'&&error.traceId===TRACE&&error.outcome==='rejected',
  );
  assert.equal(calls,1);
});

test('network and 5xx write failures are classified unknown, never rejected',async(t)=>{
  const client=new R5Client('http://127.0.0.1:9999');
  stubFetch(t,async()=>{throw new TypeError('boom');});
  await assert.rejects(()=>client.context(),(error)=>error instanceof R5ApiError&&error.code==='NETWORK_REJECTED'&&error.outcome==='rejected');
  stubFetch(t,async()=>{throw new TypeError('boom');});
  await assert.rejects(
    ()=>client.confirm(draft.draft_id,{schema_version:'r5-action-draft-v1',draft_id:draft.draft_id,request_key:receipt.request_key,expected_facts_hash:draft.facts_hash,expected_version:1,decision:'confirm'},'csrf'),
    (error)=>error instanceof R5ApiError&&error.code==='NETWORK_UNKNOWN'&&error.outcome==='unknown',
  );
  stubFetch(t,async()=>failure('SERVICE_UNAVAILABLE',503));
  await assert.rejects(
    ()=>client.confirm(draft.draft_id,{schema_version:'r5-action-draft-v1',draft_id:draft.draft_id,request_key:receipt.request_key,expected_facts_hash:draft.facts_hash,expected_version:1,decision:'confirm'},'csrf'),
    (error)=>error instanceof R5ApiError&&error.outcome==='unknown',
  );
});

test('lookup accepts UNKNOWN only with a null receipt and matches request keys',async(t)=>{
  const client=new R5Client('http://127.0.0.1:9999');
  stubFetch(t,async()=>json(envelope({status:'UNKNOWN',receipt:null})));
  const empty=await client.lookup(receipt.request_key);
  assert.equal(empty.lookup.status,'UNKNOWN');

  stubFetch(t,async()=>json(envelope({status:'UNKNOWN',receipt})));
  await assert.rejects(()=>client.lookup(receipt.request_key),(error)=>error instanceof R5ApiError&&error.code==='INVALID_RESPONSE');

  stubFetch(t,async()=>json(envelope({status:'CONFIRMED',receipt})));
  const confirmed=await client.lookup(receipt.request_key);
  assert.equal(confirmed.lookup.status,'CONFIRMED');
  assert.equal(confirmed.lookup.receipt?.task_id,receipt.task_id);

  stubFetch(t,async()=>json(envelope({status:'CONFIRMED',receipt:{...receipt,request_key:'cccccccc-cccc-4ccc-8ccc-cccccccccccc'}})));
  await assert.rejects(()=>client.lookup(receipt.request_key),(error)=>error instanceof R5ApiError&&error.code==='INVALID_RESPONSE');
});

test('missing origin and non-JSON responses fail closed',async(t)=>{
  const offline=new R5Client(null);
  await assert.rejects(()=>offline.context(),(error)=>error instanceof R5ApiError&&error.code==='SERVICE_UNAVAILABLE');

  const client=new R5Client('http://127.0.0.1:9999');
  stubFetch(t,async()=>new Response('<html>',{status:200,headers:{'content-type':'text/html'}}));
  await assert.rejects(()=>client.context(),(error)=>error instanceof R5ApiError&&error.code==='INVALID_RESPONSE'&&error.outcome==='rejected');
  stubFetch(t,async()=>new Response('<html>',{status:200,headers:{'content-type':'text/html'}}));
  await assert.rejects(
    ()=>client.confirm(draft.draft_id,{schema_version:'r5-action-draft-v1',draft_id:draft.draft_id,request_key:receipt.request_key,expected_facts_hash:draft.facts_hash,expected_version:1,decision:'confirm'},'csrf'),
    (error)=>error instanceof R5ApiError&&error.outcome==='unknown',
  );
});
