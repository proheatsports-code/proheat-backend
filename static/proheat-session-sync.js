'use strict';
(() => {
  if(window.proheatSessionSync||!['www.proheatsports.com','proheatsports.com'].includes(location.hostname))return;
  const POOLS='https://backend-production-3cdc2.up.railway.app';
  const PAIR='proheat_session_pair_v1',SIGNAL='proheat_logout_214_3',MANUAL='proheat_manual_logout';
  const isPools=location.pathname.startsWith('/quinielas');
  const read=()=>({native:localStorage.getItem('token')||'',pools:localStorage.getItem('proheat_quinielas_token')||'',logout:localStorage.getItem(SIGNAL)||'',manual:localStorage.getItem(MANUAL)==='1'});
  let seen=read(),ui=isPools?seen.pools:seen.native,busy=false,queued=false,reloading=false;
  let incoming=new Set(),pending=false,retryAt=0,requestEpoch=0,requestController=null;
  const hash=async value=>value?Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(value)))).map(x=>x.toString(16).padStart(2,'0')).join(''):'';
  async function marks(s){return {native:await hash(s.native),pools:await hash(s.pools)};}
  function pair(){try{return JSON.parse(localStorage.getItem(PAIR)||'null');}catch{return null;}}
  function same(a,b){return a.native===b.native&&a.pools===b.pools&&a.logout===b.logout&&a.manual===b.manual;}
  function notice(text){
    let box=document.getElementById('proheatSessionNotice');
    if(!text){box?.remove();return;}
    if(!box){box=document.createElement('p');box.id='proheatSessionNotice';box.setAttribute('role','status');box.style.cssText='margin:12px;padding:14px;border:1px solid #c67b20;border-radius:10px;background:#15110b;color:#ffe0a0;font:14px/1.5 Arial,sans-serif';(document.querySelector('.ph-network-nav')||document.querySelector('header')||document.body.firstElementChild)?.after(box);}
    box.textContent=text;
  }
  function refreshUI(){
    const current=read(),next=isPools?current.pools:current.native;
    if(next!==ui&&!reloading){reloading=true;location.reload();}
  }
  function remember(s,options={}){
    seen=s;
    if(options.own)ui=isPools?s.pools:s.native;
  }
  function queueRevocation(token){
    if(!token)return;
    let tokens=[];try{tokens=JSON.parse(localStorage.getItem('proheat_pending_logouts')||'[]');}catch{}
    localStorage.setItem('proheat_pending_logouts',JSON.stringify([...new Set([...tokens,token])]));
  }
  async function revokePending(){
    let tokens=[];try{tokens=JSON.parse(localStorage.getItem('proheat_pending_logouts')||'[]');}catch{}
    for(const token of tokens){
      try{
        const r=await fetch('/auth/logout',{method:'POST',headers:{Authorization:'Bearer '+token},keepalive:true,redirect:'error'});
        if(r.ok||r.status===401){let remaining=[];try{remaining=JSON.parse(localStorage.getItem('proheat_pending_logouts')||'[]');}catch{}localStorage.setItem('proheat_pending_logouts',JSON.stringify(remaining.filter(t=>t!==token)));}
      }catch{}
    }
  }
  function clearAll(old,signal=false){
    requestEpoch++;requestController?.abort();
    queueRevocation(old.native||seen.native);
    localStorage.setItem(MANUAL,'1');
    for(const key of ['token','user_id','user_name','user_email','proheat_quinielas_token',PAIR])localStorage.removeItem(key);
    if(signal)localStorage.setItem(SIGNAL,JSON.stringify({version:1,source:isPools?'quinielas':'home',id:crypto.randomUUID()}));
    seen=read();incoming.clear();retryAt=0;notice('');
    void revokePending();refreshUI();
  }
  function signalChanged(a,b){
    if(a.logout===b.logout)return false;
    try{const d=JSON.parse(b.logout);return d.version===1&&['home','quinielas'].includes(d.source)&&typeof d.id==='string';}catch{return false;}
  }
  async function exchange(direction,s){
    const epoch=requestEpoch;
    const controller=new AbortController();requestController=controller;
    const timeout=setTimeout(()=>controller.abort(),20000);
    let r,data={};
    try{r=await fetch(direction==='native'?POOLS+'/auth/proheat-session':'/auth/central',{
      method:'POST',redirect:'error',signal:controller.signal,
      headers:direction==='native'?{'Content-Type':'application/json'}:{Authorization:'Bearer '+s.pools},
      ...(direction==='native'?{body:JSON.stringify({token:s.native})}:{})
    });
    try{data=await r.json();}catch{}
    }finally{clearTimeout(timeout);if(requestController===controller)requestController=null;}
    if(epoch!==requestEpoch||!same(read(),s)){
      if(direction==='pools'&&r.ok&&data.token){queueRevocation(data.token);void revokePending();}
      return false;
    }
    if(!r.ok){
      retryAt=Date.now()+(r.status>=500?30000:60000);
      const reason=typeof data.detail==='string'?data.detail:'';
      const message=r.status===409?'Tu cuenta necesita estar vinculada con Quinielas. '+reason:r.status===401||r.status===403?'No se pudo conectar la sesión con la otra sección. '+reason:'La sincronización de sesión no está disponible por el momento. Se reintentará.';
      if(direction==='native')localStorage.removeItem('proheat_quinielas_token');
      else for(const key of ['token','user_id','user_name','user_email'])localStorage.removeItem(key);
      const after=read(),m=await marks(after);
      if(!same(read(),after))return false;
      localStorage.setItem(PAIR,JSON.stringify({v:1,...m,logout:after.logout,id:crypto.randomUUID(),failed:true,retryAt,reason:message}));
      remember(after);incoming.clear();notice(message);refreshUI();
      return false;
    }
    const token=direction==='native'?data.access_token:data.token;
    if(typeof token!=='string'||!token||direction==='pools'&&!data.user_id){retryAt=Date.now()+30000;notice('La otra sección no devolvió una sesión válida.');return false;}
    // Native session responses are checked by the existing backend; roles are never inferred here.
    if(direction==='native')localStorage.setItem('proheat_quinielas_token',token);
    else{
      for(const [key,value] of Object.entries({token,user_id:data.user_id,user_name:data.name||'',user_email:data.email||''}))localStorage.setItem(key,String(value));
    }
    localStorage.removeItem(MANUAL);
    const after=read(),m=await marks(after);
    if(!same(read(),after))return false;
    localStorage.setItem(PAIR,JSON.stringify({v:1,...m,logout:after.logout,id:crypto.randomUUID()}));
    remember(after);incoming.clear();retryAt=0;notice('');refreshUI();
    return true;
  }
  async function syncLocked(){
    let s=read();
    // Explicit sign-out wins over any in-flight exchange. Expired tokens can be renewed.
    if(signalChanged(seen,s)||(!seen.manual&&s.manual)){
      clearAll({...seen,native:s.native||seen.native});return;
    }
    const nChanged=s.native!==seen.native,qChanged=s.pools!==seen.pools;
    // A fresh login in this document already updates its own UI. Imported sessions need a reload.
    const ownPoolsLogin=qChanged&&s.pools&&!incoming.has('pools');
    const ownNativeLogin=nChanged&&s.native&&!incoming.has('native');
    if(s.manual&&(ownPoolsLogin||ownNativeLogin)){localStorage.removeItem(MANUAL);s=read();}
    if(s.manual&&!ownPoolsLogin&&!ownNativeLogin){
      if(s.native||s.pools)clearAll(s,true);
      remember(read());return;
    }
    if(!s.native&&!s.pools){remember(s);incoming.clear();return;}
    const m=await marks(s);if(!same(read(),s))return;
    const p=pair();
    if(p?.v===1&&p.native===m.native&&p.pools===m.pools&&p.logout===s.logout){
      if(p.failed)notice(p.reason||'No se pudo conectar la sesión con la otra sección.');
      if(!p.failed||Date.now()<(p.retryAt||0)){remember(s);incoming.clear();refreshUI();return;}
    }
    if((isPools?qChanged:nChanged)&&!incoming.has(isPools?'pools':'native'))ui=isPools?s.pools:s.native;
    if(Date.now()<retryAt){remember(s);return;}
    let direction;
    if(ownPoolsLogin)direction='pools';
    else if(ownNativeLogin)direction='native';
    else if(p?.v===1&&p.native===m.native&&p.pools!==m.pools&&s.pools)direction='pools';
    else direction=s.native?'native':'pools';
    remember(s);
    try{await exchange(direction,s);}catch{if(same(read(),s)){retryAt=Date.now()+30000;notice('No se pudo conectar la sesión. Se reintentará cuando vuelva la conexión.');}}
  }
  async function sync(){
    if(busy){pending=true;return;}
    busy=true;
    try{
      if(navigator.locks?.request)await navigator.locks.request('proheat-session-sync-v1',syncLocked);
      else await syncLocked();
    }finally{busy=false;if(pending){pending=false;schedule();}}
  }
  function schedule(){if(queued)return;queued=true;setTimeout(()=>{queued=false;void sync();},160);}
  window.addEventListener('storage',e=>{
    if(e.storageArea&&e.storageArea!==localStorage)return;
    if(e.key==='token')incoming.add('native');
    if(e.key==='proheat_quinielas_token')incoming.add('pools');
    if([SIGNAL,'token','proheat_quinielas_token',PAIR,MANUAL].includes(e.key)){
      if(e.key===SIGNAL){const s=read();if(signalChanged(seen,s))clearAll({...seen,native:s.native||seen.native});}
      schedule();
    }
  });
  window.addEventListener('online',()=>{retryAt=0;void revokePending();schedule();});
  window.addEventListener('pageshow',schedule);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)schedule();});
  setInterval(()=>{if(!document.hidden)schedule();},800);
  window.proheatSessionSync={sync,logout:()=>clearAll(read(),true)};
  void revokePending();schedule();
})();
