'use client';

import {useRef,useState,type FormEvent} from 'react';
import type {R5Context,R5Draft,R5DraftForm,R5Lookup,R5Receipt,R5SessionInfo} from '../../lib/r5-types';
import {R5_EMPTY_FORM,R5_SOURCE_KINDS} from '../../lib/r5-types';
import type {FormIssue} from '../../lib/r5-state';
import {draftReadyForDecision,operatorShops} from '../../lib/r5-state';
import type {R5PendingRecord} from '../../lib/r5-pending';
import {Badge,Field,KV,Notice,Panel,StatusPill} from './r5-ui';
import type {R5Notice} from './r5-ui';
import styles from './r5.module.css';

const SAMPLE:R5DraftForm={
  title:'补货内部任务（演示请求）',
  reason:'演示请求：库存偏低，申请 12 件补货，待人工确认。',
  sku_key:'shop-a/sku-a1',
  stock_pool_key:'pool-demo-1',
  quantity:'12',
  facts_hash:'f'.repeat(64),
  plan_version:'1',
  source_kind:'profit',
  source_ref:'r5-golden-1/shop-a/2026-10',
};

export function R5Workspace({session,context,contextState,selectedShop,onSelectShop,draft,draftBusy,receipt,lookup,pending,busy,notice,blocked,onCreate,onDecide,onLookupPending,onReRead,onClearDraft,onLogout,onRefresh}:{
  session:R5SessionInfo|null;
  context:R5Context|null;
  contextState:'idle'|'loading'|'error';
  selectedShop:string;
  onSelectShop:(id:string)=>void;
  draft:R5Draft|null;
  draftBusy:boolean;
  receipt:R5Receipt|null;
  lookup:R5Lookup|null;
  pending:R5PendingRecord|null;
  busy:boolean;
  notice:R5Notice|null;
  blocked:boolean;
  onCreate:(form:R5DraftForm)=>Promise<{ok:boolean;issue?:FormIssue|null}>;
  onDecide:(decision:'confirm'|'reject',reason:string|null)=>Promise<void>;
  onLookupPending:()=>Promise<void>;
  onReRead:()=>Promise<void>;
  onClearDraft:()=>void;
  onLogout:()=>void;
  onRefresh:()=>void;
}){
  const [form,setForm]=useState<R5DraftForm>(R5_EMPTY_FORM);
  const [issue,setIssue]=useState<FormIssue|null>(null);
  const [decision,setDecision]=useState<'confirm'|'reject'|null>(null);
  const [reason,setReason]=useState('');
  const [reasonIssue,setReasonIssue]=useState('');
  const dialog=useRef<HTMLDialogElement>(null);
  const opener=useRef<HTMLButtonElement|null>(null);
  const shops=operatorShops(context);
  const ready=!!session&&!!context&&draftReadyForDecision(draft,context)&&!receipt&&!blocked;
  const update=<K extends keyof R5DraftForm>(key:K,value:R5DraftForm[K])=>{
    setForm(current=>({...current,[key]:value}));
  };
  async function submit(event:FormEvent<HTMLFormElement>){
    event.preventDefault();
    setIssue(null);
    const result=await onCreate(form);
    if(result.ok) setForm(R5_EMPTY_FORM);
    else if(result.issue) setIssue(result.issue);
  }
  function openDecision(kind:'confirm'|'reject',button:HTMLButtonElement){
    opener.current=button;setReason('');setReasonIssue('');setDecision(kind);dialog.current?.showModal();
  }
  function closeDecision(){
    dialog.current?.close();
  }
  async function submitDecision(){
    if(!decision) return;
    if(decision==='reject'&&(!reason.trim()||reason!==reason.trim()||reason.length>1000)){
      setReasonIssue('拒绝原因需为 1–1000 字且首尾无空格');return;
    }
    const kind=decision;
    dialog.current?.close();
    await onDecide(kind,kind==='reject'?reason:null);
  }
  return <main className={styles.main}>
    <div className={styles.workHeader}>
      <div>
        <a className={styles.breadcrumb} href="/r5">← 首页</a>
        <h1>Agent 主会话</h1>
        <p className={styles.muted}>人工请求 → 服务端草稿 → 人工确认/拒绝 → 内部任务回读</p>
      </div>
      <div className={styles.row}>
        <label className={styles.inlineLabel} htmlFor="r5-shop">店铺（operator）</label>
        <select id="r5-shop" value={selectedShop} disabled={busy||draftBusy}
          onChange={(event)=>onSelectShop(event.target.value)}>
          <option value="">选择店铺</option>
          {shops.map(shop=><option key={shop.shop_id} value={shop.shop_id}>{shop.shop_id} · {shop.currency}</option>)}
        </select>
        <button className={styles.secondary} type="button" disabled={busy||contextState==='loading'} onClick={onRefresh}>
          {contextState==='loading'?'刷新中…':'刷新上下文'}
        </button>
        <button className={styles.secondary} type="button" disabled={busy} onClick={onLogout}>退出</button>
      </div>
    </div>

    <div role="status" aria-live="polite" className={styles.modelBanner}>
      <Badge tone="warn">模型未启用</Badge>
      <span>G5 独立窗口 NOT_RUN：主会话不生成模型回答，也不调用真实模型；结构化业务卡只由 A4 服务端返回。</span>
    </div>

    <Notice notice={notice}/>
    {!session&&<p className={styles.muted}>未检测到会话，请返回首页登录。</p>}
    {session&&!selectedShop&&<p className={styles.muted}>先选择一个 operator 店铺；草稿、回执与回读只在该店铺作用域内显示。</p>}

    <div className={styles.workspaceGrid}>
      <div className={styles.column}>
        <Panel title="主会话" eyebrow="CONVERSATION">
          {!draft&&<>
            <p className={styles.muted}>输入结构化补货请求。提交后由服务端生成草稿；
              卡片上的数量、状态与来源全部取回包，不回填表单值。</p>
            <div className={styles.row}>
              <button className={styles.secondary} type="button" disabled={!selectedShop||draftBusy}
                onClick={()=>{setIssue(null);setForm(SAMPLE);}}>填入演示样例</button>
              <span className={styles.hint}>样例只是请求输入，不代表真实核算事实。</span>
            </div>
            <form className={styles.form} onSubmit={(event)=>void submit(event)} autoComplete="off">
              <Field label="标题（1–200）" htmlFor="r5-title">
                <input id="r5-title" value={form.title} maxLength={200}
                  onChange={(event)=>update('title',event.target.value)} required/>
              </Field>
              <Field label="理由（1–1000）" htmlFor="r5-reason">
                <textarea id="r5-reason" value={form.reason} rows={3} maxLength={1000}
                  onChange={(event)=>update('reason',event.target.value)} required/>
              </Field>
              <div className={styles.formRow}>
                <Field label="SKU 键" htmlFor="r5-sku" hint="shop/sku（最长 97 字符）">
                  <input id="r5-sku" value={form.sku_key} maxLength={97}
                    onChange={(event)=>update('sku_key',event.target.value)} required/>
                </Field>
                <Field label="库存池键" htmlFor="r5-pool">
                  <input id="r5-pool" value={form.stock_pool_key} maxLength={256}
                    onChange={(event)=>update('stock_pool_key',event.target.value)} required/>
                </Field>
                <Field label="数量（1–100000）" htmlFor="r5-quantity">
                  <input id="r5-quantity" inputMode="numeric" value={form.quantity} maxLength={6}
                    onChange={(event)=>update('quantity',event.target.value.replace(/[^\d]/g,''))} required/>
                </Field>
              </div>
              <div className={styles.formRow}>
                <Field label="事实摘要 facts_hash" htmlFor="r5-facts" hint="64 位小写十六进制；由请求方提供，服务端原样绑定。">
                  <input id="r5-facts" className={styles.mono} value={form.facts_hash} maxLength={64}
                    onChange={(event)=>update('facts_hash',event.target.value.trim())} required/>
                </Field>
                <Field label="计划版本 plan_version" htmlFor="r5-version">
                  <input id="r5-version" inputMode="numeric" value={form.plan_version} maxLength={9}
                    onChange={(event)=>update('plan_version',event.target.value.replace(/[^\d]/g,''))} required/>
                </Field>
              </div>
              <div className={styles.formRow}>
                <Field label="来源类型" htmlFor="r5-kind">
                  <select id="r5-kind" value={form.source_kind}
                    onChange={(event)=>update('source_kind',event.target.value as R5DraftForm['source_kind'])}>
                    {R5_SOURCE_KINDS.map(kind=><option key={kind} value={kind}>{kind}</option>)}
                  </select>
                </Field>
                <Field label="来源引用" htmlFor="r5-ref">
                  <input id="r5-ref" value={form.source_ref} maxLength={300}
                    onChange={(event)=>update('source_ref',event.target.value)} required/>
                </Field>
              </div>
              {issue&&<p role="alert" className={styles.fieldError}>{issue.message}</p>}
              <button className={styles.button} type="submit" disabled={!selectedShop||!session||draftBusy}>
                {draftBusy?'正在生成草稿…':'生成结构化草稿'}
              </button>
            </form>
          </>}

          {draft&&<>
            <div className={styles.bubble} aria-label="本次请求">
              <span className={styles.bubbleLabel}>请求（服务端草稿）</span>
              <strong>{draft.title}</strong>
              <p>{draft.reason}</p>
            </div>
            <article className={styles.card} aria-label="结构化业务卡">
              <div className={styles.cardHead}>
                <h3>内部补货工作项</h3>
                <div className={styles.badges}>
                  {draft.demo_tenant&&<Badge tone="demo">demo_tenant</Badge>}
                  <StatusPill status={draft.status}/>
                </div>
              </div>
              <dl className={styles.kvList}>
                <KV label="SKU 键" mono>{draft.payload.item.sku_key}</KV>
                <KV label="库存池" mono>{draft.payload.item.stock_pool_key}</KV>
                <KV label="数量">{draft.payload.item.quantity}</KV>
                <KV label="草稿计划版本">{draft.plan_version}</KV>
                <KV label="草稿编号" mono>{draft.draft_id}</KV>
                <KV label="事实摘要" mono>{draft.facts_hash}</KV>
                <KV label="载荷摘要" mono>{draft.payload_digest}</KV>
                <KV label="创建时间（服务端）" mono>{draft.created_at}</KV>
                <KV label="到期时间（服务端）" mono>{draft.expires_at}</KV>
                {draft.approval_ref&&<KV label="审批引用" mono>{draft.approval_ref}</KV>}
              </dl>
              <h4 className={styles.subhead}>来源 provenance</h4>
              <ul className={styles.sourceList}>
                {draft.source_refs.length===0&&<li className={styles.muted}>服务端未返回来源引用。</li>}
                {draft.source_refs.map((ref,index)=><li key={`${ref.kind}-${index}`}>
                  <Badge tone="neutral">{ref.kind}</Badge><span className={styles.mono}>{ref.ref}</span>
                </li>)}
              </ul>
              <div className={styles.row}>
                {ready&&<>
                  <button ref={(node)=>{if(node)opener.current=node;}} className={styles.button} type="button" disabled={busy}
                    onClick={(event)=>openDecision('confirm',event.currentTarget)}>确认生成内部任务</button>
                  <button className={styles.danger} type="button" disabled={busy}
                    onClick={(event)=>openDecision('reject',event.currentTarget)}>拒绝</button>
                </>}
                {!ready&&!receipt&&!blocked&&<p className={styles.muted}>草稿当前不可确认（状态、身份或店铺授权不满足）。</p>}
                {blocked&&<p role="status" className={styles.muted}>服务端已判定该草稿过期，确认/拒绝已停止；请重新创建草稿。</p>}
                <p className={styles.hint}>确认后生成的计划版本由服务端在回执链中决定；本页不自行升级或改写草稿版本。</p>
                <button className={styles.secondary} type="button" disabled={busy} onClick={onClearDraft}>清空本次会话</button>
              </div>
            </article>
          </>}
        </Panel>

        {pending&&<Panel title="未决的原确认" eyebrow="PENDING">
          <p className={styles.muted}>原提交结果未知。只读核对原请求键；不会重复提交。</p>
          <dl className={styles.kvList}>
            <KV label="请求键" mono>{pending.request_key}</KV>
            <KV label="草稿" mono>{pending.draft_id}</KV>
            <KV label="裁决">{pending.decision}</KV>
          </dl>
          <button className={styles.secondary} type="button" disabled={busy||!session} onClick={()=>void onLookupPending()}>
            核对原操作
          </button>
        </Panel>}

        {receipt&&<Panel title="内部任务回读" eyebrow="READBACK">
          <dl className={styles.kvList}>
            <KV label="裁决">{receipt.decision}{receipt.duplicate?'（原键重放）':''}</KV>
            <KV label="请求键" mono>{receipt.request_key}</KV>
            <KV label="任务 task_id" mono>{receipt.task_id??'服务端未提供（拒绝无任务）'}</KV>
            <KV label="审批 approval_id" mono>{receipt.approval_id??'—'}</KV>
            <KV label="执行 execution_id" mono>{receipt.execution_id??'—'}</KV>
            <KV label="工作项 item_id" mono>{receipt.item_id??'—'}</KV>
            <KV label="提交时间（服务端）" mono>{receipt.committed_at}</KV>
            {draft&&<KV label="草稿状态（回读）"><StatusPill status={draft.status}/></KV>}
            <KV label="原键查询状态">{lookup?lookup.status:'未查询'}</KV>
          </dl>
          <div className={styles.row}>
            <button className={styles.secondary} type="button" disabled={busy||!draft} onClick={()=>void onReRead()}>
              重新读取草稿与回执
            </button>
          </div>
          <p className={styles.hint}>工作项完成/关闭不在 A5 范围；本页不展示回执未提供的工作项状态。</p>
        </Panel>}
      </div>

      <aside className={styles.column}>
        <Panel title="运行状态" eyebrow="STATUS">
          <dl className={styles.kvList}>
            <KV label="会话">{(session&&`${session.principal_id.slice(0,8)}… · auth_v${session.auth_version}`)||'未登录'}</KV>
            <KV label="店铺">{selectedShop||'未选择'}</KV>
            <KV label="模型 / Agent">未启用（G5 NOT_RUN）</KV>
            <KV label="模型预算">未启用</KV>
            <KV label="页面权威状态">无（只渲染 API 值）</KV>
          </dl>
        </Panel>
        <Panel title="安全与清理" eyebrow="SAFETY">
          <ul className={styles.bullets}>
            <li>切店、退出、会话过期、撤权都会清空草稿、回执与本地未决记录。</li>
            <li>确认前会重新读取上下文与草稿；不使用创建时的旧摘要提交。</li>
            <li>服务端逐请求复核会话、身份、店铺、创建人、版本与时限。</li>
          </ul>
        </Panel>
        <Panel title="待核对说明" eyebrow="UNKNOWN">
          <p className={styles.muted}>提交结果未知时，只允许用原请求键只读核对；
            页面不会自动重发。原键核对来自 <code>/actions/confirmations/&#123;request_key&#125;</code>。</p>
        </Panel>
      </aside>
    </div>

    <dialog ref={dialog} className={styles.dialog} aria-labelledby="r5-decision-title"
      onClose={()=>opener.current?.focus()}>
      <h2 id="r5-decision-title">{decision==='reject'?'拒绝草稿':'确认生成内部任务'}</h2>
      {draft&&<dl className={styles.kvList}>
        <KV label="SKU" mono>{draft.payload.item.sku_key}</KV>
        <KV label="库存池" mono>{draft.payload.item.stock_pool_key}</KV>
        <KV label="数量">{draft.payload.item.quantity}</KV>
        <KV label="店铺" mono>{draft.shop_id}</KV>
      </dl>}
      {decision==='reject'&&<div className={styles.field}>
        <label htmlFor="r5-reject-reason">拒绝原因（必填）</label>
        <textarea id="r5-reject-reason" rows={3} value={reason} maxLength={1000}
          onChange={(event)=>setReason(event.target.value)}/>
        {reasonIssue&&<p role="alert" className={styles.fieldError}>{reasonIssue}</p>}
      </div>}
      <p className={styles.hint}>确认与拒绝都来自人工操作；模型不能调用确认/裁决。</p>
      <div className={styles.row}>
        <button className={styles.secondary} type="button" onClick={closeDecision}>取消</button>
        <button className={decision==='reject'?styles.danger:styles.button} type="button" disabled={busy}
          onClick={()=>void submitDecision()}>{decision==='reject'?'确认拒绝':'确认'}</button>
      </div>
    </dialog>
  </main>;
}
