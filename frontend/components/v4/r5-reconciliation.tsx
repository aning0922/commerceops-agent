'use client';

import {useEffect,useState,type FormEvent} from 'react';
import {R5ApiError,R5Client} from '../../lib/r5-client';
import {
  reconciliationAmount,reconciliationErrorText,reconciliationStateLabel,validateReconciliationInput,
} from '../../lib/r5-reconciliation.mjs';
import type {
  R5ReconciliationFailure,R5ReconciliationForm,R5ReconciliationReport,R5ReconciliationRow,
} from '../../lib/r5-types';
import {R5_EMPTY_RECONCILIATION_FORM} from '../../lib/r5-types';
import {Badge,Field,KV,Panel} from './r5-ui';
import styles from './r5.module.css';

function tone(state:string):'ok'|'warn'|'danger'{
  return state==='COMPLETE'?'ok':state==='PARTIAL'?'warn':'danger';
}

function LocatorList({title,tone:badgeTone,locators}:{
  title:string;tone:'warn'|'danger';locators:string[];
}){
  if(locators.length===0) return null;
  return <>
    <h4 className={styles.subhead}>{title}（{locators.length}）</h4>
    <ul className={styles.sourceList} aria-label={title}>
      {locators.map(locator=><li key={locator}>
        <Badge tone={badgeTone}>unexplained</Badge>
        <span className={styles.mono}>{locator}</span>
      </li>)}
    </ul>
  </>;
}

function RowCard({row}:{row:R5ReconciliationRow}){
  return <article className={styles.card} aria-label={`SKU ${row.sku_key}`}>
    <div className={styles.cardHead}>
      <h3 className={styles.mono}>{row.sku_key}</h3>
      <div className={styles.badges}>
        <Badge tone={tone(row.state)}>{row.state} · {reconciliationStateLabel(row.state)}</Badge>
      </div>
    </div>
    <dl className={styles.kvList}>
      <KV label="净销售">{reconciliationAmount(row.net_sales)}</KV>
      <KV label="平台费">{reconciliationAmount(row.marketplace_fees)}</KV>
      <KV label="商品成本">{reconciliationAmount(row.cogs)}</KV>
      <KV label="头程分摊">{reconciliationAmount(row.inbound_freight)}</KV>
      <KV label="贡献">{reconciliationAmount(row.contribution)}</KV>
    </dl>
    <LocatorList title="本行未解释差额" tone="warn" locators={row.unexplained}/>
    <h4 className={styles.subhead}>来源行（{row.sources.length}）</h4>
    <ul className={styles.sourceList} aria-label={`${row.sku_key} 来源`}>
      {row.sources.length===0&&<li className={styles.muted}>无来源行；该行仅由不可分摊批次解释。</li>}
      {row.sources.map(source=><li key={source.locator}>
        <Badge tone="neutral">{source.component}</Badge>
        <span>{source.amount}</span>
        <span className={styles.hint}>{source.basis}</span>
        <span className={styles.mono}>{source.locator}</span>
      </li>)}
    </ul>
  </article>;
}

/** Read-only reconciliation of committed imports. Renders only the strict client view; no amount
 *  is recomputed here and a null component is shown as UNKNOWN instead of 0. */
