import test from 'node:test';
import assert from 'node:assert/strict';
import {R5ApiError,R5Client,modelNotEnabled} from '../lib/r5-client.ts';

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
const agentTurnBody=(data={})=>({
  schema_version:'r5-agent-v1',
  server_time:'2026-12-02T00:00:00.123456Z',
  trace_id:TRACE,
  status:'complete',
  run_id:'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
  model_calls:2,
  tool_calls:2,
  scanned_rows:12,
  evidence_mode:'offline_stub',
  traces:[
    {tool_call_id:'c1',name:'commerce.read_inventory',args_hash:'1'.repeat(64),domain:'inventory',based_on:[],result_ref:'inventory/shop-a/c1'},
    {tool_call_id:'c2',name:'commerce.read_orders',args_hash:'2'.repeat(64),domain:'orders',based_on:['c1'],result_ref:'orders/shop-a/c2'},
  ],
  claims:[{kind:'fact',refs:['inventory/shop-a/c1']},{kind:'fact',refs:['orders/shop-a/c2']}],
  evidence_refs:['inventory/shop-a/c1','orders/shop-a/c2'],
  budget:{model_calls_limit:3,tool_calls_limit:4,elapsed_ms:42},
  stop_reason:null,
  observer_error:null,
  ...data,
});
const agentEnvelope=(data={})=>JSON.stringify(agentTurnBody(data));
const agentInput={shop_key:'shop-a',question:'分析 2026-10 期间的库存与订单情况',period_from:'2026-10-01',period_to:'2026-10-31'};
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

test('agent turn posts the request input and parses the full strict response',async(t)=>{
  const client=new R5Client('http://127.0.0.1:9999');
  stubFetch(t,async(url,init)=>{
    assert.equal(String(url),'http://127.0.0.1:9999/api/v5/r5/agent/turns');
    assert.equal(init.method,'POST');
    assert.equal(init.headers['X-CSRF-Token'],'csrf');
    assert.equal(init.headers['Content-Type'],'application/json');
    assert.deepEqual(JSON.parse(init.body),agentInput);
    return json(agentEnvelope());
  });
  const result=await client.agentTurn(agentInput,'csrf');
  assert.equal(result.turn.status,'complete');
  assert.equal(result.turn.evidence_mode,'offline_stub');
  assert.equal(result.turn.traces.length,2);
  assert.deepEqual(result.turn.traces.map(trace=>trace.domain),['inventory','orders']);
  assert.deepEqual(result.turn.claims.map(claim=>claim.refs.length),[1,1]);
  assert.deepEqual(result.turn.evidence_refs,['inventory/shop-a/c1','orders/shop-a/c2']);
  assert.deepEqual(result.turn.budget,{model_calls_limit:3,tool_calls_limit:4,elapsed_ms:42});
  assert.equal(result.turn.stop_reason,null);
  assert.equal(result.trace_id,TRACE);
});

test('agent turn rejects unknown, missing or contract-violating fields',async(t)=>{
  const client=new R5Client('http://127.0.0.1:9999');
  const reject=async(body)=>assert.rejects(
    ()=>client.agentTurn(agentInput,'csrf'),
    (error)=>error instanceof R5ApiError&&error.code==='INVALID_RESPONSE'&&error.outcome==='rejected',
  );
  stubFetch(t,async()=>json(agentEnvelope({results:[{value:'9.99'}]})));
  await reject();
  const {budget,...missing}=agentTurnBody();
  stubFetch(t,async()=>json(JSON.stringify(missing)));
  await reject();
  stubFetch(t,async()=>json(agentEnvelope({status:'made_up'})));
  await reject();
  stubFetch(t,async()=>json(agentEnvelope({evidence_mode:'live'})));
  await reject();
  stubFetch(t,async()=>json(agentEnvelope({tool_calls:5})));
  await reject();
  stubFetch(t,async()=>json(agentEnvelope({claims:[{kind:'compare',refs:['only-one']}]})));
  await reject();
  stubFetch(t,async()=>json(agentEnvelope({traces:[{...agentTurnBody().traces[0],name:'commerce.write_orders'}]})));
  await reject();
  stubFetch(t,async()=>json(agentEnvelope({traces:[{...agentTurnBody().traces[0],domain:'billing'}]})));
  await reject();
  stubFetch(t,async()=>json(agentEnvelope({stop_reason:'bad reason with spaces'})));
  await reject();
  stubFetch(t,async()=>json(JSON.stringify({...agentTurnBody(),schema_version:'r5-action-v1'})));
  await reject();
});

test('503 MODEL_NOT_ENABLED is identified without a fabricated result',async(t)=>{
  const client=new R5Client('http://127.0.0.1:9999');
  stubFetch(t,async()=>failure('MODEL_NOT_ENABLED',503));
  await assert.rejects(()=>client.agentTurn(agentInput,'csrf'),(error)=>{
    assert.equal(error instanceof R5ApiError,true);
    assert.equal(error.status,503);
    assert.equal(error.code,'MODEL_NOT_ENABLED');
    assert.equal(error.outcome,'rejected');
    assert.equal(error.traceId,TRACE);
    assert.equal(modelNotEnabled(error),true);
    return true;
  });
  stubFetch(t,async()=>failure('SERVICE_UNAVAILABLE',503));
  await assert.rejects(()=>client.agentTurn(agentInput,'csrf'),(error)=>
    error instanceof R5ApiError&&!modelNotEnabled(error)&&error.code==='SERVICE_UNAVAILABLE');
  stubFetch(t,async()=>failure('SESSION_INVALID',401));
  await assert.rejects(()=>client.agentTurn(agentInput,'csrf'),(error)=>
    error instanceof R5ApiError&&error.status===401&&error.code==='SESSION_INVALID');
  stubFetch(t,async()=>failure('ACCESS_DENIED',403));
  await assert.rejects(()=>client.agentTurn(agentInput,'csrf'),(error)=>
    error instanceof R5ApiError&&error.status===403&&error.code==='ACCESS_DENIED');
  stubFetch(t,async()=>failure('CONCURRENT_CONFLICT',409));
  await assert.rejects(()=>client.agentTurn(agentInput,'csrf'),(error)=>
    error instanceof R5ApiError&&error.status===409&&error.code==='CONCURRENT_CONFLICT');
});

test('agent turn network failure is rejected, never unknown or auto-retried',async(t)=>{
  const client=new R5Client('http://127.0.0.1:9999');
  let calls=0;
  stubFetch(t,async()=>{calls++;throw new TypeError('boom');});
  await assert.rejects(()=>client.agentTurn(agentInput,'csrf'),(error)=>
    error instanceof R5ApiError&&error.code==='NETWORK_REJECTED'&&error.outcome==='rejected');
  assert.equal(calls,1);
});
