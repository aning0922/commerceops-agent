import {test,expect,type Page,type Response} from '@playwright/test';
import {createHash} from 'node:crypto';
import {mkdirSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';

/** A5 Agent-endpoint live evidence: real owned API/PG + real Next server. A5-M1 runs against the
 *  offline-stub deployment; A5-M2 runs against an API without any Agent deployment (503). */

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
const shop=env('R5_AGENT_SHOP');
const agentShopKey=env('R5_AGENT_SHOP_KEY');
const sourceSha=process.env.R5_SOURCE_SHA??'UNKNOWN';
const turnPath='/api/v5/r5/agent/turns';
mkdirSync(evidence,{recursive:true,mode:0o700});

const isApi=(response:Response,path:string,method:string):boolean=>{
  const url=new URL(response.url());
  return url.origin===api&&url.pathname===path&&response.request().method()===method;
};
const waitTurn=(page:Page)=>page.waitForResponse(response=>isApi(response,turnPath,'POST'),{timeout:30000});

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
}

async function openWorkspace(page:Page):Promise<void>{
  await page.getByRole('link',{name:/进入主会话/}).click();
  await expect(page.getByRole('heading',{name:'Agent 主会话'})).toBeVisible();
}

async function fillTurn(page:Page):Promise<void>{
  await page.getByRole('button',{name:'填入演示问题'}).click();
  await expect(page.getByLabel('后端店铺键 shop_key')).toHaveValue(agentShopKey);
}

test.describe('A5-M1',()=>{
  test('agent turn completes with two tool domains and claim refs in the UI',async({page})=>{
    const shots:Shot[]=[];
    const observations:Json={};
    await login(page,env('R5_LOGIN_7'),env('R5_PASSWORD_7'));
    await openWorkspace(page);
    await page.getByLabel('店铺（operator）').selectOption(shop);
    await expect(page.getByRole('status',{name:'Agent 模型状态'}).filter({hasText:'Agent 未调用'})).toBeVisible();
    await fillTurn(page);
    await expect(page.getByLabel('问题（1–2000）')).toHaveValue(/2026-10/);
    await expect(page.getByLabel('期间起（YYYY-MM-DD）')).toHaveValue('2026-10-01');
    await expect(page.getByLabel('期间止（YYYY-MM-DD）')).toHaveValue('2026-10-31');

    const pending=waitTurn(page);
    await page.getByRole('button',{name:'提交提问'}).click();
    const response=await pending;
    expect(response.status()).toBe(200);
    const body=await response.json() as Json;
    observations.turn=body;

    expect(body.schema_version).toBe('r5-agent-v1');
    expect(body.status).toBe('complete');
    expect(body.evidence_mode).toBe('offline_stub');
    expect(body.tool_calls).toBeGreaterThanOrEqual(2);
    expect(body.traces.length).toBeGreaterThanOrEqual(2);
    const domains=new Set<string>(body.traces.map((trace:Json)=>trace.domain));
    expect(domains.has('inventory')&&domains.has('orders')).toBe(true);
    expect(body.claims.length).toBeGreaterThan(0);
    for(const claim of body.claims) expect(claim.refs.length).toBeGreaterThan(0);
    const claimRefs=new Set<string>(body.claims.flatMap((claim:Json)=>claim.refs));
    expect(claimRefs).toEqual(new Set<string>(body.evidence_refs));
    expect(body.budget.model_calls_limit).toBe(3);
    expect(body.budget.tool_calls_limit).toBe(4);
    expect(body.stop_reason).toBeNull();

    const result=page.getByRole('article',{name:'Agent 运行结果'});
    await expect(result).toBeVisible();
    await expect(result.getByText('complete',{exact:true}).first()).toBeVisible();
    await expect(result.getByText('离线 Agent',{exact:true})).toBeVisible();
    await expect(page.getByRole('status',{name:'Agent 模型状态'}).filter({hasText:'离线 Agent'})).toBeVisible();
    await expect(result.getByText('工具轨迹（'+body.traces.length+'）')).toBeVisible();
    for(const trace of body.traces){
      await expect(result.getByText(trace.name,{exact:true})).toBeVisible();
      await expect(result.getByText(trace.domain,{exact:true}).first()).toBeVisible();
      await expect(result.getByText('结果引用 '+trace.result_ref,{exact:true})).toBeVisible();
    }
    const citations=`claims ${body.claims.length} 条 · evidence_refs ${body.evidence_refs.length} 个`;
    await expect(result.getByText(citations,{exact:true})).toBeVisible();
    for(const ref of new Set<string>(body.claims.flatMap((claim:Json)=>claim.refs))){
      await expect(result.getByText(ref,{exact:true}).first()).toBeVisible();
    }
    await expect(result.getByText(`${body.model_calls} / ${body.budget.model_calls_limit}`,{exact:true})).toBeVisible();
    await expect(result.getByText(`${body.tool_calls} / ${body.budget.tool_calls_limit}`,{exact:true})).toBeVisible();
    await expect(result.getByText(`${body.budget.elapsed_ms} ms`,{exact:true})).toBeVisible();
    const entry=result.getByRole('button',{name:'进入草稿/确认（人工）'});
    await expect(entry).toBeVisible();

    observations.viewports={};
    for(const width of [1440,1280,390]){
      await page.setViewportSize({width,height:900});
      await expect(result).toBeVisible();
      await noOverflow(page);
      await shot(page,'m1-agent-result',sourceSha,shots);
      (observations.viewports as Json)[String(width)]=await page.evaluate(()=>({width:window.innerWidth,doc:document.documentElement.scrollWidth}));
    }

    await page.setViewportSize({width:1440,height:900});
    await entry.click();
    await expect(page.getByRole('heading',{name:'草稿与确认（人工）'})).toBeVisible();
    await expect(page.getByRole('button',{name:'填入演示样例'})).toBeFocused();
    await page.getByRole('button',{name:'填入演示样例'}).click();
    const draftPost=page.waitForResponse(response=>isApi(response,'/api/v5/r5/actions/drafts','POST'),{timeout:20000});
    await page.getByRole('button',{name:'生成结构化草稿'}).click();
    const draftResponse=await draftPost;
    expect(draftResponse.status()).toBe(200);
    const draftBody=await draftResponse.json() as Json;
    await expect(page.getByRole('article',{name:'结构化业务卡'})).toBeVisible();
    observations.draft=draftBody.draft;
    observations.screenshots=shots;
    save('m1-agent-turn',observations);
  });
});

