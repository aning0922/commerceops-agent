import {test,expect,type Page,type Response} from '@playwright/test';
import {createHash} from 'node:crypto';
import {mkdirSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';

/** A5 live evidence: real owned API/PG + real Next server. Every business value is compared
 *  against the actual /api/v5 response bodies; nothing is asserted from frontend state alone. */

type Json=Record<string,any>;
type Shot={name:string;width:number;height:number;doc_width:number;body_width:number;path:string;sha256:string;source:string};

const env=(name:string):string=>{
  const value=process.env[name];
  if(!value) throw new Error(`MISSING_${name}`);
  return value;
};
const api=env('R5_API_ORIGIN');
const web=env('R5_WEB_ORIGIN');
const evidence=env('R5_EVIDENCE_DIR');
const control=env('R5_CONTROL_ORIGIN');
const controlToken=env('R5_CONTROL_TOKEN');
const loginName=(index:number)=>env(`R5_LOGIN_${index}`);
const loginPassword=(index:number)=>env(`R5_PASSWORD_${index}`);
const principalId=(index:number)=>env(`R5_PRINCIPAL_${index}`);
const demoLogin=env('R5_DEMO_LOGIN');
const demoPassword=env('R5_DEMO_PASSWORD');
const shopA=env('R5_SHOP_A');
const shopB=env('R5_SHOP_B');
const demoShop=env('R5_DEMO_SHOP');
const sourceSha=process.env.R5_SOURCE_SHA??'UNKNOWN';
mkdirSync(evidence,{recursive:true,mode:0o700});

const isApi=(response:Response,path:string,method:string):boolean=>{
  const url=new URL(response.url());
  return url.origin===api&&url.pathname===path&&response.request().method()===method;
};
const waitPost=(page:Page,path:string)=>page.waitForResponse(response=>isApi(response,path,'POST'),{timeout:20000});
const waitGet=(page:Page,path:string)=>page.waitForResponse(response=>isApi(response,path,'GET'),{timeout:20000});

async function controlCall(request:any,action:string,data:Json):Promise<Json>{
  const response=await request.post(`${control}/${action}`,{headers:{'x-control-token':controlToken},data});
  if(!response.ok()) throw new Error(`CONTROL_${action}_FAILED_${response.status()}`);
  return await response.json() as Json;
}

async function noOverflow(page:Page):Promise<{width:number;doc:number;body:number}>{
  const size=await page.evaluate(()=>({
    width:window.innerWidth,
    doc:document.documentElement.scrollWidth,
    body:document.body.scrollWidth,
  }));
  expect(size.doc).toBeLessThanOrEqual(size.width);
  expect(size.body).toBeLessThanOrEqual(size.width);
  return size;
}

async function shot(page:Page,name:string,source:string,shots:Shot[]):Promise<void>{
  const size=await page.evaluate(()=>({width:window.innerWidth,height:window.innerHeight,doc:document.documentElement.scrollWidth,body:document.body.scrollWidth}));
  const path=join(evidence,`${name}-${size.width}.png`);
  const image=await page.screenshot({path,fullPage:true});
  shots.push({name,width:size.width,height:size.height,doc_width:size.doc,body_width:size.body,path,sha256:createHash('sha256').update(image).digest('hex'),source});
}

function save(name:string,payload:Json):void{
  writeFileSync(join(evidence,`${name}.json`),JSON.stringify({source_sha:sourceSha,...payload},null,2));
}

async function login(page:Page,login:string,password:string):Promise<void>{
  await page.goto('/r5');
  await expect(page.getByLabel('账号')).toBeVisible();
  await page.getByLabel('账号').fill(login);
  await page.getByLabel('密码').fill(password);
  await page.getByRole('button',{name:'登录'}).click();
  await expect(page.getByRole('link',{name:/进入主会话/})).toBeVisible();
  await expect(page.getByRole('list',{name:'授权店铺'})).toBeVisible();
}

async function openWorkspace(page:Page):Promise<void>{
  await page.getByRole('link',{name:/进入主会话/}).click();
  await expect(page.getByRole('heading',{name:'Agent 主会话'})).toBeVisible();
}

async function chooseShop(page:Page,shop:string):Promise<void>{
  await page.getByLabel('店铺（operator）').selectOption(shop);
}

async function sampleDraft(page:Page):Promise<Json>{
  await page.getByRole('button',{name:'填入演示样例'}).click();
  const pending=waitPost(page,'/api/v5/r5/actions/drafts');
  await page.getByRole('button',{name:'生成结构化草稿'}).click();
  const response=await pending;
  expect(response.status()).toBe(200);
  const body=await response.json() as Json;
  expect(body.schema_version).toBe('r5-action-v1');
  await expect(page.getByRole('article',{name:'结构化业务卡'})).toBeVisible();
  return body;
}

async function confirmDraft(page:Page,draftId:string):Promise<{receipt:Json;readback:Json;lookup:Json}>{
  const confirm=waitPost(page,`/api/v5/r5/actions/drafts/${draftId}/confirm`);
  await page.getByRole('button',{name:'确认生成内部任务'}).click();
  const dialog=page.getByRole('dialog',{name:'确认生成内部任务'});
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button',{name:'确认',exact:true}).click();
  const response=await confirm;
  if(response.status()!==200){
    const text=await page.evaluate(()=>document.body.innerText);
    throw new Error(`CONFIRM_FAILED ${response.status()} ${(await response.text()).slice(0,400)} PAGE ${text.replace(/\s+/g,' ').slice(0,400)}`);
  }
  const body=await response.json() as Json;
  const receipt=body.receipt as Json;
  // Independent read-only server reads (same cookies) so the observation never races the UI's
  // own pre-decision draft fetch.
  const readbackResponse=await page.request.get(`${api}/api/v5/r5/actions/drafts/${draftId}`);
  expect(readbackResponse.status()).toBe(200);
  const readback=await readbackResponse.json() as Json;
  const lookupResponse=await page.request.get(`${api}/api/v5/r5/actions/confirmations/${receipt.request_key}`);
  expect(lookupResponse.status()).toBe(200);
  const lookup=await lookupResponse.json() as Json;
  return {receipt,readback,lookup};
}

function r5Keys(page:Page):Promise<string[]>{
  return page.evaluate(()=>{
    const keys:string[]=[];
    for(let index=0;index<sessionStorage.length;index++){
      const key=sessionStorage.key(index);
      if(key&&key.startsWith('commerceops-r5-pending:')) keys.push(key);
    }
    return keys;
  });
}

function pendingKey(page:Page):Promise<string>{
  return page.evaluate(()=>{
    for(let index=0;index<sessionStorage.length;index++){
      const key=sessionStorage.key(index);
      if(key&&key.startsWith('commerceops-r5-pending:')) return JSON.parse(sessionStorage.getItem(key)!).request_key as string;
    }
    throw new Error('NO_PENDING_KEY');
  });
}

test('A5-G1: full chain with server-echoed card and readback at 1440/1280/390',async({page})=>{
  const shots:Shot[]=[];
  const observations:Json={};
  await login(page,loginName(1),loginPassword(1));
  await openWorkspace(page);
  await expect(page.getByRole('status').filter({hasText:'模型未启用'})).toBeVisible();
  await chooseShop(page,shopA);
  const created=await sampleDraft(page);
  const draft=created.draft as Json;
  observations.draft=draft;

  const card=page.getByRole('article',{name:'结构化业务卡'});
  await expect(card.getByText(draft.draft_id,{exact:true})).toBeVisible();
  await expect(card.getByText(draft.facts_hash,{exact:true})).toBeVisible();
  await expect(card.getByText(draft.payload_digest,{exact:true})).toBeVisible();
  await expect(card.getByText(String(draft.payload.item.quantity),{exact:true})).toBeVisible();
  await expect(card.getByText(String(draft.plan_version),{exact:true})).toBeVisible();
  await expect(card.getByText(draft.payload.item.sku_key,{exact:true})).toBeVisible();
  await expect(card.getByText(draft.source_refs[0].ref,{exact:true})).toBeVisible();
  await expect(card.getByText('draft',{exact:true})).toBeVisible();
  observations.initial_viewports={};
  for(const width of [1440,1280,390]){
    await page.setViewportSize({width,height:900});
    await expect(card).toBeVisible();
    await noOverflow(page);
    await shot(page,'g1-card',sourceSha,shots);
    (observations.initial_viewports as Json)[String(width)]={doc:await page.evaluate(()=>document.documentElement.scrollWidth)};
  }

  await page.setViewportSize({width:1440,height:900});
  const {receipt,readback,lookup}=await confirmDraft(page,draft.draft_id);
  observations.receipt=receipt;
  observations.readback=readback;
  observations.lookup=lookup;
  expect(receipt.decision).toBe('confirm');
  expect(receipt.task_id).toBeTruthy();
  expect(receipt.item_id).toBeTruthy();
  expect(readback.draft.status).toBe('confirmed');
  expect(lookup.status).toBe('CONFIRMED');

  const readbackPanel=page.getByRole('region',{name:'内部任务回读'});
  await expect(page.getByRole('heading',{name:'内部任务回读',exact:true})).toBeVisible();
  await expect(readbackPanel.getByText(receipt.task_id,{exact:true})).toBeVisible();
  await expect(readbackPanel.getByText(receipt.approval_id,{exact:true})).toBeVisible();
  await expect(readbackPanel.getByText(receipt.execution_id,{exact:true})).toBeVisible();
  await expect(readbackPanel.getByText(receipt.item_id,{exact:true})).toBeVisible();
  await expect(readbackPanel.getByText('CONFIRMED',{exact:true})).toBeVisible();
  await expect(card.getByText('confirmed',{exact:true})).toBeVisible();

  observations.final_viewports={};
  for(const width of [1440,1280,390]){
    await page.setViewportSize({width,height:900});
    await noOverflow(page);
    await shot(page,'g1-readback',sourceSha,shots);
    const size=await page.evaluate(()=>({doc:document.documentElement.scrollWidth,width:window.innerWidth}));
    (observations.final_viewports as Json)[String(width)]=size;
  }
  await page.getByRole('button',{name:'清空本次会话'}).click();
  await expect(page.getByRole('article',{name:'结构化业务卡'})).not.toBeVisible();
  observations.screenshots=shots;
  save('g1-full-chain',observations);
});

test('A5-G2/G3: proposal re-read, provenance and reject path',async({page})=>{
  const shots:Shot[]=[];
  await login(page,loginName(2),loginPassword(2));
  await openWorkspace(page);
  await chooseShop(page,shopA);

  await page.getByRole('button',{name:'填入演示样例'}).click();
  await page.getByLabel('事实摘要 facts_hash').fill('not-a-digest');
  await page.getByRole('button',{name:'生成结构化草稿'}).click();
  await expect(page.getByText('事实摘要需为 64 位小写十六进制')).toBeVisible();

  await page.getByRole('button',{name:'填入演示样例'}).click();
  const created=await sampleDraft(page);
  const draft=created.draft as Json;
  const card=page.getByRole('article',{name:'结构化业务卡'});
  await expect(card.getByText('来源 provenance')).toBeVisible();
  await expect(card.getByText(draft.source_refs[0].kind,{exact:true})).toBeVisible();
  await expect(card.getByText(draft.source_refs[0].ref,{exact:true})).toBeVisible();
  await expect(card.getByText('demo_tenant')).not.toBeVisible();
  await expect(page.getByText('页面权威状态')).toBeVisible();
  await shot(page,'g3-provenance',sourceSha,shots);

  await page.getByRole('button',{name:'拒绝',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'拒绝草稿'});
  await expect(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).not.toBeVisible();
  await expect(page.getByRole('button',{name:'拒绝',exact:true})).toBeFocused();
  await page.getByRole('button',{name:'拒绝',exact:true}).click();
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button',{name:'确认拒绝'}).click();
  await expect(dialog.getByText('拒绝原因需为 1–1000 字且首尾无空格')).toBeVisible();
  await dialog.getByLabel('拒绝原因（必填）').fill('演示：暂不执行');
  const reject=waitPost(page,`/api/v5/r5/actions/drafts/${draft.draft_id}/confirm`);
  await dialog.getByRole('button',{name:'确认拒绝'}).click();
  const response=await reject;
  expect(response.status()).toBe(200);
  const body=await response.json() as Json;
  expect(body.receipt.decision).toBe('reject');
  await expect(page.getByRole('heading',{name:'内部任务回读',exact:true})).toBeVisible();
  await expect(page.getByText('服务端未提供（拒绝无任务）')).toBeVisible();
  await expect(page.getByText('REJECTED',{exact:true})).toBeVisible();
  await expect(card.getByText('rejected',{exact:true})).toBeVisible();
  await noOverflow(page);
  await shot(page,'g3-rejected',sourceSha,shots);
  save('g2-g3-reject',{draft,receipt:body.receipt,screenshots:shots});
});

test('A5-G3: expired draft surfaces the server code and clears pending',async({page,request})=>{
  const shots:Shot[]=[];
  await login(page,loginName(3),loginPassword(3));
  await openWorkspace(page);
  await chooseShop(page,shopA);
  const created=await sampleDraft(page);
  const draft=created.draft as Json;
  await controlCall(request,'expire-draft',{draft_id:draft.draft_id});

  const confirm=waitPost(page,`/api/v5/r5/actions/drafts/${draft.draft_id}/confirm`);
  await page.getByRole('button',{name:'确认生成内部任务'}).click();
  const dialog=page.getByRole('dialog',{name:'确认生成内部任务'});
  await dialog.getByRole('button',{name:'确认',exact:true}).click();
  const response=await confirm;
  expect(response.status()).toBe(410);
  const body=await response.json() as Json;
  expect(body.error.code).toBe('DRAFT_EXPIRED');
  await expect(page.getByText('草稿已过期，请重新创建')).toBeVisible();
  await expect(page.getByRole('heading',{name:'内部任务回读',exact:true})).not.toBeVisible();
  await expect(page.getByRole('heading',{name:'未决的原确认',exact:true})).not.toBeVisible();
  await expect(page.getByRole('button',{name:'确认生成内部任务'})).not.toBeVisible();
  await expect(page.getByText('服务端已判定该草稿过期，确认/拒绝已停止；请重新创建草稿。')).toBeVisible();
  expect(await r5Keys(page)).toEqual([]);
  await noOverflow(page);
  await shot(page,'g3-expired',sourceSha,shots);
  save('g3-expired',{draft_id:draft.draft_id,response:body,screenshots:shots});
});

test('A5-G2: aborted confirm stays unknown and only read-only lookup is used',async({page})=>{
  await login(page,loginName(4),loginPassword(4));
  await openWorkspace(page);
  await chooseShop(page,shopA);
  const created=await sampleDraft(page);
  const draft=created.draft as Json;
  let posts=0;
  const handler=(route:any)=>{
    const url=new URL(route.request().url());
    if(url.pathname===`/api/v5/r5/actions/drafts/${draft.draft_id}/confirm`){
      posts+=1;
      return route.abort('failed');
    }
    return route.continue();
  };
  await page.route('**/api/v5/r5/**',handler);
  await page.getByRole('button',{name:'确认生成内部任务'}).click();
  await page.getByRole('dialog',{name:'确认生成内部任务'}).getByRole('button',{name:'确认',exact:true}).click();
  await expect(page.getByText('网络异常，提交结果未知')).toBeVisible();
  await expect(page.getByRole('heading',{name:'未决的原确认'})).toBeVisible();
  expect(posts).toBe(1);
  await page.unroute('**/api/v5/r5/**',handler);

  const lookupKey=await pendingKey(page);
  const lookup=waitGet(page,`/api/v5/r5/actions/confirmations/${lookupKey}`);
  await page.getByRole('button',{name:'核对原操作'}).click();
  const response=await lookup;
  expect(response.status()).toBe(200);
  const body=await response.json() as Json;
  expect(body.status).toBe('UNKNOWN');
  await expect(page.getByText('原操作仍为未知；未重复提交，请稍后再核对。')).toBeVisible();
  await expect(page.getByRole('heading',{name:'未决的原确认'})).toBeVisible();
  expect(posts).toBe(1);
  save('g2-unknown-lookup',{draft_id:draft.draft_id,lookup:body,post_count:posts});
});

test('A5-G3: demo tenant drafts carry the server demo_tenant marker',async({page})=>{
  const shots:Shot[]=[];
  await login(page,demoLogin,demoPassword);
  await openWorkspace(page);
  await chooseShop(page,demoShop);
  const created=await sampleDraft(page);
  const draft=created.draft as Json;
  expect(draft.demo_tenant).toBe(true);
  const card=page.getByRole('article',{name:'结构化业务卡'});
  await expect(card.getByText('demo_tenant',{exact:true})).toBeVisible();
  await noOverflow(page);
  await shot(page,'g3-demo-tenant',sourceSha,shots);
  save('g3-demo',{draft,screenshots:shots});
});

test('A5-G2: shop switch, logout and revocation clear sensitive state',async({page,request})=>{
  const shots:Shot[]=[];
  await login(page,loginName(5),loginPassword(5));
  await openWorkspace(page);
  await chooseShop(page,shopA);
  const first=await sampleDraft(page);
  const firstDraft=(first.draft as Json);
  const card=page.getByRole('article',{name:'结构化业务卡'});
  await expect(card.getByText(firstDraft.draft_id,{exact:true})).toBeVisible();

  await chooseShop(page,shopB);
  await expect(card).not.toBeVisible();
  await expect(page.getByText(firstDraft.draft_id,{exact:true})).not.toBeVisible();
  await expect(page.getByRole('button',{name:'确认生成内部任务'})).not.toBeVisible();

  await chooseShop(page,shopA);
  await expect(card).not.toBeVisible();

  const second=await sampleDraft(page);
  const secondDraft=(second.draft as Json);
  await expect(card.getByText(secondDraft.draft_id,{exact:true})).toBeVisible();
  await page.setViewportSize({width:390,height:900});
  await noOverflow(page);
  await shot(page,'g2-before-logout',sourceSha,shots);

  // Seed a real pending record through an aborted confirm, then prove logout clears it.
  const abortConfirm=(route:any)=>{
    const url=new URL(route.request().url());
    if(url.pathname===`/api/v5/r5/actions/drafts/${secondDraft.draft_id}/confirm`) return route.abort('failed');
    return route.continue();
  };
  await page.route('**/api/v5/r5/**',abortConfirm);
  await page.getByRole('button',{name:'确认生成内部任务'}).click();
  await page.getByRole('dialog',{name:'确认生成内部任务'}).getByRole('button',{name:'确认',exact:true}).click();
  await expect(page.getByRole('heading',{name:'未决的原确认'})).toBeVisible();
  expect((await r5Keys(page)).length).toBe(1);
  await page.unroute('**/api/v5/r5/**',abortConfirm);

  await page.getByRole('button',{name:'退出'}).click();
  await expect(page.getByLabel('账号')).toBeVisible();
  await expect(page.getByText(secondDraft.draft_id,{exact:true})).not.toBeVisible();
  expect(await r5Keys(page)).toEqual([]);

  await login(page,loginName(5),loginPassword(5));
  await openWorkspace(page);
  await chooseShop(page,shopA);
  const third=await sampleDraft(page);
  const thirdDraft=(third.draft as Json);
  await page.setViewportSize({width:1440,height:900});
  await controlCall(request,'revoke-grant',{shop_id:shopA});
  // Revalidate through the app's own focus listener instead of racing a disappearing button.
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await expect(page.getByLabel('账号')).toBeVisible();
  await expect(page.getByText(thirdDraft.draft_id,{exact:true})).not.toBeVisible();
  await expect(page.getByRole('heading',{name:'内部任务回读',exact:true})).not.toBeVisible();
  expect(await r5Keys(page)).toEqual([]);
  await noOverflow(page);
  await shot(page,'g2-revoked',sourceSha,shots);

  await controlCall(request,'enable-grant',{shop_id:shopA});
  save('g2-cleanup',{first_draft:firstDraft.draft_id,second_draft:secondDraft.draft_id,third_draft:thirdDraft.draft_id,screenshots:shots});
});


test('A5-G2: session expiry keeps identity-scoped pending for read-only lookup',async({page,request})=>{
  await login(page,loginName(6),loginPassword(6));
  await openWorkspace(page);
  await chooseShop(page,shopA);
  const created=await sampleDraft(page);
  const draft=created.draft as Json;
  const abortConfirm=(route:any)=>{
    const url=new URL(route.request().url());
    if(url.pathname===`/api/v5/r5/actions/drafts/${draft.draft_id}/confirm`) return route.abort('failed');
    return route.continue();
  };
  await page.route('**/api/v5/r5/**',abortConfirm);
  await page.getByRole('button',{name:'确认生成内部任务'}).click();
  await page.getByRole('dialog',{name:'确认生成内部任务'}).getByRole('button',{name:'确认',exact:true}).click();
  await expect(page.getByRole('heading',{name:'未决的原确认',exact:true})).toBeVisible();
  const key=await pendingKey(page);
  expect((await r5Keys(page)).length).toBe(1);
  await page.unroute('**/api/v5/r5/**',abortConfirm);

  await controlCall(request,'revoke-session',{principal_id:principalId(6)});
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await expect(page.getByLabel('账号')).toBeVisible();
  await expect(page.getByText(draft.draft_id,{exact:true})).not.toBeVisible();
  // Session loss clears the visible scope but preserves the identity-scoped original key.
  expect((await r5Keys(page)).length).toBe(1);

  await login(page,loginName(6),loginPassword(6));
  await openWorkspace(page);
  await chooseShop(page,shopA);
  await expect(page.getByRole('heading',{name:'未决的原确认',exact:true})).toBeVisible();
  const lookup=waitGet(page,`/api/v5/r5/actions/confirmations/${key}`);
  await page.getByRole('button',{name:'核对原操作'}).click();
  const response=await lookup;
  expect(response.status()).toBe(200);
  const body=await response.json() as Json;
  expect(body.status).toBe('UNKNOWN');
  await expect(page.getByText('原操作仍为未知；未重复提交，请稍后再核对。')).toBeVisible();
  expect((await r5Keys(page)).length).toBe(1);
  save('g2-session-expiry',{draft_id:draft.draft_id,request_key:key,lookup:body.status,pending_keys:1});
});

test('A5-G2: a late confirm response after session loss is not painted; original key reconciles',async({page,request})=>{
  await login(page,loginName(7),loginPassword(7));
  await openWorkspace(page);
  await chooseShop(page,shopA);
  const created=await sampleDraft(page);
  const draft=created.draft as Json;
  const confirmPath=`/api/v5/r5/actions/drafts/${draft.draft_id}/confirm`;
  const delaySuccess=async(route:any)=>{
    const url=new URL(route.request().url());
    if(url.pathname!==confirmPath) return route.continue();
    const response=await route.fetch(); // the server commits before the session is revoked
    await controlCall(request,'revoke-session',{principal_id:principalId(7)});
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
    await page.getByLabel('账号').waitFor({state:'visible',timeout:10000}).catch(()=>{});
    await new Promise(resolve=>setTimeout(resolve,300));
    await route.fulfill({response});
  };
  await page.route('**/api/v5/r5/**',delaySuccess);
  await page.getByRole('button',{name:'确认生成内部任务'}).click();
  await page.getByRole('dialog',{name:'确认生成内部任务'}).getByRole('button',{name:'确认',exact:true}).click();
  await expect(page.getByLabel('账号')).toBeVisible({timeout:15000});
  const key=await pendingKey(page);
  await expect(page.getByRole('region',{name:'内部任务回读'})).not.toBeVisible();
  expect((await r5Keys(page)).length).toBe(1);
  await page.unroute('**/api/v5/r5/**',delaySuccess);

  await login(page,loginName(7),loginPassword(7));
  await openWorkspace(page);
  await chooseShop(page,shopA);
  await expect(page.getByRole('heading',{name:'未决的原确认',exact:true})).toBeVisible();
  const lookup=waitGet(page,`/api/v5/r5/actions/confirmations/${key}`);
  await page.getByRole('button',{name:'核对原操作'}).click();
  const response=await lookup;
  expect(response.status()).toBe(200);
  const body=await response.json() as Json;
  expect(body.status).toBe('CONFIRMED');
  const receipt=body.receipt as Json;
  await expect(page.getByRole('heading',{name:'内部任务回读',exact:true})).toBeVisible();
  await expect(page.getByText(receipt.task_id,{exact:true})).toBeVisible();
  expect((await r5Keys(page)).length).toBe(0);
  save('g2-late-confirm',{draft_id:draft.draft_id,request_key:key,lookup:body.status,receipt});
});
