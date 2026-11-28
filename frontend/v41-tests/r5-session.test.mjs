import test from 'node:test';
import assert from 'node:assert/strict';
import {R5SessionClient,R5SessionError} from '../lib/r5-session.ts';

const TRACE='99999999-9999-4999-8999-999999999999';
const principal={
  principal_id:'11111111-1111-4111-8111-111111111111',
  organization_id:'22222222-2222-4222-8222-222222222222',
  display_name:'R5 操作员',
  auth_version:3,
};
const sessionBody={
  schema_version:'p3-web-v1',identity_mode:'session',server_time:'2026-11-28T00:00:00Z',trace_id:TRACE,
  principal,csrf_token:'csrf-token-value',absolute_expires_at:'2026-11-28T08:00:00Z',idle_expires_at:'2026-11-28T00:30:00Z',
};
const csrfBody={schema_version:'p3-web-v1',identity_mode:'anonymous_bootstrap',server_time:'2026-11-28T00:00:00Z',trace_id:TRACE,csrf_token:'bootstrap-token',bootstrap_expires_at:'2026-11-28T00:05:00Z'};
const failure=(code,status)=>new Response(JSON.stringify({schema_version:'p3-web-v1',status:'REJECTED',trace_id:TRACE,error:{code,safe_message:'x',retryable:false}}),{status,headers:{'content-type':'application/json'}});
const json=(body,status=200)=>new Response(JSON.stringify(body),{status,headers:{'content-type':'application/json'}});

function stubFetch(context,implementation){
  const original=globalThis.fetch;
  globalThis.fetch=implementation;
  context.after(()=>{globalThis.fetch=original;});
}

test('csrf and login parse the existing /api/v1 auth responses',async(t)=>{
  const client=new R5SessionClient('http://127.0.0.1:9999');
  stubFetch(t,async(url)=>{
    assert.equal(String(url),'http://127.0.0.1:9999/api/v1/auth/csrf');
    return json(csrfBody);
  });
  assert.equal(await client.csrf(),'bootstrap-token');

  stubFetch(t,async(url,init)=>{
    assert.equal(String(url),'http://127.0.0.1:9999/api/v1/auth/login');
    assert.equal(init.method,'POST');
    assert.equal(new Headers(init.headers).get('x-csrf-token'),'bootstrap-token');
    return json(sessionBody);
  });
  const session=await client.login('r5-op-1','secret','bootstrap-token');
  assert.deepEqual(session,{
    principal_id:principal.principal_id,organization_id:principal.organization_id,auth_version:3,
    csrf_token:'csrf-token-value',absolute_expires_at:'2026-11-28T08:00:00Z',idle_expires_at:'2026-11-28T00:30:00Z',
  });

  stubFetch(t,async()=>json(csrfBody));
  await assert.rejects(()=>new R5SessionClient(null).csrf(),(error)=>error instanceof R5SessionError&&error.code==='LOGIN_UNAVAILABLE');
});

test('session and login failures map to the fixed session codes',async(t)=>{
  const client=new R5SessionClient('http://127.0.0.1:9999');
  stubFetch(t,async()=>failure('SESSION_INVALID',401));
  await assert.rejects(()=>client.session(),(error)=>error instanceof R5SessionError&&error.status===401&&error.code==='SESSION_INVALID');
  stubFetch(t,async()=>failure('RATE_LIMITED',429));
  await assert.rejects(()=>client.login('r5-op-1','secret','csrf'),(error)=>error instanceof R5SessionError&&error.code==='LOGIN_LIMITED');
  stubFetch(t,async()=>failure('INVALID_REQUEST',400));
  await assert.rejects(()=>client.login('r5-op-1','secret','csrf'),(error)=>error instanceof R5SessionError&&error.code==='LOGIN_REJECTED');
  stubFetch(t,async()=>failure('SESSION_INVALID',400));
  await assert.rejects(()=>client.login('r5-op-1','secret','csrf'),(error)=>error instanceof R5SessionError&&error.code==='SESSION_INVALID');
  stubFetch(t,async()=>failure('SERVICE_UNAVAILABLE',503));
  await assert.rejects(()=>client.session(),(error)=>error instanceof R5SessionError&&error.code==='LOGIN_UNAVAILABLE');
});

test('malformed session bodies are rejected instead of half-accepted',async(t)=>{
  const client=new R5SessionClient('http://127.0.0.1:9999');
  for(const body of [
    {...sessionBody,principal:{...principal,auth_version:'3'}},
    {...sessionBody,principal:{...principal,principal_id:'not-a-uuid'}},
    {...sessionBody,identity_mode:'anonymous_bootstrap'},
    {...sessionBody,csrf_token:''},
    {...sessionBody,absolute_expires_at:'tomorrow'},
  ]){
    stubFetch(t,async()=>json(body));
    await assert.rejects(()=>client.session(),(error)=>error instanceof R5SessionError&&error.code==='LOGIN_UNAVAILABLE');
  }
});

test('logout requires the confirmed receipt; network failures are login errors',async(t)=>{
  const client=new R5SessionClient('http://127.0.0.1:9999');
  stubFetch(t,async(url,init)=>{
    assert.equal(String(url),'http://127.0.0.1:9999/api/v1/auth/logout');
    assert.equal(new Headers(init.headers).get('x-csrf-token'),'csrf-token-value');
    return json({schema_version:'p3-web-v1',identity_mode:'session',server_time:'2026-11-28T00:00:00Z',trace_id:TRACE,logged_out:true});
  });
  await client.logout('csrf-token-value');

  stubFetch(t,async()=>json({schema_version:'p3-web-v1',identity_mode:'session',server_time:'2026-11-28T00:00:00Z',trace_id:TRACE,logged_out:false}));
  await assert.rejects(()=>client.logout('csrf-token-value'),(error)=>error instanceof R5SessionError&&error.code==='LOGIN_UNAVAILABLE');
  stubFetch(t,async()=>{throw new TypeError('offline');});
  await assert.rejects(()=>client.logout('csrf-token-value'),(error)=>error instanceof R5SessionError&&error.code==='LOGIN_UNAVAILABLE');
});
