import test from 'node:test';
import assert from 'node:assert/strict';
import {
  R5_RECONCILIATION_LIMITS,isReconciliationReport,reconciliationAmount,reconciliationErrorText,
  reconciliationQuery,reconciliationStateLabel,validateReconciliationInput,
} from '../lib/r5-reconciliation.mjs';

function row(overrides={}){
  return {
    sku_key:'shop-a/sku-a1',state:'COMPLETE',net_sales:'1350',marketplace_fees:'90',
    cogs:'720',inbound_freight:'150',contribution:'390',
    sources:[
      {component:'net_sales',amount:'1350',basis:'settlement_row',locator:'revenue:TXN-A-001:sale'},
      {component:'inbound_freight',amount:'150',basis:'allocated',locator:'freight:SHIP-100:shop-a/sku-a1'},
    ],
    unexplained:[],
    ...overrides,
  };
}

function contribution(overrides={}){
  return {
    shop_key:'shop-a',period_from:'2026-10-01',period_to:'2026-10-31',currency:'TWD',
    net_sales:'4250',cogs:null,marketplace_fees:'150',inbound_freight_allocated:'600',
    advertising_allocated:null,out_of_scope_components:['advertising'],contribution:null,
    known_subtotal:'3500',completeness:'PARTIAL',unknown_components:['cogs:shop-a/sku-a3'],
    cost_basis_refs:[],provenance_summary:[],conflicts:[],rules_version:'r5-rules-1',
    ...overrides,
  };
}

function report(overrides={}){
  return {
    shop_key:'shop-a',period_from:'2026-10-01',period_to:'2026-10-31',currency:'TWD',
    state:'PARTIAL',rows:[row()],unallocated:[],unexplained:[],contribution:contribution(),
    rules_version:'r5-recon-1',...overrides,
  };
}

test('accepts the backend reconciliation shape', () => {
  assert.equal(isReconciliationReport(report()), true);
  assert.equal(isReconciliationReport(report({state:'COMPLETE',rows:[],contribution:contribution({completeness:'COMPLETE',cogs:'500',contribution:'310',unknown_components:[]})})), true);
});

test('rejects unknown keys, states and non-canonical amounts', () => {
  assert.equal(isReconciliationReport({...report(),extra:1}), false);
  assert.equal(isReconciliationReport(report({state:'ZERO'})), false);
  assert.equal(isReconciliationReport(report({rows:[row({contribution:'1e3'})]})), false);
  assert.equal(isReconciliationReport(report({rows:[row({cogs:'1.10'})]})), false);
  assert.equal(isReconciliationReport(report({rows:[row({sources:[{component:'net_sales',amount:'1',basis:'settlement_row',locator:'sale:TXN:sale'}]})]})), false);
  assert.equal(isReconciliationReport(report({contribution:contribution({advertising_allocated:'0'})})), false);
});

test('rejects duplicate rows and broken locators', () => {
  assert.equal(isReconciliationReport(report({rows:[row(),row()]})), false);
  const broken=row({unexplained:['cogs:shop-a/sku-a3']});
  broken.sku_key='shop-a/sku-a2';
  assert.equal(isReconciliationReport(report({rows:[broken]})), true);
  assert.equal(isReconciliationReport(report({rows:[row({unexplained:['nope']})]})), false);
  const blocked={shipment_id:'SHIP-Z',mode:'billed_weight',reason:'ALLOCATION_DENOMINATOR',
    sku_keys:['shop-a/sku-a1'],amount:'50',currency:'TWD',occurred_at:'2026-10-20T03:00:00Z',
    locator:'unallocated:SHIP-Z'};
  assert.equal(isReconciliationReport(report({unallocated:[blocked]})), true);
  assert.equal(isReconciliationReport(report({unallocated:[{...blocked,locator:'unallocated:OTHER'}]})), false);
});

test('enforces the same size caps as the backend contract', () => {
  const many=Array.from({length:R5_RECONCILIATION_LIMITS.rows+1},(_,index)=>
    row({sku_key:`shop-a/sku-${index}`}));
  assert.equal(isReconciliationReport(report({rows:many})), false);
  assert.equal(isReconciliationReport(report({rows:many.slice(0,500)})), true);
  const unknown=Array.from({length:101},(_,index)=>`cogs:shop-a/sku-${index}`);
  assert.equal(isReconciliationReport(report({rows:[row({unexplained:unknown})]})), false);
  assert.equal(isReconciliationReport(report({rows:[row({unexplained:unknown.slice(0,100)})]})), true);
  const unexplained=Array.from({length:501},(_,index)=>`fee:TXN-F${index}:commission`);
  assert.equal(isReconciliationReport(report({unexplained})), false);
  assert.equal(isReconciliationReport(report({unexplained:unexplained.slice(0,500)})), true);
});

test('validates the request form before any fetch', () => {
  assert.deepEqual(validateReconciliationInput({shop_key:'shop-a',period_from:'2026-10-01',period_to:'2026-10-31'}),
    {ok:true,value:{shop_key:'shop-a',period_from:'2026-10-01',period_to:'2026-10-31'}});
  assert.equal(validateReconciliationInput({shop_key:'Shop A',period_from:'2026-10-01',period_to:'2026-10-31'}).ok, false);
  assert.equal(validateReconciliationInput({shop_key:'shop-a',period_from:'2026-10-31',period_to:'2026-10-01'}).ok, false);
  assert.equal(validateReconciliationInput({shop_key:'shop-a',period_from:'2026-13-01',period_to:'2026-12-31'}).ok, false);
});

test('query building encodes every parameter', () => {
  assert.equal(reconciliationQuery({shop_key:'shop-a',period_from:'2026-10-01',period_to:'2026-10-31'}),
    'shop_key=shop-a&period_from=2026-10-01&period_to=2026-10-31');
});

test('unknown is never rendered as zero and limits have explicit text', () => {
  assert.equal(reconciliationAmount(null), 'UNKNOWN（不按 0 计）');
  assert.equal(reconciliationAmount('327.5'), '327.5');
  assert.match(reconciliationErrorText('REPORT_TOO_LARGE'), /上限/);
  assert.match(reconciliationErrorText('INVALID_RESPONSE'), /合同/);
  assert.equal(reconciliationStateLabel('PARTIAL'), '部分未知');
});
