'use strict';
(() => {
  function refresh() {
    const app = document.querySelector('#root .app-shell');
    document.body.classList.toggle('ph-quinielas-theme', Boolean(app));
    document.body.classList.toggle('ph-has-network-nav', Boolean(document.querySelector('.ph-network-nav')));
    if (!app) return;
    const title=app.querySelector('header.topbar .brand h1');
    if(title && title.textContent.trim()==='PLAY PROHEAT') title.textContent='PROHEAT QUINIELAS';
    for(const link of app.querySelectorAll('header.topbar .top-nav>a')) {
      if(/volver a proheat sports/i.test(link.textContent)) link.classList.add('ph-brand-back-link');
    }
  }
  let queued=false;
  new MutationObserver(()=>{if(queued)return;queued=true;queueMicrotask(()=>{queued=false;refresh();});}).observe(document.getElementById('root')||document.body,{childList:true,subtree:true});
  refresh();
})();
