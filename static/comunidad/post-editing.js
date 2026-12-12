'use strict';
(() => {
 if(typeof S==='undefined'||document.getElementById('postEditDialog'))return;
 const dialog=document.createElement('dialog');dialog.id='postEditDialog';dialog.setAttribute('aria-labelledby','postEditTitle');
 dialog.innerHTML='<form id="postEditForm"><div class="post-edit-head"><h2 id="postEditTitle">Editar publicación</h2><button type="button" data-edit-close aria-label="Cerrar editor">Cerrar</button></div><p class="muted">Conserva la fecha, los comentarios y las reacciones. Los archivos nuevos pasan por revisión antes de mostrarse.</p><label>Texto<textarea id="postEditText" rows="5" maxlength="3000"></textarea></label><p id="postEditPick" class="muted" hidden>Los datos originales del pick se conservan. Para corregirlos usa Añadir corrección en la publicación.</p><section id="postEditCurrent" aria-label="Archivos actuales"></section><label>Cambiar imagen o archivos<input id="postEditFiles" type="file" multiple accept="image/png,image/jpeg,image/webp,video/mp4,video/webm"></label><p class="muted">Seleccionar archivos reemplaza los actuales. Hasta 10 imágenes de 4 MB o un video MP4/WebM de 25 MB. También puedes pegar una imagen en el texto.</p><div id="postEditSelected"></div><button type="button" id="postEditClear" hidden>Cancelar cambio de archivos</button><p id="postEditError" role="status" aria-live="polite"></p><div class="post-edit-footer"><button type="button" data-edit-close>Cancelar</button><button type="submit" class="primary" id="postEditSave">Guardar cambios</button></div></form>';
 document.body.append(dialog);
 const q=id=>document.getElementById(id),form=q('postEditForm'),input=q('postEditFiles');
 let current=null,kept=[],files=[],urls=[],busy=false,request=0;
 function revoke(){for(const url of urls)URL.revokeObjectURL(url);urls=[];}
 function reset(){request++;current=null;kept=[];files=[];revoke();form.reset();q('postEditCurrent').replaceChildren();q('postEditSelected').replaceChildren();q('postEditError').textContent='';}
 function controls(value){busy=value;q('postEditSave').disabled=value;input.disabled=value;q('postEditText').disabled=value;dialog.querySelectorAll('button:not(#postEditSave)').forEach(b=>b.disabled=value);}
 function close(){if(busy)return;dialog.close();reset();}
 dialog.querySelectorAll('[data-edit-close]').forEach(b=>b.onclick=close);
 dialog.addEventListener('cancel',e=>{if(busy)e.preventDefault();});dialog.addEventListener('close',()=>{if(!busy)reset();});
 function showSelected(){
  revoke();q('postEditSelected').replaceChildren();q('postEditClear').hidden=!files.length;
  q('postEditCurrent').hidden=!!files.length;
  for(const file of files){const box=document.createElement('div');box.className='post-edit-file';const name=document.createElement('span');name.textContent=file.name;box.append(name);
   if(file.type.startsWith('image/')){const img=document.createElement('img');img.alt='Nueva imagen seleccionada';const url=URL.createObjectURL(file);urls.push(url);img.src=url;box.prepend(img);}q('postEditSelected').append(box);
  }
 }
 input.onchange=()=>{try{validateCarouselFiles([...input.files]);files=[...input.files];showSelected();q('postEditError').textContent='';}catch(e){input.value='';q('postEditError').textContent=e.message;}};
 q('postEditClear').onclick=()=>{files=[];input.value='';showSelected();};
 q('postEditText').addEventListener('paste',e=>{
  const pasted=[...(e.clipboardData?.items||[])].filter(i=>i.kind==='file'&&i.type.startsWith('image/')).map(i=>i.getAsFile()).filter(Boolean);
  if(!pasted.length)return;e.preventDefault();try{const next=[...files,...pasted];validateCarouselFiles(next);files=next;input.value='';showSelected();q('postEditError').textContent='';}catch(error){q('postEditError').textContent=error.message;}
 });
 async function open(id){
  if(busy)return;reset();const generation=S.generation,version=request;
  const data=await api('/posts/'+id+'/edit');if(generation!==S.generation||version!==request||!S.me)return;
  current=data;kept=[...data.media_ids];q('postEditText').value=data.content;q('postEditTitle').textContent='Editar publicación #'+data.id;q('postEditPick').hidden=!data.has_pick;
  for(const [i,file] of data.files.entries()){
   const box=document.createElement('div');box.className='post-edit-file';const caption=document.createElement('span');caption.textContent=(file.mime.startsWith('image/')?'Imagen ':'Video ')+(i+1);box.append(caption);
   const remove=document.createElement('button');remove.type='button';remove.textContent='Quitar';remove.setAttribute('aria-label','Quitar archivo '+(i+1));remove.onclick=()=>{kept=kept.filter(mid=>mid!==file.id);box.remove();};box.append(remove);q('postEditCurrent').append(box);
   if(file.status==='approved'&&file.mime.startsWith('image/')){mediaUrl(file.id).then(url=>{if(version!==request||!box.isConnected)return;const img=document.createElement('img');img.src=url;img.alt='Imagen actual '+(i+1);box.prepend(img);}).catch(()=>{});}
  }
  showSelected();dialog.showModal();q('postEditText').focus();
 }
 form.onsubmit=async e=>{
  e.preventDefault();if(!current||busy)return;const id=current.id,revision=current.revision,generation=S.generation;let uploaded=[];
  controls(true);q('postEditError').textContent='';
  try{
   validateCarouselFiles(files);uploaded=files.length?await uploadCarouselFiles(files):[];
   const updated=await api('/posts/'+id+'/edit',{method:'PATCH',body:{content:q('postEditText').value.trim(),media_ids:files.length?uploaded:kept,revision}});
   if(generation!==S.generation)return;
   uploaded=[];controls(false);dialog.close();reset();
   // Rebuild posts through the existing feed/read gates.
   try{await loadFeed();}catch{notice('Cambios guardados. Pulsa Actualizar para refrescar el muro.');return;}notice(updated.pending?'Cambios guardados. La publicación estará oculta mientras se revisan los archivos. Consulta Mis archivos en revisión.':'Cambios guardados.');
  }catch(error){
   for(const mid of uploaded)try{await api('/media/'+mid,{method:'DELETE'});}catch{}
   if(generation===S.generation)q('postEditError').textContent=error.message;
  }finally{controls(false);}
 };
 function decorate(){
  if(!S.me)return;
  for(const article of document.querySelectorAll('#feed article[data-post],#officialFeed article[data-post]')){
   const post=S.posts.get(Number(article.dataset.post)),actions=article.querySelector('.small-actions');
   if(!post||post.user_id!==S.me.profile.user_id||S.me.access_state==='muted'||!actions||actions.querySelector('[data-edit-post]'))continue;
   const button=document.createElement('button');button.type='button';button.dataset.editPost=post.id;button.textContent='Editar publicación';actions.prepend(button);
  }
 }
 document.addEventListener('click',e=>{const b=e.target.closest('[data-edit-post]');if(b)open(Number(b.dataset.editPost)).catch(error=>notice(error.message));});
 let queued=false;new MutationObserver(()=>{if(queued)return;queued=true;queueMicrotask(()=>{queued=false;decorate();});}).observe(document.getElementById('app'),{childList:true,subtree:true});
 document.addEventListener('community-reset',()=>{controls(false);dialog.close();reset();});
 decorate();
})();
