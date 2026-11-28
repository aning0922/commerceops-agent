'use client';

import type {ReactNode} from 'react';
import styles from './r5.module.css';

export type R5Notice={kind:'status'|'error'|'warning';message:string;trace:string|null};

export function Notice({notice}:{notice:R5Notice|null}){
  if(!notice) return null;
  const role=notice.kind==='error'?'alert':'status';
  return <div role={role} aria-live={notice.kind==='error'?undefined:'polite'}
    className={`${styles.notice} ${notice.kind==='error'?styles.noticeError:notice.kind==='warning'?styles.noticeWarning:''}`}>
    <span>{notice.message}</span>
    {notice.trace&&<span className={styles.trace}>trace {notice.trace}</span>}
  </div>;
}

export function Badge({tone='neutral',children}:{tone?:'neutral'|'ok'|'warn'|'danger'|'demo';children:ReactNode}){
  return <span className={`${styles.badge} ${styles[`badge_${tone}`]}`}>{children}</span>;
}

export function Field({label,htmlFor,hint,children}:{label:string;htmlFor:string;hint?:string;children:ReactNode}){
  return <div className={styles.field}>
    <label htmlFor={htmlFor}>{label}</label>
    {children}
    {hint&&<p className={styles.hint}>{hint}</p>}
  </div>;
}

export function KV({label,children,mono=false}:{label:string;children:ReactNode;mono?:boolean}){
  return <div className={styles.kv}>
    <dt>{label}</dt>
    <dd className={mono?styles.mono:undefined}>{children}</dd>
  </div>;
}

export function Panel({title,eyebrow,children,id}:{title:string;eyebrow?:string;children:ReactNode;id?:string}){
  return <section className={styles.panel} id={id} aria-label={title}>
    {eyebrow&&<span className={styles.eyebrow}>{eyebrow}</span>}
    <h2>{title}</h2>
    {children}
  </section>;
}

export function StatusPill({status}:{status:string}){
  const tone=status==='confirmed'?'ok':status==='rejected'||status==='expired'?'danger':status==='draft'?'warn':'neutral';
  return <Badge tone={tone}>{status}</Badge>;
}
