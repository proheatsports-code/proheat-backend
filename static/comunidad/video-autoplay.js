'use strict';
(()=>{
 const states=new Map(),autoPauses=new WeakSet(),completed=new Set();let target=null,epoch=0;
 function pause(v){if(!v.paused){autoPauses.add(v);v.pause();}}
 function remove(v){pause(v);v.removeAttribute('src');v.load();states.delete(v);observer?.unobserve(v);}
 async function activate(v,s){
  if(s.loading||s.userPaused||s.blocked||completed.has(v.dataset.autoVideo))return;
  if(!v.src){s.loading=true;const generation=epoch;try{const url=await mediaUrl(v.dataset.autoVideo);if(generation!==epoch||!v.isConnected||!states.has(v))return;v.src=url;v.preload='metadata';}catch(e){if(e.name!=='AbortError'&&v.isConnected){s.blocked=true;v.setAttribute('aria-label','Video no disponible. Actualiza el feed para reintentar.');}}finally{s.loading=false;}}
  if(target!==v||document.hidden||!v.isConnected||!v.src||s.userPaused||s.blocked)return;
  v.muted=true;
  try{await v.play();if(target!==v||document.hidden||!v.isConnected)pause(v);}catch{s.blocked=true;v.setAttribute('aria-label','Pulsa reproducir para ver el video.');}
 }
 function choose(){
  let best=null,ratio=0;
  if(!document.hidden)for(const [v,s] of states){if(v.isConnected&&s.ratio>=.5&&!completed.has(v.dataset.autoVideo)&&s.ratio>ratio){best=v;ratio=s.ratio;}}
  const changed=target!==best;target=best;
  for(const [v,s]of states){if(v!==best)pause(v);else if(changed||(!s.loading&&v.paused&&!s.userPaused&&!s.blocked))void activate(v,s);}
 }
 const observer=typeof IntersectionObserver==='function'?new IntersectionObserver(entries=>{
  for(const e of entries){const s=states.get(e.target);if(!s)continue;s.ratio=e.isIntersecting?e.intersectionRatio:0;if(s.ratio<.5){s.userPaused=false;s.blocked=false;}}
  choose();
 },{threshold:[0,.5,.75,1]}):null;
 function scan(root=document){
  for(const v of [...states.keys()])if(!v.isConnected)remove(v);
  for(const v of root.querySelectorAll('video[data-auto-video]')){
   if(states.has(v))continue;const s={ratio:0,loading:false,userPaused:false,blocked:false};states.set(v,s);v.muted=true;v.defaultMuted=true;v.playsInline=true;
   if(v.dataset.restrictDownload==='true'){v.setAttribute('controlsList','nodownload');v.addEventListener('contextmenu',e=>e.preventDefault());}
   v.addEventListener('pause',()=>{if(autoPauses.has(v)){autoPauses.delete(v);return;}if(target===v&&!document.hidden)s.userPaused=true;});
   v.addEventListener('play',()=>{if(target!==v||document.hidden){pause(v);return;}s.userPaused=false;s.blocked=false;document.dispatchEvent(new Event('connect-native-playing'));for(const other of states.keys())if(other!==v)pause(other);});
   v.addEventListener('ended',()=>{s.userPaused=true;completed.add(v.dataset.autoVideo);});
   v.addEventListener('click',()=>{if(!v.src){s.blocked=false;target=v;void activate(v,s);}});
   observer?.observe(v);
  }
  choose();
 }
 document.addEventListener('visibilitychange',choose);
 document.addEventListener('connect-external-playing',()=>{target=null;for(const v of states.keys())pause(v);});
 document.addEventListener('community-reset',()=>{epoch++;target=null;completed.clear();observer?.disconnect();for(const v of [...states.keys()])remove(v);});
 window.addEventListener('pagehide',()=>{target=null;for(const v of states.keys())pause(v);});
 new MutationObserver(()=>scan()).observe(document.getElementById('app'),{childList:true,subtree:true});
 window.connectAutoplay={scan};scan();
})();