test.describe('A5-M2',()=>{
  test('model-not-enabled 503 shows the fixed banner and never fabricates a result',async({page})=>{
    const shots:Shot[]=[];
    const observations:Json={};
    await login(page,env('R5_LOGIN_8'),env('R5_PASSWORD_8'));
    await openWorkspace(page);
    await page.getByLabel('店铺（operator）').selectOption(shop);
    await fillTurn(page);

    let posts=0;
    const count=(request:any)=>{
      const url=new URL(request.url());
      if(url.origin===api&&url.pathname===turnPath&&request.method()==='POST') posts+=1;
    };
    page.on('request',count);
    const pending=waitTurn(page);
    await page.getByRole('button',{name:'提交提问'}).click();
    const response=await pending;
    expect(response.status()).toBe(503);
    const body=await response.json() as Json;
    observations.response=body;
    expect(body.error.code).toBe('MODEL_NOT_ENABLED');
    expect(body).not.toHaveProperty('status');

    await expect(page.getByRole('status',{name:'Agent 模型状态'}).filter({hasText:'模型未启用'})).toBeVisible();
    await expect(page.getByText('后端返回 MODEL_NOT_ENABLED：本次提问未生成任何回答',{exact:false})).toBeVisible();
    await expect(page.getByRole('article',{name:'Agent 运行结果'})).not.toBeVisible();
    await expect(page.getByText('只读 Agent 结果')).not.toBeVisible();
    const retry=page.getByRole('button',{name:'重试上一次提问'});
    await expect(retry).toBeVisible();
    // No automatic retry: after the failure settles the POST count stays 1.
    await page.waitForTimeout(800);
    expect(posts).toBe(1);

    await page.setViewportSize({width:390,height:900});
    await noOverflow(page);
    await shot(page,'m2-model-disabled',sourceSha,shots);
    await page.setViewportSize({width:1440,height:900});

    const again=waitTurn(page);
    await retry.click();
    expect((await again).status()).toBe(503);
    expect(posts).toBe(2);
    await expect(page.getByRole('article',{name:'Agent 运行结果'})).not.toBeVisible();
    observations.post_count=posts;
    observations.screenshots=shots;
    save('m2-model-disabled',observations);
  });
});
