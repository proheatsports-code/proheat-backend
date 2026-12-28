/* ph-connect-storage-cleanup-v1 */
'use strict';
(()=>{
 const get=id=>document.getElementById(id);
 const root=get('storageCleanupPanel');if(!root)return;
 let generation=0,previewReady=false;
 const mb=value=>(Number(value||0)/1024/1024).toLocaleString('es-MX',{maximumFractionDigits:1})+' MB';
 const message=get('storageCleanupStatus'),report=get('storageCleanupReport');
 function clear(){generation++;previewReady=false;message.textContent='Consulta el espacio usado por tu cuenta.';report.replaceChildren();get('storageCleanupNotice').hidden=true;get('storageCleanupAdmin').hidden=true;get('storageCleanupEnable').hidden=true;get('storageCleanupDisable').hidden=true;}
 async function own(){
  const current=generation,data=await api('/storage/me');if(current!==generation||!S.me)return;
  message.textContent=`Tu cuenta usa ${mb(data.used_bytes)} de ${mb(data.limit_bytes)}. Limpieza automática ${data.enabled?'activada':'desactivada'}.`;
  get('storageCleanupNotice').hidden=!data.enabled;
  get('storageCleanupNotice').textContent='Limpieza automática activa: tus publicaciones con archivos pueden borrarse permanentemente al llegar al 80% de tu cuota o al 90% global. Consulta Almacenamiento y limpieza automática.';
  get('storageCleanupAdmin').hidden=!S.me.is_business_admin;
 }
 async function preview(){
  const current=generation;previewReady=false;get('storageCleanupEnable').hidden=true;
  const data=await api('/admin/storage/preview');if(current!==generation||!S.me?.is_business_admin)return;
  report.replaceChildren();
  function line(text){const p=document.createElement('p');p.textContent=text;report.append(p);}
  line(`Cuota global: ${mb(data.before_bytes)} de ${mb(data.global_limit_bytes)}.`);
  line(`Vista previa: se eliminarían ${data.deleted_posts} publicaciones y se liberarían ${mb(data.freed_bytes)}. Quedarían ${mb(data.after_bytes)} en archivos registrados.`);
  if(data.rules.some(rule=>!rule.target_reached))line('No se puede llegar al 20% con las publicaciones elegibles. Los archivos protegidos o sin publicación se conservan.');
  for(const user of data.users){line(`${user.display_name||user.user_id}: ${user.posts} publicaciones · ${mb(user.freed_bytes)}.`);}
  if(data.pending_files)line(`${data.pending_files} archivos pendientes de eliminar del disco. Revisa permisos y espacio del volumen.`);
  if(data.last_run)line(`Última revisión: ${new Date(data.last_run.created_at*1000).toLocaleString('es-MX')} · ${data.last_run.deleted_posts} publicaciones eliminadas.`);
  line('La vista previa no borra nada y puede cambiar si se publican nuevos archivos.');
  previewReady=true;get('storageCleanupEnable').hidden=data.enabled;get('storageCleanupDisable').hidden=!data.enabled;
 }
 async function change(enabled){
  if(enabled&&!previewReady)throw Error('Revisa primero la vista previa.');
  if(enabled&&!window.confirm('Activar para TODOS los usuarios: al 80% de la cuota individual se borran publicaciones hasta el 20%; al 90% global, hasta el 20%, empezando por las cuentas con más publicaciones. Se borran sus archivos permanentemente. Picks, programadas y envíos en proceso se conservan. ¿Activar?'))return;
  const current=generation;
  await api('/admin/storage/policy',{method:'PUT',body:{enabled,confirmation:enabled?'ACTIVAR LIMPIEZA 80 90 20':''}});
  if(current!==generation)return;
  await own();await preview();
 }
 function bind(id,fn){get(id).addEventListener('click',async()=>{const button=get(id);button.disabled=true;try{await fn();}catch(error){if(error.name!=='AbortError')message.textContent=error.message||'No se pudo consultar el almacenamiento.';}finally{button.disabled=false;}});}
 bind('storageCleanupRefresh',own);bind('storageCleanupPreview',preview);bind('storageCleanupEnable',()=>change(true));bind('storageCleanupDisable',()=>change(false));
 document.addEventListener('community-ready',()=>{clear();own().catch(error=>{if(error.name!=='AbortError')message.textContent=error.message;});});
 document.addEventListener('community-reset',clear);
 root.addEventListener('toggle',()=>{if(root.open&&S.me)own().catch(error=>{if(error.name!=='AbortError')message.textContent=error.message;});});
 const composer=document.getElementById('createDialog');
 if(composer)new MutationObserver(()=>{if(composer.open&&S.me)own().catch(()=>{});}).observe(composer,{attributes:true,attributeFilter:['open']});
 if(S.me)own().catch(()=>{});
})();