export function R5ReconciliationPanel({origin,sessionActive}:{
  origin:string|null;
  sessionActive:boolean;
}){
  const [client]=useState(()=>new R5Client(origin));
  const [form,setForm]=useState<R5ReconciliationForm>(R5_EMPTY_RECONCILIATION_FORM);
  const [issue,setIssue]=useState('');
  const [busy,setBusy]=useState(false);
  const [report,setReport]=useState<R5ReconciliationReport|null>(null);
  const [failure,setFailure]=useState<R5ReconciliationFailure|null>(null);

  useEffect(()=>{
    if(sessionActive) return;
    setReport(null);setFailure(null);setIssue('');
  },[sessionActive]);

  const update=(key:keyof R5ReconciliationForm,value:string)=>{
    setForm(current=>({...current,[key]:value}));
  };
  async function submit(event:FormEvent<HTMLFormElement>){
    event.preventDefault();
    const checked=validateReconciliationInput(form);
    if(!checked.ok){setIssue(checked.issue);return;}
    setIssue('');setBusy(true);setFailure(null);
    try{
      const result=await client.reconciliation(checked.value);
      setReport(result.report);
    }catch(error){
      setReport(null);
      setFailure(error instanceof R5ApiError
        ?{code:error.code,status:error.status,traceId:error.traceId}
        :{code:'NETWORK_REJECTED',status:0,traceId:null});
    }finally{setBusy(false);}
  }
  return <Panel title="只读对账（导入台账）" eyebrow="RECONCILIATION · READ ONLY">
    <p className={styles.muted}>选择店铺与期间，读取已提交的结算、成本与头程台账并按 SKU 对账。
      页面只渲染后端 <code>ReconciliationReport</code>：不重算金额，UNKNOWN 不显示为 0，也不写任何业务表。</p>
    <form className={styles.form} onSubmit={(event)=>void submit(event)} autoComplete="off">
      <div className={styles.formRow}>
        <Field label="后端店铺键 shop_key" htmlFor="r5-recon-shop"
          hint="该部署的 external_shop_key（示例部署为 shop-a）；服务端按会话复核店铺授权。">
          <input id="r5-recon-shop" value={form.shop_key} maxLength={32}
            placeholder="shop-a"
            onChange={(event)=>update('shop_key',event.target.value)} required/>
        </Field>
        <Field label="期间起（YYYY-MM-DD）" htmlFor="r5-recon-from">
          <input id="r5-recon-from" type="date" value={form.period_from}
            onChange={(event)=>update('period_from',event.target.value)} required/>
        </Field>
        <Field label="期间止（YYYY-MM-DD）" htmlFor="r5-recon-to">
          <input id="r5-recon-to" type="date" value={form.period_to}
            onChange={(event)=>update('period_to',event.target.value)} required/>
        </Field>
      </div>
      {issue&&<p role="alert" className={styles.fieldError}>{issue}</p>}
      <button className={styles.button} type="submit" disabled={!sessionActive||busy}>
        {busy?'读取中…':'读取对账'}
      </button>
    </form>

    {failure&&<div className={`${styles.notice} ${styles.noticeError}`}>
      <span role="alert">{reconciliationErrorText(failure.code)}</span>
      {failure.traceId&&<span className={styles.trace}>trace {failure.traceId}</span>}
      <span className={styles.hint}>错误码：{failure.code} · 仅只读请求，未发生业务写入。</span>
    </div>}

    {report&&<>
      <div className={styles.row}>
        <Badge tone={tone(report.state)}>{report.state} · {reconciliationStateLabel(report.state)}</Badge>
        <span className={styles.hint}>{report.shop_key} · {report.period_from} → {report.period_to} · {report.currency}</span>
      </div>
      <dl className={styles.kvList}>
        <KV label="净销售">{reconciliationAmount(report.contribution.net_sales)}</KV>
        <KV label="平台费">{reconciliationAmount(report.contribution.marketplace_fees)}</KV>
        <KV label="商品成本">{reconciliationAmount(report.contribution.cogs)}</KV>
        <KV label="头程分摊">{reconciliationAmount(report.contribution.inbound_freight_allocated)}</KV>
        <KV label="贡献">{reconciliationAmount(report.contribution.contribution)}</KV>
        <KV label="已知小计">{report.contribution.known_subtotal}</KV>
        <KV label="完整度">{report.contribution.completeness}</KV>
        <KV label="未知分量" mono>{report.contribution.unknown_components.join(' · ')||'—'}</KV>
        <KV label="规则版本" mono>{report.rules_version}</KV>
      </dl>
      <LocatorList title="报告级未解释差额" tone="warn" locators={report.unexplained}/>

      <h4 className={styles.subhead}>SKU 对账行（{report.rows.length}）</h4>
      {report.rows.length===0
        ?<p className={styles.muted}>该期间没有已提交的结算/成本/头程数据；空态不表示 0 成本。</p>
        :<ul className={styles.sourceList} aria-label="SKU 对账行">
          {report.rows.map(entry=><li key={entry.sku_key}><RowCard row={entry}/></li>)}
        </ul>}

      <h4 className={styles.subhead}>不可分摊批次（{report.unallocated.length}）</h4>
      {report.unallocated.length===0
        ?<p className={styles.muted}>本期没有被拒绝分摊的批次。</p>
        :<ul className={styles.sourceList} aria-label="不可分摊批次">
          {report.unallocated.map(entry=><li key={entry.shipment_id}>
            <Badge tone="danger">{entry.reason}</Badge>
            <span className={styles.mono}>{entry.shipment_id}</span>
            <span>{entry.mode}</span>
            <span>{reconciliationAmount(entry.amount)} {entry.currency}</span>
            <span className={styles.mono}>{entry.locator}</span>
            <span className={styles.hint}>涉及 SKU：{entry.sku_keys.join(' · ')}（金额未摊入任何 SKU）</span>
          </li>)}
        </ul>}
      <p className={styles.hint}>对账行与来源定位均来自后端；本页不提供确认、纠正或任何写操作。</p>
    </>}
  </Panel>;
}
