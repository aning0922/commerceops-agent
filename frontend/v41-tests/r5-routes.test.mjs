import test from 'node:test';
import assert from 'node:assert/strict';
import {R5_ROUTES,resolveR5Route} from '../lib/r5-routes.ts';

test('only the two static R5 routes resolve',()=>{
  assert.deepEqual(R5_ROUTES.map(route=>route.path),['/r5','/r5/session']);
  assert.equal(resolveR5Route('/r5')?.key,'home');
  assert.equal(resolveR5Route('/r5/session')?.key,'workspace');
  for(const path of ['/r5/','/r5/session/','/r5/anything','/r5/session/extra','/r5x','/','/v4'])
    assert.equal(resolveR5Route(path),null,path);
});
