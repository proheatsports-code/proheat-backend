'use strict';
(() => {
  if(window.proheatNavigationInstalled)return;
  window.proheatNavigationInstalled=true;
  const pages=[['Connect','/comunidad/','connect'],['Análisis','/?vista=clasica','analysis'],['Quinielas','/quinielas/','quinielas']];
  let navigation=null,queued=false;
  function refresh(){
    const isPools=location.pathname.startsWith('/quinielas');
    const isConnect=location.pathname.startsWith('/comunidad');
    const current=isPools?'quinielas':isConnect?'connect':'analysis';
    document.body.classList.add('ph-network-enabled');
    const classic=document.querySelector('.sports-navigation');
    if(!navigation){
      navigation=classic||document.createElement('nav');
      navigation.classList.add('ph-network-nav');
      navigation.setAttribute('aria-label','Secciones de ProHeat Sports');
      navigation.replaceChildren(...pages.map(([label,href,key])=>{
        const a=document.createElement('a');a.textContent=label;a.href=href;a.target='_top';a.dataset.phPage=key;return a;
      }));
    }
    for(const a of navigation.querySelectorAll('a')){
      const active=a.dataset.phPage===current;
      if(active&&a.getAttribute('aria-current')!=='page')a.setAttribute('aria-current','page');
      else if(!active&&a.hasAttribute('aria-current'))a.removeAttribute('aria-current');
    }
    if(!classic){
      const header=isPools?document.querySelector('#root header.topbar, #root header'):document.querySelector('body>header');
      if(header){if(header.nextElementSibling!==navigation)header.after(navigation);}
      else if(!navigation.isConnected)document.body.prepend(navigation);
    }
    // The new row replaces only Connect's duplicate destination links, not account controls.
    if(isConnect){
      for(const a of document.querySelectorAll('body>header>nav>a')){
        const u=new URL(a.href,location.origin);
        if(u.origin===location.origin&&['/','/quinielas/'].includes(u.pathname)&&!a.classList.contains('guest-register')){
          if(!a.hidden)a.hidden=true;
        }
      }
    }
  }
  function schedule(){if(queued)return;queued=true;queueMicrotask(()=>{queued=false;refresh();});}
  new MutationObserver(schedule).observe(document.body,{childList:true,subtree:true});
  window.addEventListener('popstate',schedule);window.addEventListener('pageshow',schedule);
  refresh();
})();
