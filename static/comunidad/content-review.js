'use strict';
(() => {
 const $=id=>document.getElementById(id),mine=new URL(location.href).searchParams.get('mine')==='1';
 const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const names={pending:'Pendiente',processing:'Analizando',review:'Por revisar',error:'Error',approved:'Aprobado',rejected:'Rechazado'};
 const groups=new Map(),previews=new Map(),openGroups=new Set(),busyMedia=new Set();
 let canReview=false,next=null,version=0,pending=null,loading=false,sequence=0,activeMenu=null,controller=new AbortController();
 const token=()=>localStorage.getItem('token')||'';
 function closeMenu(focus=false){
  const previous=activeMenu;activeMenu=null;$('reviewActionsMenu').hidden=true;
  if(previous?.button.isConnected){previous.button.setAttribute('aria-expanded','false');if(focus)previous.button.focus();}
 }
 function resetData(){
  closeMenu();for(const p of previews.values())URL.revokeObjectURL(p.url);
  groups.clear();previews.clear();openGroups.clear();busyMedia.clear();sequence=0;$('results').replaceChildren();
 }
 function clear(){
  version++;controller.abort();controller=new AbortController();canReview=false;resetData();
  if($('reviewTools'))$('reviewTools').hidden=true;$('more').hidden=true;
  if($('decision').open)$('decision').close();pending=null;
 }
 async function api(path,options={}){
  const authenticated=token();
  const res=await fetch('/api/community'+path,{...options,headers:{Authorization:'Bearer '+authenticated,...(options.body?{'Content-Type':'application/json'}:{})},body:options.body?JSON.stringify(options.body):undefined,signal:controller.signal,cache:'no-store'});
  if(authenticated!==token()){clear();throw new DOMException('La sesión cambió','AbortError');}
  if(!res.ok){let d;try{d=await res.json();}catch{}if(res.status===401||res.status===403)clear();throw Error(typeof d?.detail==='string'?d.detail:'No se pudo completar la solicitud.');}
  return options.blob?res.blob():res.json();
 }
 const run=fn=>async e=>{try{await fn(e);}catch(err){if(err.name!=='AbortError')$('notice').textContent=err.message;}};
 const label=r=>r.post_id?'Publicación #'+r.post_id:r.purpose==='avatar'?'Foto de perfil':'Archivo adjunto';
 const scope=r=>r.channel_id?'Canal privado':r.purpose==='avatar'?'Perfil':'Público';
 function state(group){
  const files=[...group.files.values()];
  return ['rejected','review','error','pending','processing','approved'].find(s=>files.some(r=>r.status===s))||files[0].status;
 }
 function excerpt(r){const content=String(r.content||r.reason||'Sin texto asociado').replace(/\s+/g,' ').trim();const text=Array.from(content);return esc(text.slice(0,95).join('')+(text.length>95?'…':''));}
 function fileLabel(r,index){return (r.mime.startsWith('video/')?'Video':'Imagen')+' '+(index+1);}
 function menuButton(group,mid='',text='Acciones'){
  return `<button type="button" class="review-menu-button" data-menu="${group.seq}" ${mid?'data-file="'+esc(mid)+'"':''} aria-expanded="false" aria-controls="reviewActionsMenu" aria-label="${esc(text+' de '+label(group.first))}"><span class="review-menu-label">${esc(text)}</span><span aria-hidden="true" class="review-menu-icon">⋮</span></button>`;
 }
 function mediaNode(r){
  const p=previews.get(r.media_id);if(!p)return `<p class="note">${busyMedia.has(r.media_id)?'Abriendo archivo…':'Abre el archivo desde Acciones para revisarlo.'}</p>`;
  return r.mime.startsWith('video/')?`<video class="review-media" src="${esc(p.url)}" controls></video>`:`<img class="review-media" src="${esc(p.url)}" alt="Archivo para revisión administrativa">`;
 }
 function render(){
  closeMenu();
  if(!groups.size){$('results').textContent='No hay archivos para esta selección.';return;}
  const body=[...groups.values()].map(g=>{
   const r=g.first,s=state(g),expanded=openGroups.has(g.key),files=[...g.files.values()];
   const warnings=(r.deleted?'<p class="review-warning">La publicación fue retirada; aprobar el archivo no la restablece.</p>':'')+(r.hidden?'<p class="review-warning">Oculta por otra decisión de moderación; aprobar el archivo no la restablece.</p>':'');
   const fileDetails=files.map((f,index)=>`<section class="review-file"><div class="review-file-head"><strong>${fileLabel(f,index)} · ${esc(names[f.status]||f.status)}</strong>${files.length>1?menuButton(g,f.media_id,'Archivo'):''}</div><p class="review-reason">${esc(f.reason)}</p>${canReview?`<small>${f.score==null?'Sin puntuación':`Señal NSFW: ${(f.score*100).toFixed(1)}% (no equivale a certeza)`} · ${Number(f.frames)||0} imágenes analizadas</small><div data-preview="${esc(f.media_id)}">${mediaNode(f)}</div>`:''}</section>`).join('');
   return `<tr class="review-summary-row"><td class="review-main"><button type="button" class="review-toggle" id="review-toggle-${g.seq}" data-expand="${g.seq}" aria-expanded="${expanded}" aria-controls="review-detail-${g.seq}"><strong>${esc(label(r))}</strong><span class="review-excerpt">${excerpt(r)}</span><span class="review-author-mobile">${esc(r.display_name)}</span></button></td><td class="review-author">${esc(r.display_name)}</td><td class="review-status"><span class="review-state review-state-${Object.hasOwn(names,s)?s:'review'}">${esc(names[s]||s)}</span><small>${esc(scope(r))}${files.length>1?' · '+files.length+' archivos listados':''}${r.deleted?' · Retirada':r.hidden?' · Oculta':''}</small></td><td class="review-actions">${menuButton(g)}</td></tr><tr class="review-detail-row" id="review-detail-${g.seq}" ${expanded?'':'hidden'}><td colspan="4"><div class="review-expanded" role="region" tabindex="-1" aria-labelledby="review-toggle-${g.seq}"><h2>${esc(label(r))}</h2><p class="note">${esc(r.display_name)} · ${esc(scope(r))}</p><p class="review-full-text">${esc(r.content||'Este archivo todavía no tiene texto de publicación asociado.')}</p>${warnings}${fileDetails}</div></td></tr>`;
  }).join('');
  $('results').innerHTML=`<div class="review-table-wrap"><table class="review-table"><caption>Publicaciones y archivos · ${groups.size} filas cargadas</caption><thead><tr><th scope="col" class="review-main">Publicación / archivo</th><th scope="col" class="review-author">Autor</th><th scope="col" class="review-status">Estado</th><th scope="col" class="review-actions">Menú</th></tr></thead><tbody>${body}</tbody></table></div>`;
 }
 const findGroup=seq=>[...groups.values()].find(g=>String(g.seq)===String(seq));
 function setExpanded(g,open){
  if(open)openGroups.add(g.key);else openGroups.delete(g.key);
  const row=$('review-detail-'+g.seq),button=$('review-toggle-'+g.seq);
  if(row)row.hidden=!open;if(button)button.setAttribute('aria-expanded',String(open));
 }
 function previewSlot(g,mid){return [...($('review-detail-'+g.seq)?.querySelectorAll('[data-preview]')||[])].find(el=>el.dataset.preview===mid);}
 async function preview(g,r){
  if(!canReview||busyMedia.has(r.media_id))return;setExpanded(g,true);
  const slot=previewSlot(g,r.media_id);if(previews.has(r.media_id)){slot?.scrollIntoView({block:'nearest'});return;}
  const v=version;busyMedia.add(r.media_id);if(slot)slot.textContent='Abriendo archivo…';
  try{
   const blob=await api('/admin/content-checks/'+encodeURIComponent(r.media_id)+'/media',{blob:true});
   if(v!==version||groups.get(g.key)!==g||!canReview)return;
   const url=URL.createObjectURL(blob);previews.set(r.media_id,{url});
   const current=previewSlot(g,r.media_id);if(current)current.innerHTML=mediaNode(r);
   if(activeMenu?.file?.media_id===r.media_id){const approve=$('reviewActionsMenu').querySelector('[data-command="approve"]');if(approve)approve.disabled=false;}
  }finally{busyMedia.delete(r.media_id);if(slot?.isConnected&&!previews.has(r.media_id))slot.textContent='No se pudo abrir el archivo. Vuelve a intentarlo desde Acciones.';}
 }
 async function expand(g,open){
  setExpanded(g,open);
  if(open&&canReview)await preview(g,[...g.files.values()][0]);
 }
 function placeMenu(){
  if(!activeMenu)return;const popup=$('reviewActionsMenu'),r=activeMenu.button.getBoundingClientRect();
  popup.style.left=Math.max(8,Math.min(innerWidth-popup.offsetWidth-8,r.right-popup.offsetWidth))+'px';
  const below=r.bottom+6,above=r.top-popup.offsetHeight-6;
  popup.style.top=Math.max(8,Math.min(innerHeight-popup.offsetHeight-8,below+popup.offsetHeight<=innerHeight-8?below:above))+'px';
 }
 function showMenu(button){
  if(activeMenu?.button===button){closeMenu();return;}closeMenu();
  const g=findGroup(button.dataset.menu);if(!g)return;
  const file=button.dataset.file?g.files.get(button.dataset.file):g.files.size===1?[...g.files.values()][0]:null;
  activeMenu={button,group:g,file};
  let items='<button type="button" data-command="expand">Ver publicación / detalles</button>';
  if(canReview&&file){items+=`<button type="button" data-command="preview">Ver archivo para revisar</button><button type="button" data-command="approve" ${previews.has(file.media_id)?'':'disabled'}>Aprobar manualmente</button><button type="button" data-command="reject">Rechazar</button><button type="button" data-command="retry">Reintentar análisis</button>`;}
  else if(canReview)items+='<button type="button" data-command="expand">Revisar archivos</button>';
  if(!button.dataset.file&&g.first.post_id&&!g.first.deleted)items+='<button type="button" class="danger" data-command="withdraw">Retirar publicación</button>';
  const popup=$('reviewActionsMenu');popup.innerHTML=items;popup.hidden=false;button.setAttribute('aria-expanded','true');placeMenu();popup.querySelector('button:not(:disabled)')?.focus({preventScroll:true});
 }
 async function load(more=false){
  if(!token()){clear();$('notice').textContent='Inicia sesión en Connect o en el panel del administrador y vuelve a esta página.';return;}
  if(loading)return;loading=true;closeMenu();const v=version;
  try{
   const access=await api('/me');if(v!==version)return;canReview=access.is_business_admin===true;if($('reviewTools'))$('reviewTools').hidden=!canReview;
   if(!mine&&!canReview){clear();$('notice').textContent='Solo el administrador principal puede revisar y aprobar archivos.';return;}
   const p=new URLSearchParams({state:$('state').value});if(more&&next)p.set('before',next);
   const data=await api((mine?'/content-checks':'/admin/content-checks')+'?'+p);if(v!==version)return;
   if(!more)resetData();
   $('scope').textContent=data.scope+(data.enabled?'':' El análisis automático está desactivado; los archivos pendientes siguen ocultos.');
   for(const r of data.items){const key=r.post_id?'post:'+r.post_id:'media:'+r.media_id;let g=groups.get(key);if(!g){g={key,seq:++sequence,first:r,files:new Map()};groups.set(key,g);}g.files.set(r.media_id,r);}
   render();next=data.next;$('more').hidden=!next;$('notice').textContent='Listado actualizado. Pulsa una publicación para desplegarla o abre su menú de acciones.';
  }finally{loading=false;}
 }
 $('results').onclick=run(async e=>{const b=e.target.closest('button');if(!b)return;if(b.dataset.menu){showMenu(b);return;}if(b.dataset.expand){closeMenu();const g=findGroup(b.dataset.expand);if(g)await expand(g,!openGroups.has(g.key));}});
 $('reviewActionsMenu').onclick=run(async e=>{
  const b=e.target.closest('button[data-command]');if(!b||b.disabled||!activeMenu)return;
  const {group:g,file:r}=activeMenu,command=b.dataset.command;closeMenu();
  if(command==='expand'){await expand(g,true);$('review-detail-'+g.seq)?.querySelector('.review-expanded')?.focus({preventScroll:true});return;}
  if(command==='withdraw'){
   if(!confirm('¿Retirar esta publicación? Los picks pueden requerir al administrador.'))return;
   await api('/posts/'+Number(g.first.post_id),{method:'DELETE'});await load();return;
  }
  if(!canReview||!r)return;
  if(command==='preview'){await preview(g,r);return;}
  if(!['approve','reject','retry'].includes(command))return;
  if(command==='approve'&&!previews.has(r.media_id)){$('notice').textContent='Primero abre el archivo para revisarlo antes de aprobarlo.';return;}
  pending={id:r.media_id,revision:r.revision,action:command};$('decisionTitle').textContent={approve:'Aprobar manualmente',reject:'Rechazar archivo',retry:'Reintentar análisis'}[command];$('reason').value='';$('decisionError').textContent='';$('decision').showModal();
 });
 document.addEventListener('pointerdown',e=>{if(activeMenu&&!$('reviewActionsMenu').contains(e.target)&&!activeMenu.button.contains(e.target))closeMenu();});
 document.addEventListener('keydown',e=>{if(e.key==='Escape'&&activeMenu){e.preventDefault();closeMenu(true);}});
 document.addEventListener('focusin',e=>{if(activeMenu&&!$('reviewActionsMenu').contains(e.target)&&e.target!==activeMenu.button)closeMenu();});
 addEventListener('resize',()=>closeMenu());addEventListener('scroll',e=>{if(activeMenu&&!$('reviewActionsMenu').contains(e.target)){const r=activeMenu.button.getBoundingClientRect();if(r.bottom<0||r.top>innerHeight)closeMenu();else placeMenu();}},{capture:true,passive:true});
 const selected=new URL(location.href).searchParams.get('state');if([...$('state').options].some(o=>o.value===selected))$('state').value=selected;
 if($('reviewPending'))$('reviewPending').onclick=()=>{location.href='/admin/comunidad/contenido?state=waiting';};
 if($('reviewRejected'))$('reviewRejected').onclick=()=>{location.href='/admin/comunidad/contenido?state=rejected';};
 $('title').textContent=mine?'Mis archivos en revisión':'Análisis y revisión de contenido';$('stateLabel').hidden=mine;
 $('filters').onsubmit=run(async e=>{e.preventDefault();await load();});$('more').onclick=run(()=>load(true));
 $('cancel').onclick=()=>{$('decision').close();pending=null;};
 $('decision').addEventListener('cancel',()=>{pending=null;});
 $('decisionForm').onsubmit=async e=>{
  e.preventDefault();if(!pending||!canReview)return;if(pending.action==='approve'&&!previews.has(pending.id)){$('decisionError').textContent='Abre primero el archivo para revisarlo.';return;}
  $('confirm').disabled=true;
  try{const action=pending.action;await api('/admin/content-checks/'+encodeURIComponent(pending.id)+'/decision',{method:'POST',body:{action,revision:pending.revision,reason:$('reason').value.trim()}});$('decision').close();pending=null;await load();if(action==='approve')$('notice').textContent='Aprobación manual guardada. Actualiza Connect para revisar la publicación. Si aún no la habías creado, vuelve a adjuntar la misma imagen.';}
  catch(err){if(err.name!=='AbortError'){$('decisionError').textContent=err.message;if(!$('decision').open)$('notice').textContent=err.message;}}
  finally{$('confirm').disabled=false;}
 };
 addEventListener('storage',e=>{if(['token','proheat_manual_logout','proheat_logout_214_3'].includes(e.key)){clear();$('notice').textContent='La sesión cambió. Actualiza para continuar.';}});
 addEventListener('pageshow',e=>{if(e.persisted){clear();run(()=>load())();}});
 run(()=>load())();
})();
