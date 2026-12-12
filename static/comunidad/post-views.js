'use strict';
(() => {
  if (window.proheatPostViews) return;
  const groups = new Map(), totals = new Map(), delays = new Map(), requested = new Set();
  let generation = 0, queued = false, postsQueue = Promise.resolve();
  const auth = () => localStorage.getItem('proheat_manual_logout') === '1' ? '' : localStorage.getItem('token') || '';
  let currentAuth = auth();
  const headers = () => currentAuth ? {Authorization:'Bearer ' + currentAuth} : {};
  const format = new Intl.NumberFormat('es-MX');
  function identify(card) {
    if (card.id === 'post' && !card.querySelector('.post-text')) return null;
    const id = card.dataset.post;
    if (/^[1-9]\d*$/.test(id || '')) return id;
    const link = card.querySelector('.guest-post-actions a[href*="/comunidad/publicacion/"]');
    const url = link ? new URL(link.href, location.origin) : new URL(location.href);
    if (url.origin !== location.origin) return null;
    const path = url.pathname;
    return /^\/comunidad\/publicacion\/([1-9]\d*)\/?$/.exec(path)?.[1] || null;
  }
  function badge(card) {
    let box = card.querySelector('.ph-post-views');
    if (!box) {
      box = document.createElement('div'); box.className = 'ph-post-views';
      box.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg><span>— vistas</span>';
      const anchor = card.querySelector('.small-actions, .guest-post-actions');
      if (anchor) anchor.before(box); else card.append(box);
    }
    return box.querySelector('span');
  }
  function render(id) {
    const count = totals.get(id);
    const text = Number.isSafeInteger(count) ? format.format(count) + (count === 1 ? ' vista' : ' vistas') : '— vistas';
    for (const card of groups.get(id)?.nodes || []) {
      const label = badge(card); if (label.textContent !== text) label.textContent = text;
    }
  }
  function visible(card) {
    if (!card.isConnected || !card.getClientRects().length) return false;
    const r = card.getBoundingClientRect();
    const height = Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(0, r.top));
    const width = Math.max(0, Math.min(r.right, innerWidth) - Math.max(0, r.left));
    return height >= Math.min(r.height, innerHeight) * 0.5 && width >= Math.min(r.width, innerWidth) * 0.5 && height > 0 && width > 0;
  }
  async function getTotals(ids, epoch) {
    try {
      const response = await fetch('/api/community/post-views?ids=' + ids.join(','), {headers:headers(),cache:'no-store',credentials:'same-origin'});
      if (!response.ok || epoch !== generation) return;
      const data = await response.json();
      if (epoch !== generation) return;
      for (const [id,count] of Object.entries(data.views || {})) {
        if (Number.isSafeInteger(count) && count >= 0) {
          totals.set(id,Math.max(totals.get(id) || 0,count));
          delays.set(id,data.minimum_visible_ms?.[id] === 500 ? 500 : 1000);render(id);
        }
      }
      check();
    } catch {}
  }
  async function send(id,eventId,epoch,token) {
    if (epoch !== generation || token !== auth()) return;
    for (let attempt=0;attempt<2;attempt++) {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(),8000);
      try {
        const response = await fetch('/api/community/posts/' + id + '/view', {
          method:'POST',credentials:'same-origin',signal:controller.signal,
          headers:{...(token ? {Authorization:'Bearer '+token} : {}),'Content-Type':'application/json','X-ProHeat-Action':'view'},
          body:JSON.stringify({event_id:eventId})
        });
        if (!response.ok) return;
        const data = await response.json();
        if (epoch === generation && token === auth() && Number.isSafeInteger(data.views) && data.views >= 0) {
          totals.set(id,Math.max(totals.get(id) || 0,data.views));render(id);
        }
        return;
      } catch {
        if (attempt || epoch !== generation || token !== auth()) return;
      } finally { clearTimeout(timeout); }
    }
  }
  function stop(group) { clearTimeout(group.timer);group.timer=null;group.visible=false;group.sent=false;group.started=0;group.delay=0; }
  function check() {
    const allowed = !document.hidden && !document.querySelector('dialog[open]');
    for (const [id,group] of groups) {
      const isVisible = allowed && [...group.nodes].some(visible);
      if (!isVisible) { stop(group);continue; }
      if (!group.visible) {group.visible=true;group.started=performance.now();}
      if (group.sent) continue;
      const delay=delays.get(id) || 1000;
      if (group.timer && group.delay===delay) continue;
      clearTimeout(group.timer);group.delay=delay;
      const epoch=generation,token=currentAuth;
      group.timer=setTimeout(() => {
        group.timer=null;
        if (epoch!==generation || !group.visible || document.hidden || document.querySelector('dialog[open]') || ![...group.nodes].some(visible)) {stop(group);return;}
        group.sent=true;
        const eventId=crypto.randomUUID();
        // Serialize guest requests so one browser keeps the signed cookie from its first response.
        postsQueue=postsQueue.then(() => send(id,eventId,epoch,token)).catch(() => {});
      },Math.max(0,delay-(performance.now()-group.started)));
    }
  }
  function scan() {
    const newIds=[];
    for (const [id,group] of groups) {
      for (const card of group.nodes) if (!card.isConnected || identify(card)!==id) { group.nodes.delete(card);intersection?.unobserve(card); }
    }
    for (const card of document.querySelectorAll('article.post, article.guest-post, #sharedPost, #post.card')) {
      const id=identify(card);if(!id)continue;
      let group=groups.get(id);
      if(!group){group={nodes:new Set(),visible:false,timer:null,sent:false,started:0,delay:0};groups.set(id,group);}
      if(!group.nodes.has(card)){group.nodes.add(card);intersection?.observe(card);}
      render(id);
      if(!requested.has(id)){requested.add(id);newIds.push(id);}
    }
    for (const [id,group] of groups) if(!group.nodes.size){stop(group);groups.delete(id);}
    for(let i=0;i<newIds.length;i+=25)void getTotals(newIds.slice(i,i+25),generation);
    check();
  }
  function schedule() { if(queued)return;queued=true;requestAnimationFrame(() => {queued=false;scan();}); }
  function syncIdentity() {
    const token=auth();
    if(token===currentAuth)return;
    generation++;currentAuth=token;requested.clear();totals.clear();delays.clear();
    for(const group of groups.values())stop(group);
    schedule();
  }
  const intersection = 'IntersectionObserver' in window ? new IntersectionObserver(schedule,{threshold:[0,0.1,0.25,0.5,0.75,1]}) : null;
  const observer=new MutationObserver(schedule);
  observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['hidden','open']});
  addEventListener('scroll',schedule,{passive:true,capture:true});addEventListener('resize',schedule);
  addEventListener('storage',syncIdentity);addEventListener('pageshow',() => {syncIdentity();schedule();});
  document.addEventListener('visibilitychange',schedule);document.addEventListener('community-reset',syncIdentity);
  addEventListener('pagehide',() => {for(const group of groups.values())stop(group);});
  setInterval(syncIdentity,800);
  window.proheatPostViews={scan:schedule};schedule();
})();
