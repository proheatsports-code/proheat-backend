'use strict';
(()=>{
 const dialog=document.getElementById('createDialog');
 const form=document.getElementById('composer');
 const message=document.getElementById('creatorNotice');
 const busy=()=>!!form.querySelector('button[type="submit"]')?.disabled;
 document.getElementById('openCreator').onclick=()=>{
  if(!S.me)return;
  if(S.me.access_state==='muted'){notice('Tu cuenta está silenciada y no puede crear publicaciones.');return;}
  form.hidden=false;message.textContent='';
  if(!dialog.open)dialog.showModal();
  document.getElementById('postContent').focus();
 };
 document.getElementById('closeCreator').onclick=()=>{if(!busy())dialog.close();};
 dialog.addEventListener('cancel',e=>{if(busy())e.preventDefault();});
 new MutationObserver(()=>{if(dialog.open)message.textContent=document.getElementById('notice').textContent;}).observe(document.getElementById('notice'),{childList:true,subtree:true,characterData:true});
})();
