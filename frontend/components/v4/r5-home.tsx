'use client';

import {useState,type FormEvent} from 'react';
import type {R5Context,R5SessionInfo} from '../../lib/r5-types';
import {operatorShops} from '../../lib/r5-state';
import {Badge,KV,Notice,Panel} from './r5-ui';
import type {R5Notice} from './r5-ui';
import styles from './r5.module.css';

export function R5Home({origin,session,sessionState,context,contextState,busy,notice,onLogin,onLogout,onRefresh}:{
  origin:string|null;
  session:R5SessionInfo|null;
  sessionState:'checking'|'anon'|'active';
  context:R5Context|null;
  contextState:'idle'|'loading'|'error';
  busy:boolean;
  notice:R5Notice|null;
  onLogin:(login:string,password:string)=>Promise<boolean>;
  onLogout:()=>void;
  onRefresh:()=>void;
}){
  const [login,setLogin]=useState('');
  const [password,setPassword]=useState('');
  async function submit(event:FormEvent<HTMLFormElement>){
    event.preventDefault();
    const ok=await onLogin(login,password);
    setPassword('');
    if(ok) setLogin('');
  }
  const shops=operatorShops(context);
  return <main className={styles.main}>
    <header className={styles.hero}>
      <span className={styles.eyebrow}>COMMERCEOPS · R5 A5 · 最小 WEB 全链</span>
      <h1>从经营请求到人工确认，再到内部任务回读</h1>
      <p>本页只消费 A4 <code>/api/v5</code> 与现有 Web 会话；页面不计算事实、不保存权威状态。
        所有业务卡、回执与状态均来自服务端。</p>
      <div className={styles.heroActions}>
        {sessionState==='active'&&shops.length>0
          ?<a className={styles.button} href="/r5/session">进入主会话 →</a>
          :<span className={`${styles.button} ${styles.disabledLink}`} aria-disabled="true">进入主会话 →</span>}
        <a className={styles.secondary} href="/v4">查看 V4 演示</a>
      </div>
    </header>

    <Notice notice={notice}/>
    {!origin&&<div role="alert" className={`${styles.notice} ${styles.noticeError}`}>API 未配置：请设置 COMMERCEOPS_API_ORIGIN 与本地 transport。</div>}

    <div className={styles.homeGrid}>
      <Panel title="会话与身份" eyebrow="SESSION">
        {sessionState==='checking'&&<p className={styles.muted}>正在读取现有 Web 会话…</p>}
        {sessionState==='anon'&&<>
          <p className={styles.muted}>未检测到 <code>commerceops_session</code>。使用现有账号登录；
            A5 不创建新的身份或权限。</p>
          <form className={styles.form} onSubmit={(event)=>void submit(event)} autoComplete="off">
            <div className={styles.field}>
              <label htmlFor="r5-login">账号</label>
              <input id="r5-login" name="login" value={login} onChange={(event)=>setLogin(event.target.value)}
                required maxLength={100} autoComplete="username"/>
            </div>
            <div className={styles.field}>
              <label htmlFor="r5-password">密码</label>
              <input id="r5-password" name="password" type="password" value={password}
                onChange={(event)=>setPassword(event.target.value)} required autoComplete="current-password"/>
            </div>
            <button className={styles.button} type="submit" disabled={busy||!origin}>登录</button>
          </form>
        </>}
        {sessionState==='active'&&session&&<>
          <dl className={styles.kvList}>
            <KV label="principal_id" mono>{session.principal_id}</KV>
            <KV label="organization_id" mono>{session.organization_id}</KV>
            <KV label="auth_version" mono>{session.auth_version}</KV>
            <KV label="会话绝对到期（服务端）" mono>{session.absolute_expires_at}</KV>
            <KV label="会话空闲到期（服务端）" mono>{session.idle_expires_at}</KV>
          </dl>
          <div className={styles.row}>
            <button className={styles.secondary} type="button" disabled={busy||contextState==='loading'} onClick={onRefresh}>
              {contextState==='loading'?'刷新中…':'刷新上下文'}
            </button>
            <button className={styles.secondary} type="button" disabled={busy} onClick={onLogout}>退出</button>
          </div>
        </>}
      </Panel>

      <Panel title="授权店铺（服务端）" eyebrow="GRANTS">
        {sessionState!=='active'&&<p className={styles.muted}>登录后显示服务端授权店铺。</p>}
        {sessionState==='active'&&contextState==='error'&&<p className={styles.muted}>授权上下文暂不可用；请刷新上下文。</p>}
        {sessionState==='active'&&context&&<>
          {context.shops.length===0&&<p className={styles.muted}>当前身份没有授权店铺。</p>}
          <ul className={styles.shopList} aria-label="授权店铺">
            {context.shops.map(shop=><li key={`${shop.shop_id}-${shop.role}`} className={styles.shopItem}>
              <div>
                <strong className={styles.mono}>{shop.shop_id}</strong>
                <span className={styles.shopMeta}>{shop.timezone} · {shop.currency}</span>
              </div>
              <Badge tone={shop.role==='operator'?'ok':'neutral'}>{shop.role}</Badge>
            </li>)}
          </ul>
          {!shops.length&&<p className={styles.hint}>没有 operator 角色店铺：可查看，不能创建或确认草稿。</p>}
        </>}
      </Panel>

      <Panel title="模型与预算" eyebrow="BUDGET">
        <dl className={styles.kvList}>
          <KV label="模型 / Agent">未启用（G5 独立窗口 NOT_RUN）</KV>
          <KV label="模型预算">未启用；本页不显示未提供的数值</KV>
          <KV label="内部任务预算">由 A4 服务端审批链约束</KV>
          <KV label="页面权威状态">无：一切状态与数字来自 API</KV>
        </dl>
        <p className={styles.hint}>本页不会调用真实模型、平台或真实数据；主会话只登记人工请求。</p>
      </Panel>

      <Panel title="演示租户标记" eyebrow="DEMO">
        <p className={styles.muted}>草稿的 <code>demo_tenant</code> 由 A4 服务端按
          <code>business.v4_demo_tenants</code> 判定并持久化；卡片上按服务端值显示。</p>
        <p className={styles.hint}>V4 演示会话 cookie 限定 <code>/api/v4</code>，与 <code>/api/v5</code> 不互通；
          本页使用现有 Web 会话，不桥接两套会话。</p>
      </Panel>
    </div>
  </main>;
}
