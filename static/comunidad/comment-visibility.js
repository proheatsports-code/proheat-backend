'use strict';
(() => {
 if(typeof S==='undefined'||document.getElementById('conversationTools'))return;
 const feed=document.getElementById('feed');if(!feed)return;
 const tools=document.createElement('section');tools.id='conversationTools';tools.hidden=true;tools.setAttribute('aria-label','Visibilidad personal de conversaciones');
 tools.innerHTML='<div><strong>Conversaciones</strong><small>Solo cambia lo que ves tú.</small></div><div class="conversation-tools-actions"><button type="button" data-visibility-all="hide">Ocultar todas</button><button type="button" data-visibility-all="show">Mostrar todas</button></div><span id="conversationStatus" role="status" aria-live="polite"></span>';feed.before(tools);
 let prefs=null,ready=Promise.resolve(),busy=false,queued=false,loading=new Map(),failedRoots=new WeakSet();
 const status=message=>{document.getElementById('conversationStatus').textContent=message;};
 const postHidden=id=>prefs&&Object.hasOwn(prefs.posts,String(id))?prefs.posts[String(id)]:prefs?.mode==='hidden';
 const eligible=id=>prefs&&Object.hasOwn(prefs.posts,String(id))?!prefs.posts[String(id)]:prefs?.mode==='shown';
 const articles=()=>document.querySelectorAll('#feed article[data-post],#officialFeed article[data-post]');
 function enable(){tools.querySelectorAll('button').forEach(b=>b.disabled=busy||!prefs);document.querySelectorAll('[data-comment-visibility],[data-conversation-hide]').forEach(b=>b.disabled=busy||!prefs);}
 async function ensureOpen(id,root){
  if(!root||loading.has(id)||failedRoots.has(root)||!prefs||postHidden(id))return;
  if(root.querySelector('.comment-form')){root.hidden=false;return;}
  const generation=S.generation;
  const task=showComments(id).catch(error=>{if(generation===S.generation&&error.name!=='AbortError'){failedRoots.add(root);status(error.message);}}).finally(()=>{if(generation===S.generation){loading.delete(id);apply();}});
  loading.set(id,task);
 }
 function apply(){
  if(!S.me||!prefs)return;
  tools.hidden=false;
  for(const article of articles()){
   const id=Number(article.dataset.post),root=document.getElementById('comments-'+id),toggle=article.querySelector('[data-comments]');if(!root||!toggle)continue;
   if(postHidden(id))root.hidden=true;
   else if(eligible(id)&&root.hidden)ensureOpen(id,root);
   const open=!root.hidden;toggle.setAttribute('aria-expanded',String(open));toggle.setAttribute('aria-controls',root.id);
   const count=S.posts.get(id)?.comments||0,text=(open?'Ocultar conversación':'Conversar')+' · '+count;if(toggle.textContent!==text)toggle.textContent=text;
   if(!root.querySelector('.comment-form'))continue;
   let bar=root.querySelector(':scope>.conversation-local-tools');
   if(!bar){bar=document.createElement('div');bar.className='conversation-local-tools';const b=document.createElement('button');b.type='button';b.dataset.conversationHide=id;b.textContent='Ocultar esta conversación';bar.append(b);root.prepend(bar);}
   for(const comment of root.querySelectorAll('.comment')){
    const reply=comment.querySelector('[data-reply]');if(!reply)continue;const cid=reply.dataset.reply;
    let body=comment.querySelector(':scope>.conversation-comment-body'),controls=comment.querySelector(':scope>.conversation-comment-controls');
    if(!body){body=document.createElement('div');body.className='conversation-comment-body';body.append(...comment.childNodes);comment.append(body);controls=document.createElement('div');controls.className='conversation-comment-controls';const label=document.createElement('span');label.textContent='Comentario #'+cid+' oculto para ti';const b=document.createElement('button');b.type='button';b.dataset.commentVisibility=cid;controls.append(label,b);comment.append(controls);}
    const hidden=Boolean(prefs.comments[cid]);if(body.hidden!==hidden)body.hidden=hidden;
    const label=controls.querySelector('span'),b=controls.querySelector('button');if(label.hidden!==!hidden)label.hidden=!hidden;
    const title=hidden?'Mostrar comentario':'Ocultar comentario';if(b.textContent!==title)b.textContent=title;b.setAttribute('aria-expanded',String(!hidden));
   }
  }
  enable();
 }
 function schedule(){if(queued)return;queued=true;queueMicrotask(()=>{queued=false;apply();});}
 async function load(){
  const generation=S.generation;prefs=null;status('Cargando preferencias…');tools.hidden=!S.me;enable();
  try{const data=await api('/comment-visibility');if(generation!==S.generation||!S.me)return;prefs=data;status('');apply();}
  catch(error){if(generation===S.generation&&error.name!=='AbortError')status('No se pudieron cargar tus preferencias. Recarga para reintentar.');}
 }
 async function set(kind,id,hidden){
  await ready;if(!prefs||!S.me)throw Error('Recarga para cargar tus preferencias de conversaciones.');if(busy)return;
  busy=true;enable();const generation=S.generation;
  try{const data=await api('/comment-visibility',{method:'PUT',body:{kind,target_id:id,hidden}});if(generation!==S.generation)return;prefs=data;status(kind==='all'?(hidden?'Conversaciones ocultas para ti.':'Mostrando conversaciones y comentarios.'):'Preferencia guardada.');apply();}
  finally{if(generation===S.generation){busy=false;enable();}}
 }
 document.addEventListener('click',e=>{
  const b=e.target.closest('button');if(!b)return;
  const all=b.dataset.visibilityAll,comment=b.dataset.commentVisibility,hide=b.dataset.conversationHide,thread=b.dataset.comments;
  if(!all&&!comment&&!hide&&!thread)return;
  // Prevent the original Conversar handler from reopening a collapsed conversation.
  e.preventDefault();e.stopImmediatePropagation();
  (async()=>{
   await ready;if(busy)return;
   if(all){failedRoots=new WeakSet();await set('all',0,all==='hide');}
   else if(comment)await set('comment',Number(comment),!Boolean(prefs?.comments[comment]));
   else {const id=Number(hide||thread),root=document.getElementById('comments-'+id),collapse=!!hide||!root.hidden;if(!collapse)failedRoots.delete(root);await set('post',id,collapse);if(collapse)document.querySelector('[data-comments="'+id+'"]')?.focus({preventScroll:true});else await ensureOpen(id,root);}
  })().catch(error=>{if(error.name!=='AbortError')status(error.message);});
 },true);
 new MutationObserver(schedule).observe(document.getElementById('app'),{childList:true,subtree:true});
 document.addEventListener('community-ready',()=>{ready=load();});
 document.addEventListener('community-reset',()=>{prefs=null;busy=false;loading=new Map();failedRoots=new WeakSet();tools.hidden=true;status('');});
 if(S.me)ready=load();
})();
