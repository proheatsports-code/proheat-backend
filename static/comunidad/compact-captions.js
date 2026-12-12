'use strict';
(() => {
 if(window.proheatCompactCaptions)return;window.proheatCompactCaptions=true;
 const states=new Map();let sequence=0,queued=false;
 function update(text,state){
  if(!text.isConnected||!text.getClientRects().length)return;
  if(text.textContent!==state.content){state.content=text.textContent;state.expanded=false;text.classList.remove('ph-caption-expanded');}
  const line=parseFloat(getComputedStyle(text).lineHeight);
  const long=state.expanded?text.scrollHeight>line*2+1:text.scrollHeight>text.clientHeight+1;
  if(!long&&state.expanded){state.expanded=false;text.classList.remove('ph-caption-expanded');}
  text.classList.toggle('ph-caption-long',long);
  if(state.button.hidden!==!long)state.button.hidden=!long;
  const label=state.expanded?'Ver menos':'Ver más';if(state.button.textContent!==label)state.button.textContent=label;
  state.button.setAttribute('aria-expanded',String(state.expanded));
 }
 const resize=new ResizeObserver(entries=>{for(const {target} of entries){const state=states.get(target);if(state)update(target,state);}});
 function scan(){
  queued=false;
  for(const [text,state] of states)if(!text.isConnected){resize.unobserve(text);state.button.remove();states.delete(text);}
  for(const text of document.querySelectorAll('.post .post-text')){
   let state=states.get(text);
   if(!state){
    const button=document.createElement('button');button.type='button';button.className='ph-caption-toggle';button.textContent='Ver más';button.hidden=true;
    if(!text.id){let id;do{id='ph-caption-'+(++sequence);}while(document.getElementById(id));text.id=id;}
    button.setAttribute('aria-controls',text.id);button.setAttribute('aria-expanded','false');
    state={button,expanded:false,content:text.textContent};states.set(text,state);text.classList.add('ph-caption');text.after(button);
    button.addEventListener('click',()=>{
     state.expanded=!state.expanded;text.classList.toggle('ph-caption-expanded',state.expanded);update(text,state);
     if(!state.expanded&&text.getBoundingClientRect().top<0)text.scrollIntoView({block:'start',behavior:'auto'});
    });
    resize.observe(text);
   }
   update(text,state);
  }
 }
 function schedule(){if(queued)return;queued=true;requestAnimationFrame(scan);}
 new MutationObserver(schedule).observe(document.body,{childList:true,subtree:true,characterData:true});
 window.addEventListener('resize',schedule);window.addEventListener('pageshow',schedule);
 document.fonts?.ready.then(schedule);
 scan();
})();
