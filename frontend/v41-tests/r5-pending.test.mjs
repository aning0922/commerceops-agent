import test from 'node:test';
import assert from 'node:assert/strict';
import {
  PENDING_PREFIX,clearAllPending,clearPending,loadPending,pendingScopeKey,savePending,
} from '../lib/r5-pending.ts';

const identity='11111111-1111-4111-8111-111111111111|22222222-2222-4222-8222-222222222222|3';
const shop='33333333-3333-4333-8333-333333333333';
const otherShop='44444444-4444-4444-8444-444444444444';
const record={
  request_key:'55555555-5555-4555-8555-555555555555',
  draft_id:'66666666-6666-4666-8666-666666666666',
  shop_id:shop,
  identity,
  decision:'confirm',
  expected_facts_hash:'a'.repeat(64),
  expected_version:1,
  reason:null,
};

class MemoryStorage{
  #map=new Map();
  get length(){return this.#map.size;}
  key(index){return [...this.#map.keys()][index]??null;}
  getItem(key){return this.#map.has(key)?this.#map.get(key):null;}
  setItem(key,value){this.#map.set(key,String(value));}
  removeItem(key){this.#map.delete(key);}
}

test('pending records round-trip inside one identity/shop scope only',()=>{
  const storage=new MemoryStorage();
  assert.equal(loadPending(storage,identity,shop),null);
  assert.equal(savePending(storage,identity,shop,record),true);
  assert.deepEqual(loadPending(storage,identity,shop),record);
  assert.equal(loadPending(storage,identity,otherShop),null);
  assert.equal(loadPending(storage,'other-identity',shop),null);
  assert.ok(storage.getItem(pendingScopeKey(identity,shop))?.includes(record.request_key));
});

test('malformed or mismatched pending records are dropped, never trusted',()=>{
  const storage=new MemoryStorage();
  const key=pendingScopeKey(identity,shop);
  storage.setItem(key,'not-json');
  assert.equal(loadPending(storage,identity,shop),null);
  assert.equal(storage.getItem(key),null);
  storage.setItem(key,JSON.stringify({...record,shop_id:otherShop}));
  assert.equal(loadPending(storage,identity,shop),null);
  storage.setItem(key,JSON.stringify({...record,request_key:'not-a-uuid'}));
  assert.equal(loadPending(storage,identity,shop),null);
  storage.setItem(key,JSON.stringify({...record,expected_version:0}));
  assert.equal(loadPending(storage,identity,shop),null);
});

test('save refuses cross-scope records and failing storage',()=>{
  const storage=new MemoryStorage();
  assert.equal(savePending(storage,identity,otherShop,record),false);
  assert.equal(storage.length,0);
  const failing={length:0,key(){return null;},getItem(){return null;},setItem(){throw new Error('quota');},removeItem(){}};
  assert.equal(savePending(failing,identity,shop,record),false);
});

test('clearPending removes one scope; clearAllPending removes only R5 keys',()=>{
  const storage=new MemoryStorage();
  storage.setItem('unrelated','keep');
  savePending(storage,identity,shop,record);
  savePending(storage,'other-identity',shop,{...record,identity:'other-identity'});
  clearPending(storage,identity,shop);
  assert.equal(loadPending(storage,identity,shop),null);
  assert.equal(loadPending(storage,'other-identity',shop)?.request_key,record.request_key);
  clearAllPending(storage);
  assert.equal(storage.getItem('unrelated'),'keep');
  assert.equal(loadPending(storage,'other-identity',shop),null);
  assert.ok(![...Array(storage.length).keys()].map(index=>storage.key(index)).some(key=>key?.startsWith(PENDING_PREFIX)));
});

test('unreadable storage degrades to absent instead of throwing',()=>{
  const failing={length:0,key(){return null;},getItem(){throw new Error('denied');},setItem(){throw new Error('denied');},removeItem(){throw new Error('denied');}};
  assert.equal(loadPending(failing,identity,shop),null);
  assert.doesNotThrow(()=>clearPending(failing,identity,shop));
  assert.doesNotThrow(()=>clearAllPending(failing));
});
