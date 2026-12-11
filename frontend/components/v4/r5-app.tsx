'use client';

import {useCallback,useEffect,useRef,useState} from 'react';
import {R5ApiError,R5Client,modelNotEnabled} from '../../lib/r5-client';
import {R5SessionClient,R5SessionError} from '../../lib/r5-session';
import {
  draftBodyFromForm,draftReadyForDecision,errorMessage,identityKey,samePrincipal,scopeChange,stillCurrentInScope,validateDraftForm,
} from '../../lib/r5-state';
import {
  clearAllPending,clearPending,loadPending,savePending,type R5PendingRecord,
} from '../../lib/r5-pending';
import type {R5AgentFailure,R5AgentTurn,R5AgentTurnInput,R5Context,R5Draft,R5DraftForm,R5Lookup,R5Receipt,R5SessionInfo} from '../../lib/r5-types';
import {R5Home} from './r5-home';
import {R5Workspace} from './r5-workspace';
import type {R5Notice} from './r5-ui';

type SessionState='checking'|'anon'|'active';

export function R5App({origin,route}:{origin:string|null;route:'home'|'workspace'}){
  const [sessionClient]=useState(()=>new R5SessionClient(origin));
  const [api]=useState(()=>new R5Client(origin));
  const [session,setSession]=useState<R5SessionInfo|null>(null);
  const [sessionState,setSessionState]=useState<SessionState>('checking');
  const [context,setContext]=useState<R5Context|null>(null);
  const [contextState,setContextState]=useState<'idle'|'loading'|'error'>('idle');
  const [selectedShop,setSelectedShop]=useState('');
  const [draft,setDraft]=useState<R5Draft|null>(null);
  const [draftBusy,setDraftBusy]=useState(false);
  const [receipt,setReceipt]=useState<R5Receipt|null>(null);
  const [lookup,setLookup]=useState<R5Lookup|null>(null);
  const [pending,setPending]=useState<R5PendingRecord|null>(null);
  const [busy,setBusy]=useState(false);
  const [agentTurn,setAgentTurn]=useState<R5AgentTurn|null>(null);
  const [agentBusy,setAgentBusy]=useState(false);
  const [agentFailure,setAgentFailure]=useState<R5AgentFailure|null>(null);
  const [blockedDraft,setBlockedDraft]=useState<string|null>(null);
  const [notice,setNotice]=useState<R5Notice|null>(null);
  const contextRef=useRef<R5Context|null>(null);
  const selectedShopRef=useRef('');
  const contextSeq=useRef(0);
  const sessionRef=useRef<R5SessionInfo|null>(null);
  sessionRef.current=session;

  const resetLocal=useCallback((message:R5Notice|null,clearPendingRecords=true)=>{
    contextSeq.current++;
    if(clearPendingRecords){
      try{clearAllPending(sessionStorage);}catch{/* storage unavailable: nothing persisted */}
    }
    contextRef.current=null;selectedShopRef.current='';
    setSession(null);setSessionState('anon');setContext(null);setContextState('idle');
    setDraft(null);setReceipt(null);setLookup(null);setPending(null);
    setSelectedShop('');setDraftBusy(false);setBusy(false);setBlockedDraft(null);
    setAgentTurn(null);setAgentBusy(false);setAgentFailure(null);
    setNotice(message);
  },[]);

  // Session expiry/revocation clears the visible scope but keeps identity-scoped pending keys so the
  // original request key can still be reconciled read-only after re-login. Logout clears everything.
  const invalidateSession=useCallback((message:string)=>{
    resetLocal({kind:'error',message,trace:null},false);
  },[resetLocal]);

  const applyContext=useCallback((next:R5Context)=>{
    const change=scopeChange(contextRef.current,next,selectedShopRef.current||null);
    contextRef.current=next;
    setContext(next);
    if(change==='identity'){
      invalidateSession('身份或权限已变化，请重新登录');
      return;
    }
    if(change==='shop'){
      selectedShopRef.current='';
      setSelectedShop('');
      setDraft(null);setReceipt(null);setLookup(null);setBlockedDraft(null);
      setAgentTurn(null);setAgentFailure(null);
      setNotice({kind:'warning',message:'店铺授权已失效：已清空草稿、回执与本地选择',trace:null});
    }
  },[invalidateSession]);

  const refreshContext=useCallback(async(base:R5SessionInfo,mode:'auto'|'manual'):Promise<R5Context|null>=>{
    const seq=++contextSeq.current;
    if(mode==='manual') setContextState('loading');
    try{
      const next=await api.context();
      if(seq!==contextSeq.current) return null;
      if(next.principal.principal_id!==base.principal_id||next.principal.organization_id!==base.organization_id){
        invalidateSession('会话身份与上下文不一致，请重新登录');
        return null;
      }
      applyContext(next);
      setContextState('idle');
      return next;
    }catch(error){
      if(seq!==contextSeq.current) return null;
      if(error instanceof R5ApiError&&error.status===401){
        invalidateSession('会话已失效，请重新登录');
        return null;
      }
      if(error instanceof R5ApiError&&error.status===403){
        invalidateSession('当前身份无操作权限，已清空本地状态');
        return null;
      }
      setContextState('error');
      setNotice(error instanceof R5ApiError
        ?{kind:'error',message:errorMessage(error.code),trace:error.traceId}
        :{kind:'error',message:errorMessage('INVALID_RESPONSE'),trace:null});
      return null;
    }
  },[api,applyContext,invalidateSession]);

  const acceptSession=useCallback((value:R5SessionInfo)=>{
    setSession(value);
    setSessionState('active');
    setContextState('loading');
    void refreshContext(value,'auto');
  },[refreshContext]);

  useEffect(()=>{
    let cancelled=false;
    if(!origin){
      setSessionState('anon');
      setNotice({kind:'error',message:'API 未配置：无法读取 /api/v5',trace:null});
      return;
    }
    void (async()=>{
      try{
        const value=await sessionClient.session();
        if(!cancelled) acceptSession(value);
      }catch(error){
        if(cancelled) return;
        setSessionState('anon');
        if(!(error instanceof R5SessionError&&error.status===401))
          setNotice({kind:'error',message:errorMessage(error instanceof R5SessionError?error.code:'LOGIN_UNAVAILABLE'),trace:null});
      }
    })();
    return ()=>{cancelled=true;};
  },[origin,sessionClient,acceptSession]);

  useEffect(()=>{
    if(sessionState!=='active'||!session) return;
    const base=session;
    const run=()=>{if(document.hidden||!navigator.onLine)return;void refreshContext(base,'auto');};
    const timer=window.setInterval(run,15000);
    window.addEventListener('focus',run);
    document.addEventListener('visibilitychange',run);
    return ()=>{
      window.clearInterval(timer);
      window.removeEventListener('focus',run);
      document.removeEventListener('visibilitychange',run);
    };
  },[session,sessionState,refreshContext]);

  const identity=identityKey(context?.principal);
  useEffect(()=>{
    if(!identity||!selectedShop){setPending(null);return;}
    let record:R5PendingRecord|null=null;
    try{record=loadPending(sessionStorage,identity,selectedShop);}catch{record=null;}
    setPending(record);
  },[identity,selectedShop]);

  const login=useCallback(async(loginValue:string,password:string)=>{
    if(!origin||busy) return false;
    setBusy(true);setNotice(null);
    try{
      const csrf=await sessionClient.csrf();
      const value=await sessionClient.login(loginValue,password,csrf);
      setNotice(null);
      acceptSession(value);
      return true;
    }catch(error){
      const code=error instanceof R5SessionError?error.code:'LOGIN_UNAVAILABLE';
      setNotice({kind:'error',message:errorMessage(code),trace:null});
      return false;
    }finally{setBusy(false);}
  },[origin,busy,sessionClient,acceptSession]);

  const logout=useCallback(async()=>{
    const base=sessionRef.current;
    if(busy) return;
    setBusy(true);
    let confirmed=false;
    try{ if(base){ await sessionClient.logout(base.csrf_token); confirmed=true; } }
    catch{ /* local clear below always runs; server receipt is not required to clear */ }
    finally{
      resetLocal({kind:confirmed?'status':'warning',
        message:confirmed?'已退出；本地草稿、回执与未决记录已清空'
          :'本地已清空；服务端会话未能确认终止，请稍后只读核对。',
        trace:null},true);
    }
  },[busy,sessionClient,resetLocal]);

  const chooseShop=useCallback((id:string)=>{
    if(id===selectedShopRef.current) return;
    selectedShopRef.current=id;
    setSelectedShop(id);
    setDraft(null);setReceipt(null);setLookup(null);setPending(null);setBlockedDraft(null);
    setAgentTurn(null);setAgentFailure(null);
    setNotice(null);
  },[]);

  const readBack=useCallback(async(draftId:string,requestKey:string|null,expectedShop:string)=>{
    const stillInScope=()=>!!sessionRef.current&&selectedShopRef.current===expectedShop;
    try{
      const read=await api.draft(draftId);
      if(!stillInScope()||read.draft.shop_id!==expectedShop) return;
      setDraft(read.draft);
      if(requestKey){
        const result=await api.lookup(requestKey);
        if(!stillInScope()) return;
        setLookup(result.lookup);
      }
    }catch(error){
      if(error instanceof R5ApiError&&error.status===401){invalidateSession('会话已失效，请重新登录');return;}
      if(error instanceof R5ApiError&&error.status===403){invalidateSession('当前身份无操作权限，已清空本地状态');return;}
      setNotice(error instanceof R5ApiError
        ?{kind:'error',message:`已提交，但回读失败：${errorMessage(error.code)}`,trace:error.traceId}
        :{kind:'error',message:'已提交，但回读失败',trace:null});
    }
  },[api,invalidateSession]);

  const createDraft=useCallback(async(form:R5DraftForm)=>{
    const base=sessionRef.current,contextNow=contextRef.current,shop=selectedShopRef.current;
    if(!base||!contextNow||!shop||draftBusy) return {ok:false};
    const issue=validateDraftForm(form);
    if(issue) return {ok:false,issue};
    setDraftBusy(true);setNotice(null);
    try{
      const result=await api.createDraft(draftBodyFromForm(form,shop),base.csrf_token);
      const created=result.draft;
      const currentContext=contextRef.current;
      if(!sessionRef.current||!currentContext||
        created.principal_id!==currentContext.principal.principal_id||
        created.organization_id!==currentContext.principal.organization_id||
        created.shop_id!==selectedShopRef.current){
        setDraft(null);setReceipt(null);setLookup(null);
        setNotice({kind:'error',message:'草稿身份或店铺与当前上下文不一致，已清空',trace:result.trace_id});
        return {ok:false};
      }
      setDraft(created);setReceipt(null);setLookup(null);setBlockedDraft(null);
      setNotice({kind:'status',message:'服务端已生成草稿；请人工确认或拒绝。',trace:null});
      return {ok:true};
    }catch(error){
      if(error instanceof R5ApiError&&error.status===401){invalidateSession('会话已失效，请重新登录');return {ok:false};}
      if(error instanceof R5ApiError&&error.status===403){invalidateSession('当前身份无操作权限，已清空本地状态');return {ok:false};}
      setNotice(error instanceof R5ApiError
        ?{kind:'error',message:errorMessage(error.code),trace:error.traceId}
        :{kind:'error',message:errorMessage('NETWORK_REJECTED'),trace:null});
      return {ok:false};
    }finally{setDraftBusy(false);}
  },[api,draftBusy,invalidateSession]);

  const runAgentTurn=useCallback(async(input:R5AgentTurnInput)=>{
    const base=sessionRef.current,shopAtStart=selectedShopRef.current;
    if(!base||!shopAtStart||agentBusy) return;
    const basePrincipal={principal_id:base.principal_id,organization_id:base.organization_id,auth_version:base.auth_version};
    // A late turn must never repaint a different session/shop scope.
    const stillCurrent=()=>stillCurrentInScope({principal:basePrincipal,shop:shopAtStart},{
      principal:sessionRef.current
        ?{principal_id:sessionRef.current.principal_id,organization_id:sessionRef.current.organization_id,auth_version:sessionRef.current.auth_version}
        :null,
      shop:selectedShopRef.current,
      context:contextRef.current,
    });
    setAgentBusy(true);setAgentTurn(null);setAgentFailure(null);setNotice(null);
    try{
      const result=await api.agentTurn(input,base.csrf_token);
      if(!stillCurrent()) return;
      setAgentTurn(result.turn);
      const mode=result.turn.evidence_mode==='offline_stub'?'离线 Agent（确定性 stub，非真实模型）':'真实模型';
      setNotice({kind:'status',message:`Agent 运行结束：${result.turn.status}（${mode}）`,trace:result.trace_id});
    }catch(error){
      if(error instanceof R5ApiError&&error.status===401){invalidateSession('会话已失效，请重新登录');return;}
      if(error instanceof R5ApiError&&error.status===403){invalidateSession('当前身份无操作权限，已清空本地状态');return;}
      if(!stillCurrent()) return;
      const code=error instanceof R5ApiError?error.code:'NETWORK_REJECTED';
      setAgentFailure({
        code,status:error instanceof R5ApiError?error.status:0,
        traceId:error instanceof R5ApiError?error.traceId:null,
      });
      if(modelNotEnabled(error)){
        // The banner is the fixed "模型未启用" signal; no result or trace is fabricated.
        setNotice(null);
        return;
      }
      setNotice({kind:'error',message:errorMessage(code),trace:error instanceof R5ApiError?error.traceId:null});
    }finally{setAgentBusy(false);}
  },[api,agentBusy,invalidateSession]);

  const decide=useCallback(async(decision:'confirm'|'reject',reason:string|null)=>{
    const base=sessionRef.current,current=draft,shopAtStart=selectedShopRef.current;
    if(!base||!current||busy) return;
    const basePrincipal={principal_id:base.principal_id,organization_id:base.organization_id,auth_version:base.auth_version};
    // Late responses (after expiry, revocation or logout) must never repaint the new scope.
    const stillCurrent=()=>stillCurrentInScope({principal:basePrincipal,shop:shopAtStart},{
      principal:sessionRef.current
        ?{principal_id:sessionRef.current.principal_id,organization_id:sessionRef.current.organization_id,auth_version:sessionRef.current.auth_version}
        :null,
      shop:selectedShopRef.current,
      context:contextRef.current,
    });
    setBusy(true);setNotice(null);
    try{
      const freshContext=await api.context();
      if(!stillCurrent()) return;
      if(!samePrincipal(freshContext.principal,basePrincipal)){
        invalidateSession('会话身份与上下文不一致，请重新登录');
        return;
      }
      applyContext(freshContext);
      if(!stillCurrent()) return;
      const fresh=await api.draft(current.draft_id);
      if(!stillCurrent()) return;
      setDraft(fresh.draft);
      if(!draftReadyForDecision(fresh.draft,freshContext)){
        setNotice({kind:'error',message:'草稿或权限已变化，请核对后重试',trace:null});
        return;
      }
      const key=identityKey(freshContext.principal);
      if(!key){invalidateSession('会话身份不可验证');return;}
      const record:R5PendingRecord={
        request_key:crypto.randomUUID(),draft_id:fresh.draft.draft_id,shop_id:fresh.draft.shop_id,
        identity:key,decision,expected_facts_hash:fresh.draft.facts_hash,
        expected_version:fresh.draft.plan_version,reason:reason??null,
      };
      if(!savePending(sessionStorage,key,record.shop_id,record)){
        setNotice({kind:'error',message:'无法安全登记原请求键，未提交',trace:null});
        return;
      }
      setPending(record);setReceipt(null);setLookup(null);
      let response;
      try{
        response=await api.confirm(fresh.draft.draft_id,{
          schema_version:'r5-action-draft-v1',
          draft_id:fresh.draft.draft_id,
          request_key:record.request_key,
          expected_facts_hash:fresh.draft.facts_hash,
          expected_version:fresh.draft.plan_version,
          decision,
          ...(reason?{reason}:{}),
        },base.csrf_token);
      }catch(error){
        if(error instanceof R5ApiError&&error.outcome==='rejected'){
          clearPending(sessionStorage,key,record.shop_id);setPending(null);
          if(error.status===401){invalidateSession('会话已失效，请重新登录');return;}
          if(error.status===403){invalidateSession('当前身份无操作权限，已清空本地状态');return;}
          if(!stillCurrent()) return;
          if(error.code==='DRAFT_EXPIRED') setBlockedDraft(current.draft_id);
          await readBack(fresh.draft.draft_id,null,shopAtStart);
          setNotice({kind:'error',message:errorMessage(error.code),trace:error.traceId});
          return;
        }
        setNotice({kind:'error',message:errorMessage('NETWORK_UNKNOWN'),trace:error instanceof R5ApiError?error.traceId:null});
        return;
      }
      if(!stillCurrent()){
        // The server may already have committed; preserve the original key for a read-only lookup
        // instead of painting the old shop's receipt into the new scope.
        setNotice({kind:'warning',message:'身份或店铺已变化：本次确认结果未显示；原请求键已保留，请切回原店铺后只读核对。',trace:response.trace_id});
        return;
      }
      clearPending(sessionStorage,key,record.shop_id);setPending(null);
      setReceipt(response.receipt);
      await readBack(fresh.draft.draft_id,response.receipt.request_key,shopAtStart);
      setNotice({kind:'status',message:'已提交并由服务端回读草稿与回执。',trace:null});
    }catch(error){
      if(error instanceof R5ApiError&&error.status===401){invalidateSession('会话已失效，请重新登录');return;}
      if(error instanceof R5ApiError&&error.status===403){invalidateSession('当前身份无操作权限，已清空本地状态');return;}
      if(!stillCurrent()) return;
      setNotice(error instanceof R5ApiError
        ?{kind:'error',message:errorMessage(error.code),trace:error.traceId}
        :{kind:'error',message:errorMessage('INVALID_RESPONSE'),trace:null});
    }finally{setBusy(false);}
  },[api,busy,applyContext,invalidateSession,readBack,draft]);

  const lookupPending=useCallback(async()=>{
    const base=sessionRef.current,record=pending;
    if(!base||!record||busy) return;
    const stillInScope=()=>!!sessionRef.current&&selectedShopRef.current===record.shop_id;
    setBusy(true);
    try{
      const result=await api.lookup(record.request_key);
      if(!stillInScope()) return;
      setLookup(result.lookup);
      if(result.lookup.status==='UNKNOWN'){
        setNotice({kind:'status',message:'原操作仍为未知；未重复提交，请稍后再核对。',trace:null});
        return;
      }
      clearPending(sessionStorage,record.identity,record.shop_id);setPending(null);
      if(result.lookup.receipt){
        setReceipt(result.lookup.receipt);
        await readBack(result.lookup.receipt.draft_id,null,record.shop_id);
      }
      setNotice({kind:'status',message:`原操作已核对：${result.lookup.status}`,trace:null});
    }catch(error){
      if(error instanceof R5ApiError&&error.status===401){invalidateSession('会话已失效，请重新登录');return;}
      if(error instanceof R5ApiError&&error.status===403){invalidateSession('当前身份无操作权限，已清空本地状态');return;}
      setNotice(error instanceof R5ApiError
        ?{kind:'error',message:errorMessage(error.code),trace:error.traceId}
        :{kind:'error',message:errorMessage('INVALID_RESPONSE'),trace:null});
    }finally{setBusy(false);}
  },[api,pending,busy,invalidateSession,readBack]);

  const reRead=useCallback(async()=>{
    const current=draft,shop=selectedShopRef.current;
    if(!current||!shop||busy) return;
    setBusy(true);
    try{ await readBack(current.draft_id,receipt?.request_key??null,shop); }
    finally{setBusy(false);}
  },[draft,receipt,busy,readBack]);

  const clearDraft=useCallback(()=>{
    setDraft(null);setReceipt(null);setLookup(null);setBlockedDraft(null);
    setNotice({kind:'status',message:'已清空本页草稿与回执；服务端草稿仍在 TTL 内，可重新创建。',trace:null});
  },[]);

  const refresh=useCallback(()=>{
    const base=sessionRef.current;
    if(!base||busy) return;
    void refreshContext(base,'manual');
  },[refreshContext,busy]);

  if(route==='workspace'&&sessionState==='active'&&session){
    return <R5Workspace
      session={session} origin={origin} context={context} contextState={contextState}
      selectedShop={selectedShop} onSelectShop={chooseShop}
      draft={draft} draftBusy={draftBusy} receipt={receipt} lookup={lookup} pending={pending}
      agentTurn={agentTurn} agentBusy={agentBusy} agentFailure={agentFailure} onAgentTurn={runAgentTurn}
      busy={busy} notice={notice}
      blocked={blockedDraft!==null&&blockedDraft===draft?.draft_id}
      onCreate={createDraft} onDecide={decide} onLookupPending={lookupPending}
      onReRead={reRead} onClearDraft={clearDraft} onLogout={()=>void logout()} onRefresh={refresh}/>;
  }
  return <R5Home
    origin={origin} session={session} sessionState={sessionState}
    context={context} contextState={contextState} busy={busy} notice={notice}
    onLogin={login} onLogout={()=>void logout()} onRefresh={refresh}/>;
}
