/* ProHeat PWA v1. Same-origin navigation; original sessions and permissions. */
'use strict';
(()=>{
 if(window.proheatAppInstalled)return;window.proheatAppInstalled=true;
 const $=id=>document.getElementById(id);
 const paths={home:'/app/',connect:'/comunidad/',analysis:'/?vista=clasica#free-picks',pools:'/quinielas/',profile:'/comunidad/?ph_app=perfil'};
 const page=location.pathname.startsWith('/app')?'home':location.pathname.startsWith('/comunidad')?'connect':location.pathname.startsWith('/quinielas')?'pools':'analysis';
 let installCompleted=false,relatedInstalled=false,installationEpoch=0,noticeClosed=false,redirected=false;
 const installed=()=>installCompleted||relatedInstalled||matchMedia('(display-mode: standalone)').matches||navigator.standalone===true;
 document.body.classList.add('ph-app-enabled');
 const iconPaths={home:'M3 10 12 3 21 10 M5 9v12h5v-7h4v7h5V9',connect:'M4 4h16v12H9l-5 5V4 M8 8h8 M8 12h5',analysis:'M4 20V4 M4 20h17 M8 16v-4 M13 16V8 M18 16V5',pools:'M8 3h8v7a4 4 0 0 1-8 0V3 M8 5H4v3a4 4 0 0 0 4 4 M16 5h4v3a4 4 0 0 1-4 4 M12 14v5 M8 21h8',profile:'M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0 M4 21v-2a8 8 0 0 1 16 0v2'};
 const nav=document.createElement('nav');nav.className='ph-app-bottom-nav';nav.setAttribute('aria-label','Aplicación ProHeat Sports');
 for(const [key,label] of [['home','Inicio'],['connect','Connect'],['analysis','Análisis'],['pools','Quinielas'],['profile','Mi perfil']]){
  const a=document.createElement('a');a.href=paths[key];a.dataset.appPage=key;
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');
  const path=document.createElementNS('http://www.w3.org/2000/svg','path');path.setAttribute('d',iconPaths[key]);svg.append(path);
  const text=document.createElement('span');text.textContent=label;a.append(svg,text);if(key===page)a.setAttribute('aria-current','page');nav.append(a);
 }
 document.body.append(nav);
 function openOwnProfile(){
  const account=$('accountButton');
  if(page!=='connect'||!account||account.hidden||account.closest('[hidden]'))return false;
  account.click();return true;
 }
 const profileLink=nav.querySelector('[data-app-page="profile"]');
 profileLink.addEventListener('click',event=>{if(openOwnProfile()){event.preventDefault();for(const a of nav.querySelectorAll('a'))a.removeAttribute('aria-current');profileLink.setAttribute('aria-current','page');}});
 function consumeProfileIntent(){
  const url=new URL(location.href);
  if(url.searchParams.get('ph_app')!=='perfil'||!openOwnProfile())return;
  url.searchParams.delete('ph_app');history.replaceState(history.state,'',url.pathname+url.search+url.hash);
  for(const a of nav.querySelectorAll('a'))a.removeAttribute('aria-current');profileLink.setAttribute('aria-current','page');
 }
 document.addEventListener('community-ready',consumeProfileIntent);
 // The ready event precedes Connect's account-button reveal; wait for that reveal.
 if(page==='connect'){
  let queued=false;
  new MutationObserver(()=>{if(queued)return;queued=true;queueMicrotask(()=>{queued=false;consumeProfileIntent();});}).observe(document.body,{subtree:true,attributes:true,attributeFilter:['hidden']});
  consumeProfileIntent();
  $('profileDialog')?.addEventListener('close',()=>{profileLink.removeAttribute('aria-current');nav.querySelector('[data-app-page="connect"]')?.setAttribute('aria-current','page');});
 }
 function keyboard(){
  const el=document.activeElement,typing=el&&['INPUT','TEXTAREA','SELECT'].includes(el.tagName);
  document.body.classList.toggle('ph-app-keyboard-open',Boolean(typing&&window.visualViewport&&innerHeight-visualViewport.height>150));
 }
 window.visualViewport?.addEventListener('resize',keyboard);document.addEventListener('focusin',keyboard);document.addEventListener('focusout',()=>setTimeout(keyboard,120));
 let promptEvent=null;
 function installedDestination(){
  if(!installed())return;
  if(page==='home'&&!redirected){redirected=true;location.replace('/comunidad/');return;}
  if(page!=='connect'||noticeClosed)return;
  let box=$('phAppInstalledNotice');
  if(!box){
   box=document.createElement('aside');box.id='phAppInstalledNotice';box.className='ph-app-installed-notice';box.setAttribute('role','status');
   const message=document.createElement('p');message.textContent='ProHeat ya está instalada. Continúa en Connect o abre la app desde su icono.';
   const close=document.createElement('button');close.type='button';close.textContent='Cerrar';close.setAttribute('aria-label','Cerrar aviso de aplicación instalada');
   close.addEventListener('click',()=>{noticeClosed=true;box.hidden=true;});box.append(message,close);document.body.append(box);
  }box.hidden=false;
 }
 function installState(){
  const status=$('phAppInstallState');if(!status)return;
  status.textContent=installed()?'ProHeat ya está instalada. Puedes continuar en Connect o abrirla desde su icono.':promptEvent?'Tu navegador ofrece instalación directa. Pulsa Instalar aplicación.':'Si abriste este sitio desde otra aplicación, usa su menú para abrirlo en Chrome. Si no aparece una ventana de instalación, sigue los pasos siguientes.';
 }
 function help(){installState();const box=$('phAppInstallHelp');if(box){box.open=true;box.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'nearest'});}}
 function installButtons(){
  for(const button of document.querySelectorAll('.ph-app-install')){button.hidden=false;button.textContent=installed()?'Continuar a Connect':promptEvent?'Instalar aplicación':'Instalar ProHeat';}
  installState();const notice=$('phAppInstalledNotice');if(notice&&!installed())notice.hidden=true;
 }
 async function checkInstallation(){
  const epoch=++installationEpoch;
  if(typeof navigator.getInstalledRelatedApps==='function'&&window.isSecureContext){
   try{
    const apps=await navigator.getInstalledRelatedApps();
    if(epoch!==installationEpoch)return;
    const manifestURL=new URL('/proheat-app.webmanifest',location.origin).href;
    const appID=new URL('/app/',location.origin).href;
    relatedInstalled=Array.isArray(apps)&&apps.some(app=>{
     if(app.platform!=='webapp')return false;
     // Only this PWA can confirm installation; never infer it from another app.
     try{return (app.id?new URL(app.id,location.origin).href===appID:false)||(app.url?new URL(app.url,location.origin).href===manifestURL:false);}catch{return false;}
    });
   }catch{if(epoch!==installationEpoch)return;relatedInstalled=false;}
  }
  installButtons();installedDestination();
 }
 window.addEventListener('beforeinstallprompt',event=>{event.preventDefault();installationEpoch++;installCompleted=false;relatedInstalled=false;promptEvent=event;installButtons();});
 window.addEventListener('appinstalled',()=>{installationEpoch++;installCompleted=true;promptEvent=null;installButtons();installedDestination();});
 for(const button of document.querySelectorAll('.ph-app-install'))button.addEventListener('click',async()=>{
  if(installed()){location.assign('/comunidad/');return;}
  if(!promptEvent){help();return;}
  const event=promptEvent;promptEvent=null;button.disabled=true;
  try{await event.prompt();await event.userChoice;}catch{help();}finally{button.disabled=false;installButtons();}
 });installButtons();installedDestination();void checkInstallation();
 window.addEventListener('pageshow',()=>void checkInstallation());
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)void checkInstallation();});
 matchMedia('(display-mode: standalone)').addEventListener?.('change',()=>{installButtons();installedDestination();});
 $('phAppCopyInstallLink')?.addEventListener('click',async()=>{
  const status=$('phAppCopyStatus');
  try{if(!navigator.clipboard?.writeText)throw Error('Unavailable');await navigator.clipboard.writeText('https://www.proheatsports.com/app/');if(status)status.textContent='Enlace copiado. Pégalo en Chrome o Safari para instalar ProHeat.';}
  catch{if(status)status.textContent='Puedes copiar el enlace que aparece arriba y abrirlo directamente en Chrome o Safari.';}
 });
 const accountStatus=$('phAppAccountStatus');let authEpoch=0,authController=null;
 function storedToken(){try{return localStorage.getItem('proheat_manual_logout')==='1'?'':localStorage.getItem('token')||'';}catch{return '';}}
 async function refreshAccount(){
  if(!accountStatus)return;
  const epoch=++authEpoch;authController?.abort();const token=storedToken();
  accountStatus.textContent='Puedes entrar con tu cuenta actual de ProHeat Sports.';
  if(!token)return;
  const controller=new AbortController();authController=controller;const timeout=setTimeout(()=>controller.abort(),10000);
  try{
   const response=await fetch('/auth/me',{headers:{Authorization:'Bearer '+token},cache:'no-store',redirect:'error',signal:controller.signal});
   if(epoch!==authEpoch||token!==storedToken())return;
   if(response.status===401||response.status===403){accountStatus.textContent='Inicia sesión nuevamente para acceder a tu cuenta.';return;}
   if(!response.ok)throw Error('Connection');
   const data=await response.json();if(epoch!==authEpoch||token!==storedToken())return;
   accountStatus.textContent=data.user_id?`Hola, ${data.name||'bienvenido'}. Puedes continuar con tu cuenta actual.`:'Inicia sesión para continuar.';
  }catch{if(epoch===authEpoch&&token===storedToken())accountStatus.textContent='No pudimos comprobar tu sesión. Revisa tu conexión o entra a Connect.';}
  finally{clearTimeout(timeout);}
 }
 window.addEventListener('storage',event=>{if(['token','proheat_manual_logout','proheat_logout_214_3'].includes(event.key))void refreshAccount();});
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)void refreshAccount();});window.addEventListener('pageshow',()=>void refreshAccount());
 window.addEventListener('pagehide',()=>{authEpoch++;authController?.abort();});void refreshAccount();
 function showUpdate(registration){
  if(!registration.waiting||$('phAppUpdate'))return;
  const box=document.createElement('aside');box.id='phAppUpdate';box.className='ph-app-update';box.setAttribute('role','status');
  const p=document.createElement('p');p.textContent='Hay una actualización de ProHeat. Guarda tus cambios antes de actualizar.';
  const button=document.createElement('button');button.type='button';button.textContent='Actualizar aplicación';
  button.addEventListener('click',()=>{if(registration.waiting){window.proheatAppUpdateRequested=true;button.disabled=true;registration.waiting.postMessage({type:'PH_APP_ACTIVATE'});}});box.append(p,button);document.body.append(box);
 }
 if('serviceWorker' in navigator&&window.isSecureContext){
  navigator.serviceWorker.addEventListener('controllerchange',()=>{if(window.proheatAppUpdateRequested)location.reload();});
  (async()=>{
   const registrations=await navigator.serviceWorker.getRegistrations();
   const rootScope=new URL('/',location.origin).href;
   const collision=registrations.some(reg=>reg.scope===rootScope&&[reg.active,reg.waiting,reg.installing].some(worker=>worker&&new URL(worker.scriptURL).pathname!=='/proheat-app-sw.js'));
   if(collision)return; // Never replace a service worker owned by another feature.
   const reg=await navigator.serviceWorker.register('/proheat-app-sw.js',{scope:'/',updateViaCache:'none'});showUpdate(reg);
   reg.addEventListener('updatefound',()=>{const worker=reg.installing;worker?.addEventListener('statechange',()=>{if(worker.state==='installed'&&navigator.serviceWorker.controller)showUpdate(reg);});});
  })().catch(()=>{ /* Navigation remains usable if installation is unavailable. */ });
 }
})();
