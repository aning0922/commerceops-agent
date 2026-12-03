/** Minimal client for the existing M3 web session (`/api/v1/auth/*`), shared with `/api/v5`.
 *  It only obtains the same `commerceops_session` cookie and CSRF token the console already uses;
 *  it does not create a second identity or permission system. */

import type {R5SessionInfo} from './r5-types';

export class R5SessionError extends Error{
  status:number;
  code:string;
  constructor(status:number,code:string){
    super(code);
    this.name='R5SessionError';
    this.status=status;
    this.code=code;
  }
}

const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const ISO=/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;
const PROTOCOL='p3-web-v1';

function obj(value:unknown):value is Record<string,unknown>{
  return typeof value==='object'&&value!==null&&!Array.isArray(value);
}
function text(value:unknown,min:number,max:number):value is string{
  return typeof value==='string'&&value.length>=min&&value.length<=max;
}
function uuid(value:unknown):value is string{return typeof value==='string'&&UUID.test(value);}
function iso(value:unknown):value is string{return typeof value==='string'&&ISO.test(value);}

export class R5SessionClient{
  readonly #origin:string|null;
  constructor(origin:string|null){this.#origin=origin;}

  async #send(path:string,init:RequestInit,signal?:AbortSignal|null):Promise<Record<string,unknown>>{
    if(!this.#origin) throw new R5SessionError(0,'LOGIN_UNAVAILABLE');
    const deadline=AbortSignal.timeout(15000);
    let response:Response;
    try{
      response=await fetch(`${this.#origin}${path}`,{
        ...init,credentials:'include',cache:'no-store',
        signal:signal?AbortSignal.any([signal,deadline]):deadline,
      });
    }catch{throw new R5SessionError(0,'LOGIN_UNAVAILABLE');}
    let body:unknown;
    try{
      if(!/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type')??'')) throw new Error('CONTENT_TYPE');
      body=await response.json();
    }catch{throw new R5SessionError(response.status,response.status===401?'SESSION_INVALID':'LOGIN_UNAVAILABLE');}
    if(!response.ok){
      const code=obj(body)&&obj(body.error)&&text(body.error.code,1,64)?body.error.code:null;
      if(response.status===401) throw new R5SessionError(401,'SESSION_INVALID');
      if(response.status===429) throw new R5SessionError(429,'LOGIN_LIMITED');
      if(response.status>=500) throw new R5SessionError(response.status,'LOGIN_UNAVAILABLE');
      throw new R5SessionError(response.status,code==='SESSION_INVALID'?'SESSION_INVALID':'LOGIN_REJECTED');
    }
    return obj(body)?body:{};
  }

  async csrf(signal?:AbortSignal|null):Promise<string>{
    const body=await this.#send('/api/v1/auth/csrf',{method:'GET'},signal);
    if(body.schema_version!==PROTOCOL||!text(body.csrf_token,1,512)||!uuid(body.trace_id)||
      (body.identity_mode!=='session'&&body.identity_mode!=='anonymous_bootstrap'))
      throw new R5SessionError(200,'LOGIN_UNAVAILABLE');
    return body.csrf_token;
  }

  async login(login:string,password:string,csrf:string,signal?:AbortSignal|null):Promise<R5SessionInfo>{
    const body=await this.#send('/api/v1/auth/login',{
      method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify({schema_version:PROTOCOL,login,password}),
    },signal);
    return this.#session(body);
  }

  async session(signal?:AbortSignal|null):Promise<R5SessionInfo>{
    return this.#session(await this.#send('/api/v1/auth/session',{method:'GET'},signal));
  }

  async logout(csrf:string,signal?:AbortSignal|null):Promise<void>{
    const body=await this.#send('/api/v1/auth/logout',{
      method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify({schema_version:PROTOCOL}),
    },signal);
    if(body.schema_version!==PROTOCOL||body.logged_out!==true||!uuid(body.trace_id))
      throw new R5SessionError(200,'LOGIN_UNAVAILABLE');
  }

  #session(body:Record<string,unknown>):R5SessionInfo{
    const principal=body.principal;
    if(body.schema_version!==PROTOCOL||body.identity_mode!=='session'||!uuid(body.trace_id)||
      !text(body.csrf_token,1,512)||!iso(body.absolute_expires_at)||!iso(body.idle_expires_at)||
      !obj(principal)||!uuid(principal.principal_id)||!uuid(principal.organization_id)||
      typeof principal.auth_version!=='number'||!Number.isInteger(principal.auth_version)||principal.auth_version<0)
      throw new R5SessionError(200,'LOGIN_UNAVAILABLE');
    return {
      principal_id:principal.principal_id,
      organization_id:principal.organization_id,
      auth_version:principal.auth_version,
      csrf_token:body.csrf_token,
      absolute_expires_at:body.absolute_expires_at,
      idle_expires_at:body.idle_expires_at,
    };
  }
}
