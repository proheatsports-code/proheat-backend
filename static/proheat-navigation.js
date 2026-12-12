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
// Compact disclosure navigation. Original controls stay in place with their handlers.
(() => {
  const connect=location.pathname.startsWith('/comunidad');
  const pools=location.pathname.startsWith('/quinielas');
  if(!connect&&!pools)return;
  let header=null,trigger=null,panel=null,profile=null,opened=false,lastSignature='';
  const narrow=matchMedia('(max-width: 760px)');
  const available=el=>{
    for(let p=el;p&&p!==document.body;p=p.parentElement)if(p.hidden)return false;
    return true;
  };
  function groups(){
    if(!header)return [];
    if(pools)return [['Quinielas',Array.from(header.querySelectorAll('.top-nav>button,.top-nav>a')).filter(el=>!el.classList.contains('ph-brand-back-link'))]];
    return [
      ['Explorar Connect',Array.from(document.querySelectorAll('#app .sidebar nav.menu>button,#app .sidebar nav.menu>a'))],
      ['Mi cuenta y canales',Array.from(header.querySelectorAll(':scope>nav:not(#guestNavigation)>button'))]
    ];
  }
  function close(restore=false){
    opened=false;if(panel)panel.hidden=true;if(trigger)trigger.setAttribute('aria-expanded','false');
    if(restore&&trigger?.isConnected)trigger.focus({preventScroll:true});
  }
  function place(){
    if(!opened||!panel||!trigger)return;
    const r=trigger.getBoundingClientRect(),w=Math.min(narrow.matches?innerWidth-24:340,innerWidth-24);
    panel.style.width=w+'px';
    panel.style.left=(narrow.matches?12:Math.max(12,Math.min(r.left,innerWidth-w-12)))+'px';
    const top=Math.max(12,Math.min(r.bottom+8,innerHeight-160));
    panel.style.top=top+'px';panel.style.maxHeight=Math.max(120,innerHeight-top-12)+'px';
  }
  function render(){
    if(!panel)return;
    const sets=groups().map(([label,items])=>[label,items.filter(available)]).filter(([,items])=>items.length);
    const signature=sets.map(([label,items])=>label+items.map(el=>[el.textContent,el.disabled,el.classList.contains('active'),el.id,el.getAttribute('href')].join('|')).join('~')).join('||');
    if(signature===lastSignature)return;
    lastSignature=signature;panel.replaceChildren();
    for(const [label,items] of sets){
      const section=document.createElement('section'),heading=document.createElement('h2');heading.textContent=label;section.append(heading);
      for(const source of items){
        const button=document.createElement('button');button.type='button';button.className='ph-compact-item';
        button.textContent=source.textContent.trim();button.disabled=Boolean(source.disabled);
        if(source.classList.contains('active')){button.classList.add('is-active');button.setAttribute('aria-current','page');}
        if(source.id==='logoutButton')button.classList.add('ph-signout');
        button.addEventListener('click',()=>{close();if(source.isConnected&&available(source)&&!source.disabled){source.click();}});
        section.append(button);
      }
      panel.append(section);
    }
    if(!sets.length){const p=document.createElement('p');p.textContent='Inicia sesión para ver las opciones de tu cuenta.';panel.append(p);}
    place();
  }
  function refresh(){
    const found=connect?document.querySelector('body>header'):document.querySelector('#root header.topbar');
    if(found!==header){
      close();trigger?.remove();profile?.remove();header=found;trigger=null;profile=null;
    }
    if(!header)return;
    header.classList.add('ph-compact-header');document.body.classList.add(connect?'ph-compact-connect':'ph-compact-pools');
    if(!panel){panel=document.createElement('div');panel.id='phCompactMenu';panel.className='ph-compact-menu';panel.hidden=true;panel.setAttribute('aria-label','Menú de '+(connect?'Connect':'Quinielas'));document.body.append(panel);}
    if(!trigger||!trigger.isConnected){
      trigger=document.createElement('button');trigger.type='button';trigger.className='ph-compact-trigger';trigger.textContent='☰ Menú';
      trigger.setAttribute('aria-controls',panel.id);trigger.setAttribute('aria-expanded','false');header.prepend(trigger);
      trigger.addEventListener('click',()=>{
        if(opened){close();return;}
        // Close Quinielas' existing account popup before opening section navigation.
        const account=header.querySelector('.user-menu .dropdown');if(account)header.querySelector('.access-btn')?.click();
        lastSignature='';render();opened=true;panel.hidden=false;trigger.setAttribute('aria-expanded','true');place();panel.querySelector('button:not(:disabled)')?.focus({preventScroll:true});
      });
    }
    if(connect){
      const account=document.getElementById('accountButton');
      if(!profile){profile=document.createElement('button');profile.type='button';profile.className='ph-compact-profile';profile.textContent='Mi perfil';profile.addEventListener('click',()=>{close();const el=document.getElementById('accountButton');if(el&&available(el)&&!el.disabled)el.click();});header.append(profile);}
      const hideAccount=!account||!available(account);if(profile.hidden!==hideAccount)profile.hidden=hideAccount;if(trigger.hidden!==hideAccount)trigger.hidden=hideAccount;
    }
    if(opened){if(trigger.hidden)close();else render();}
  }
  let queued=false;
  const schedule=()=>{if(queued)return;queued=true;queueMicrotask(()=>{queued=false;refresh();});};
  new MutationObserver(schedule).observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['hidden','disabled']});
  document.addEventListener('click',e=>{
    if(!opened||trigger?.contains(e.target)||panel?.contains(e.target))return;close();
  });
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&opened){e.preventDefault();close(true);}});
  document.addEventListener('focusin',e=>{if(opened&&!panel.contains(e.target)&&e.target!==trigger)close();});
  document.addEventListener('community-reset',()=>{close();schedule();});
  window.addEventListener('storage',()=>{close();schedule();});window.addEventListener('popstate',()=>{close();schedule();});
  window.addEventListener('resize',()=>{close();});window.addEventListener('pagehide',()=>close());
  window.addEventListener('scroll',()=>{if(opened){const r=trigger.getBoundingClientRect();if(r.bottom<0||r.top>innerHeight)close();else place();}},{passive:true});
  refresh();
})();
