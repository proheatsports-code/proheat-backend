'use strict';
(()=>{
 const $=id=>document.getElementById(id),mine=new URL(location.href).searchParams.get('mine')==='1';
 const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const names={pending:'En espera del detector',processing:'Analizando',review:'Revisión del administrador',error:'Error: requiere revisión o reintento',approved:'Aprobado',rejected:'Rechazado'};
 let canReview=false;const previewed=new Set();
 let next=null,version=0,pending=null,loading=false,controller=new AbortController();const rows=new Map(),blobs=new Set();
 const token=()=>localStorage.getItem('token')||'';
 function clear(){canReview=false;previewed.clear();if($('reviewTools'))$('reviewTools').hidden=true;version++;controller.abort();controller=new AbortController();for(const b of blobs)URL.revokeObjectURL(b);blobs.clear();rows.clear();$('results').replaceChildren();$('more').hidden=true;if($('decision').open)$('decision').close();pending=null;}
 async function api(path,options={}){
  const res=await fetch('/api/community'+path,{...options,headers:{Authorization:'Bearer '+token(),...(options.body?{'Content-Type':'application/json'}:{})},body:options.body?JSON.stringify(options.body):undefined,signal:controller.signal,cache:'no-store'});
  if(!res.ok){let d;try{d=await res.json();}catch{}if(res.status===401||res.status===403)clear();throw Error(typeof d?.detail==='string'?d.detail:'No se pudo completar la solicitud.');}return options.blob?res.blob():res.json();
 }
 function run(fn){return async e=>{try{await fn(e);}catch(err){if(err.name!=='AbortError')$('notice').textContent=err.message;}};}
 async function load(more=false){
  if(!token()){clear();$('notice').textContent='Inicia sesión en Connect o en el panel del administrador y vuelve a esta página.';return;}
  if(loading)return;loading=true;const v=version;
  try{
   const access=await api('/me');if(v!==version)return;
   canReview=access.is_business_admin===true;
   if($('reviewTools'))$('reviewTools').hidden=!canReview;
   if(!mine&&!canReview){clear();$('notice').textContent='Solo el administrador principal puede revisar y aprobar archivos.';return;}
   const p=new URLSearchParams({state:$('state').value});if(more&&next)p.set('before',next);
   const data=await api((mine?'/content-checks':'/admin/content-checks')+'?'+p);
   if(v!==version)return;if(!more){previewed.clear();for(const b of blobs)URL.revokeObjectURL(b);blobs.clear();rows.clear();$('results').replaceChildren();}
   $('scope').textContent=data.scope+(data.enabled?'':' El análisis automático está desactivado; los archivos pendientes siguen ocultos.');
   for(const r of data.items){rows.set(r.media_id,r);const node=document.createElement('article');node.className='card';
    node.innerHTML=`<h2>${esc(r.display_name)} · ${r.post_id?'Publicación #'+r.post_id:r.purpose==='avatar'?'Foto de perfil':'Archivo adjunto'}</h2><p><strong>${esc(names[r.status]||r.status)}</strong> · ${r.channel_id?'Canal privado':r.purpose==='avatar'?'Perfil':'Público'}</p><p>${esc(r.content||'')}</p><p>${esc(r.reason)}</p>${r.deleted?'<p>La publicación fue retirada; aprobar el archivo no la restablece.</p>':''}${r.hidden?'<p>Oculta por otra decisión de moderación; aprobar el archivo no la restablece.</p>':''}${canReview?`<small>${r.score===null?'Sin puntuación':`Señal NSFW: ${(r.score*100).toFixed(1)}% (no equivale a certeza)`} · ${r.frames} imágenes analizadas</small><p><button data-media="${esc(r.media_id)}">Ver archivo para revisar</button></p><div class="actions"><button data-action="approve" data-id="${esc(r.media_id)}" disabled>Aprobar manualmente</button><button data-action="reject" data-id="${esc(r.media_id)}">Rechazar</button><button data-action="retry" data-id="${esc(r.media_id)}">Reintentar análisis</button></div>`:''}`;
    if(r.post_id&&!r.deleted){const b=document.createElement('button');b.dataset.withdraw=String(r.post_id);b.textContent='Retirar publicación';node.append(b);}
    $('results').append(node);
   }
   if(!rows.size)$('results').textContent='No hay archivos para esta selección.';next=data.next;$('more').hidden=!next;$('notice').textContent='Listado actualizado. Los estados cambian al pulsar Actualizar.';
  }finally{loading=false;}
 }
 const selectedState=new URL(location.href).searchParams.get('state');if([...$('state').options].some(o=>o.value===selectedState))$('state').value=selectedState;
 if($('reviewPending'))$('reviewPending').onclick=()=>{location.href='/admin/comunidad/contenido?state=waiting';};
 if($('reviewRejected'))$('reviewRejected').onclick=()=>{location.href='/admin/comunidad/contenido?state=rejected';};
 $('title').textContent=mine?'Mis archivos en revisión':'Análisis y revisión de contenido';$('stateLabel').hidden=mine;
 $('filters').onsubmit=run(async e=>{e.preventDefault();await load();});$('more').onclick=run(()=>load(true));
 $('results').onclick=run(async e=>{
  const b=e.target.closest('button');if(!b)return;
  if(b.dataset.withdraw){if(!confirm('¿Retirar esta publicación? Los picks pueden requerir al administrador.'))return;b.disabled=true;try{await api('/posts/'+Number(b.dataset.withdraw),{method:'DELETE'});await load();}finally{if(b.isConnected)b.disabled=false;}return;}
  if(b.dataset.media){if(!canReview)return;b.disabled=true;const v=version;try{const r=rows.get(b.dataset.media);const blob=await api('/admin/content-checks/'+encodeURIComponent(r.media_id)+'/media',{blob:true});if(v!==version||!b.isConnected)return;const url=URL.createObjectURL(blob);blobs.add(url);const el=document.createElement(r.mime.startsWith('video/')?'video':'img');el.src=url;el.className='review-media';if(el.tagName==='VIDEO')el.controls=true;else el.alt='Archivo para revisión administrativa';const card=b.closest('article');b.replaceWith(el);previewed.add(r.media_id);const approve=card?.querySelector('[data-action="approve"]');if(approve)approve.disabled=false;}finally{if(b.isConnected)b.disabled=false;}return;}
  if(b.dataset.action){if(!canReview)return;const r=rows.get(b.dataset.id);if(b.dataset.action==='approve'&&!previewed.has(r.media_id)){$('notice').textContent='Primero abre Ver archivo para revisar antes de aprobarlo.';return;}pending={id:r.media_id,revision:r.revision,action:b.dataset.action};$('decisionTitle').textContent=b.textContent;$('reason').value='';$('decisionError').textContent='';$('decision').showModal();}
 });
 $('cancel').onclick=()=>{$('decision').close();pending=null;};
 $('decisionForm').onsubmit=async e=>{e.preventDefault();if(!pending||!canReview)return;if(pending.action==='approve'&&!previewed.has(pending.id)){$('decisionError').textContent='Abre primero el archivo para revisarlo.';return;}$('confirm').disabled=true;try{const action=pending.action;await api('/admin/content-checks/'+encodeURIComponent(pending.id)+'/decision',{method:'POST',body:{action:pending.action,revision:pending.revision,reason:$('reason').value.trim()}});$('decision').close();pending=null;await load();if(action==='approve')$('notice').textContent='Aprobación manual guardada. Actualiza Connect para revisar la publicación. Si aún no la habías creado, vuelve a adjuntar la misma imagen.';}catch(err){if(err.name!=='AbortError'){$('decisionError').textContent=err.message;if(!$('decision').open)$('notice').textContent=err.message;}}finally{$('confirm').disabled=false;}};
 window.addEventListener('storage',e=>{if(['token','proheat_manual_logout','proheat_logout_214_3'].includes(e.key)){clear();$('notice').textContent='La sesión cambió. Actualiza para continuar.';}});
 window.addEventListener('pageshow',e=>{if(e.persisted){clear();run(()=>load())();}});
 run(()=>load())();
})();
