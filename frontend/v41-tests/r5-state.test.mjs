import test from 'node:test';
import assert from 'node:assert/strict';
import {
  draftBodyFromForm,draftReadyForDecision,errorMessage,hasOperator,identityKey,operatorShops,samePrincipal,scopeChange,stillCurrentInScope,validateDraftForm,
} from '../lib/r5-state.ts';

const principal={principal_id:'11111111-1111-4111-8111-111111111111',organization_id:'22222222-2222-4222-8222-222222222222',auth_version:3};
const context={
  principal,
  shops:[
    {shop_id:'33333333-3333-4333-8333-333333333333',role:'operator',timezone:'Asia/Taipei',currency:'TWD'},
    {shop_id:'44444444-4444-4444-8444-444444444444',role:'approver',timezone:'Asia/Taipei',currency:'TWD'},
  ],
};
const draft={
  draft_id:'55555555-5555-4555-8555-555555555555',
  organization_id:principal.organization_id,
  shop_id:'33333333-3333-4333-8333-333333333333',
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
const form={
  title:'补货',
  reason:'库存偏低',
  sku_key:'shop-a/sku-a1',
  stock_pool_key:'pool-1',
  quantity:'12',
  facts_hash:'a'.repeat(64),
  plan_version:'1',
  source_kind:'profit',
  source_ref:'r5-golden-1/shop-a/2026-10',
};

test('identity fingerprint covers principal, organization and auth_version',()=>{
  assert.equal(identityKey(null),null);
  assert.equal(identityKey(principal),`${principal.principal_id}|${principal.organization_id}|3`);
  assert.notEqual(identityKey(principal),identityKey({...principal,auth_version:4}));
});

test('stillCurrentInScope rejects a changed session, shop or operator grant',()=>{
  const snapshot={principal,shop:context.shops[0].shop_id};
  const current=(overrides={})=>({
    principal,shop:context.shops[0].shop_id,context,...overrides,
  });
  assert.equal(stillCurrentInScope(snapshot,current()),true);
  assert.equal(stillCurrentInScope(snapshot,current({principal:null})),false);
  assert.equal(stillCurrentInScope(snapshot,current({principal:{...principal,auth_version:4}})),false);
  assert.equal(stillCurrentInScope(snapshot,current({principal:{...principal,principal_id:'66666666-6666-4666-8666-666666666666'}})),false);
  assert.equal(stillCurrentInScope(snapshot,current({shop:context.shops[1].shop_id})),false);
  assert.equal(stillCurrentInScope(snapshot,current({shop:null})),false);
  assert.equal(stillCurrentInScope(snapshot,current({context:{...context,shops:context.shops.filter(shop=>shop.role!=='operator')}})),false);
  assert.equal(stillCurrentInScope(null,current()),false);
});

test('samePrincipal rejects changed principal, organization or auth_version',()=>{
  assert.equal(samePrincipal(principal,{...principal}),true);
  assert.equal(samePrincipal(principal,{...principal,principal_id:'66666666-6666-4666-8666-666666666666'}),false);
  assert.equal(samePrincipal(principal,{...principal,organization_id:'77777777-7777-4777-8777-777777777777'}),false);
  assert.equal(samePrincipal(principal,{...principal,auth_version:4}),false);
  assert.equal(samePrincipal(principal,null),false);
  assert.equal(samePrincipal(undefined,principal),false);
});

test('operator shops come only from server grants',()=>{
  assert.deepEqual(operatorShops(context).map(shop=>shop.shop_id),[context.shops[0].shop_id]);
  assert.deepEqual(operatorShops(null),[]);
  assert.equal(hasOperator(context,context.shops[0].shop_id),true);
  assert.equal(hasOperator(context,context.shops[1].shop_id),false);
  assert.equal(hasOperator(context,null),false);
});

test('a draft is decidable only for the current identity, operator shop and draft status',()=>{
  assert.equal(draftReadyForDecision(draft,context),true);
  assert.equal(draftReadyForDecision({...draft,status:'confirmed'},context),false);
  assert.equal(draftReadyForDecision({...draft,principal_id:'66666666-6666-4666-8666-666666666666'},context),false);
  assert.equal(draftReadyForDecision({...draft,organization_id:'77777777-7777-4777-8777-777777777777'},context),false);
  assert.equal(draftReadyForDecision({...draft,shop_id:context.shops[1].shop_id},context),false);
  assert.equal(draftReadyForDecision(draft,null),false);
  assert.equal(draftReadyForDecision(null,context),false);
});

test('scope change separates identity changes from lost shop grants',()=>{
  assert.equal(scopeChange(context,context,draft.shop_id),null);
  assert.equal(scopeChange(context,{...context,principal:{...principal,auth_version:4}},draft.shop_id),'identity');
  assert.equal(scopeChange(context,{...context,shops:context.shops.filter(shop=>shop.role!=='operator')},draft.shop_id),'shop');
  assert.equal(scopeChange(context,null,draft.shop_id),'shop');
  assert.equal(scopeChange(null,context,draft.shop_id),null);
});

test('form validation mirrors the A4 request contract without calling the server',()=>{
  assert.equal(validateDraftForm(form),null);
  const cases=[
    [{...form,title:' '},'title'],
    [{...form,title:' 补货'},'title'],
    [{...form,reason:'x'.repeat(1001)},'reason'],
    [{...form,sku_key:'Shop-A/SKU'},'sku_key'],
    [{...form,stock_pool_key:''},'stock_pool_key'],
    [{...form,quantity:'0'},'quantity'],
    [{...form,quantity:'100001'},'quantity'],
    [{...form,quantity:'1.5'},'quantity'],
    [{...form,facts_hash:'f'.repeat(63)},'facts_hash'],
    [{...form,facts_hash:'F'.repeat(64)},'facts_hash'],
    [{...form,plan_version:'0'},'plan_version'],
    [{...form,source_ref:' '},'source_ref'],
  ];
  for(const [value,field] of cases) assert.equal(validateDraftForm(value)?.field,field,JSON.stringify(value));
});

test('draft body copies request input verbatim',()=>{
  const body=draftBodyFromForm(form,'33333333-3333-4333-8333-333333333333');
  assert.deepEqual(body,{
    schema_version:'r5-action-draft-v1',
    shop_id:'33333333-3333-4333-8333-333333333333',
    title:'补货',
    reason:'库存偏低',
    facts_hash:'a'.repeat(64),
    plan_version:1,
    payload:{schema_version:'r5-action-draft-v1',item:{sku_key:'shop-a/sku-a1',stock_pool_key:'pool-1',quantity:12}},
    source_refs:[{kind:'profit',ref:'r5-golden-1/shop-a/2026-10'}],
  });
});

test('error messages are local fixed text, never server-provided',()=>{
  assert.equal(errorMessage('DRAFT_EXPIRED'),'草稿已过期，请重新创建');
  assert.equal(errorMessage('OPEN_ITEM_CONFLICT'),'该库存池已有未关闭的内部任务');
  assert.equal(errorMessage('SOMETHING_ELSE'),'请求未能完成');
});
