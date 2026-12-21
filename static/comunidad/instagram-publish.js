'use strict';
(()=>{
 const form=document.getElementById('composer');if(!form)return;
 const box=document.createElement('fieldset');box.id='instagramPublishControls';box.hidden=true;
 box.innerHTML='<legend>Instagram oficial</legend><label class="instagram-opt"><input id="publishInstagram" type="checkbox"> Publicar también en Instagram de ProHeat Sports</label><p id="instagramAvailability" class="muted"></p><p class="muted">Usa la misma hora programada de Connect, en Ciudad de México. Requiere archivos adjuntos aprobados y un máximo de 2200 caracteres. Los enlaces insertados no se copian.</p><button type="button" id="instagramJobs">Envíos a Instagram</button>';
 form.insertBefore(box,form.querySelector('.composer-bottom'));
 const dialog=document.createElement('dialog');dialog.id='instagramJobsDialog';
 dialog.innerHTML='<div class="dialog-head"><h2>Envíos a Instagram</h2><button type="button" id="instagramJobsClose">Cerrar</button></div><p>Programados: consulta Mis publicaciones programadas. Aquí aparecen al publicarse en Connect.</p><button type="button" id="instagramCheck">Comprobar conexión sin publicar</button><button type="button" id="instagramRefresh">Actualizar</button><p id="instagramConnection" role="status"></p><div id="instagramJobRows"></div>';
 document.body.append(dialog);
 const input=document.getElementById('publishInstagram');let gen=-1;
 const labels={pending:'Pendiente',preparing:'Preparando',processing:'Procesando en Instagram',publishing:'Confirmando envío',published:'Publicada',error:'Error',review:'Revisar envío',cancelled:'Cancelada'};
 async function refresh(){
  const captured=S.generation;const result=await api('/instagram/status');if(captured!==S.generation)return;
  window.proheatInstagramAuthorized=result.authorized;box.hidden=!result.authorized;input.disabled=!result.enabled||!result.configured;
  if(input.disabled)input.checked=false;
  document.getElementById('instagramAvailability').textContent=result.enabled&&result.configured?'Disponible para la cuenta oficial. Desactivada por defecto en cada publicación.':'Integración desactivada. Puede comprobarse la conexión sin publicar.';
 }
 form.addEventListener('reset',()=>{input.checked=false;});
 document.addEventListener('community-reset',()=>{window.proheatInstagramAuthorized=false;box.hidden=true;input.checked=false;gen=-1;dialog.close();document.getElementById('instagramJobRows').replaceChildren();});
 document.getElementById('openCreator')?.addEventListener('click',run(refresh));
 new MutationObserver(()=>{if(!document.getElementById('app').hidden&&S.me&&gen!==S.generation){gen=S.generation;refresh().catch(()=>{box.hidden=true;});}}).observe(document.getElementById('app'),{attributes:true,attributeFilter:['hidden']});
 async function list(){
  const captured=S.generation,r=await api('/instagram/jobs');if(captured!==S.generation)return;
  const rows=document.getElementById('instagramJobRows');rows.replaceChildren();
  for(const j of r.items){
   const el=document.createElement('article');el.className='instagram-job';
   const title=document.createElement('strong');title.textContent='Publicación #'+j.post_id+' · '+(labels[j.status]||j.status);el.append(title);
   if(j.error){const p=document.createElement('p');p.textContent=j.error;el.append(p);}
   const a=document.createElement('a');a.href='/comunidad/?post='+j.post_id;a.textContent='Ver en Connect';el.append(a);
   for(const [action,label] of j.status==='error'?[['retry','Reintentar'],['cancel','Cancelar envío']]:['pending','processing'].includes(j.status)?[['cancel','Cancelar envío']]:[]){
    const b=document.createElement('button');b.type='button';b.textContent=label;b.onclick=run(async()=>{if(!confirm(label+' de la publicación #'+j.post_id+'?'))return;await api('/instagram/jobs/'+j.post_id+'/'+action,{method:'POST'});await list();});el.append(b);
   }
   if(j.status==='review'){const p=document.createElement('p');p.textContent='Comprueba la cuenta de Instagram. Para evitar duplicados, este envío no se repetirá automáticamente.';el.append(p);}
   rows.append(el);
  }
  if(!r.items.length)rows.textContent='Todavía no hay envíos a Instagram.';
 }
 document.getElementById('instagramJobs').onclick=run(async()=>{await list();dialog.showModal();});
 document.getElementById('instagramJobsClose').onclick=()=>dialog.close();
 document.getElementById('instagramRefresh').onclick=run(list);
 document.getElementById('instagramCheck').onclick=run(async()=>{const r=await api('/instagram/check',{method:'POST'});document.getElementById('instagramConnection').textContent='Conexión verificada con @'+r.username+'. Esta comprobación no publica contenido.';});
 form.addEventListener('submit',e=>{
  if(!input.checked)return;
  let message='';
  if(input.disabled)message='Instagram está desactivado.';
  else if(document.getElementById('postChannel')?.value)message='El envío a Instagram requiere el muro público.';
  else if(document.getElementById('postContent').value.length>2200)message='Acorta el texto a 2200 caracteres para Instagram.';
  else if(!document.getElementById('postFile').files.length)message='Adjunta una imagen o video para Instagram.';
  if(message){e.preventDefault();e.stopImmediatePropagation();notice(message);}
 },true);
})();
