'use strict';
(() => {
  const header = document.querySelector('body > header');
  const welcome = document.getElementById('welcome');
  const app = document.getElementById('app');
  const hero = document.querySelector('.connect-hero');
  if (!header || !welcome || !app || !hero || document.getElementById('guestHome')) return;
  const originalNav = header.querySelector('nav');
  const navigation = document.createElement('nav');
  navigation.id = 'guestNavigation';
  navigation.setAttribute('aria-label', 'Acceso a ProHeat Sports');
  navigation.hidden = true;
  navigation.innerHTML = '<a class="button primary guest-register" href="/registro" target="_top">Registrarse</a><a class="button guest-login" href="/comunidad/?entrar=1#loginForm" target="_top">Iniciar sesión</a><a class="button guest-secondary" href="/?vista=clasica" target="_top">Picks gratuitas</a><a class="button guest-secondary" href="/quinielas/" target="_top">Quinielas</a>';
  header.append(navigation);
  const home = document.createElement('main');
  home.id = 'guestHome';
  home.hidden = true;
  home.innerHTML = '<section class="guest-heading"><h1>Publicaciones en Connect</h1><p>Vive la comunidad. Regístrate para publicar y comentar.</p><a href="/comunidad/?entrar=1" target="_top">¿Ya tienes cuenta? Iniciar sesión →</a></section><p id="guestFeedStatus" role="status" aria-live="polite"></p><section id="guestFeed" aria-label="Publicaciones públicas de Connect"></section><button id="guestMore" class="wide" type="button" hidden>Ver más publicaciones</button>';
  hero.after(home);
  const feed = home.querySelector('#guestFeed');
  const status = home.querySelector('#guestFeedStatus');
  const more = home.querySelector('#guestMore');
  const login = document.getElementById('loginForm');
  if (login) {
    const back = document.createElement('a');
    back.href = '/'; back.target = '_top'; back.textContent = '← Ver publicaciones de Connect';
    back.className = 'guest-back'; login.prepend(back);
    const register = login.querySelector('a[href="/registro"]');
    if (register) register.target = '_top';
  }
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const sports = {football:'Fútbol',american_football:'Fútbol americano',basketball:'Básquetbol',baseball:'Béisbol',hockey:'Hockey',boxing:'Boxeo',other:'Otros deportes'};
  const mediaPath = value => /^\/api\/community\/shared\/posts\/\d+\/media(?:\?index=\d+)?$/.test(value || '') ? value : '';
  const permalink = id => '/comunidad/publicacion/' + Number(id);
  function safeLink(value) {
    if (!value) return '';
    try { const u = new URL(value, location.origin); return u.protocol === 'https:' && !u.username && !u.password ? u.href : ''; }
    catch { return ''; }
  }
  function render(p) {
    const images = (p.images || []).map(mediaPath).filter(Boolean);
    let media = '';
    if (images.length > 1) {
      media = '<section class="ph-carousel" aria-label="Imágenes de la publicación"><div class="ph-slides">' + images.map((url,i) => `<div class="ph-slide"><img class="post-image" src="${esc(url)}" alt="Imagen ${i+1} de ${images.length}" loading="${i ? 'lazy' : 'eager'}"></div>`).join('') + '</div><div class="ph-navigation"><button type="button" data-slide-step="-1" aria-label="Imagen anterior">‹</button><span data-slide-count>1 / '+images.length+'</span><button type="button" data-slide-step="1" aria-label="Imagen siguiente">›</button></div></section>';
    } else if (images.length) {
      media = `<img class="post-image" src="${esc(images[0])}" alt="Imagen de la publicación" loading="eager">`;
    } else if (p.media_type?.startsWith('video/') && mediaPath(p.media_url)) {
      media = `<video class="post-video guest-video" controls muted playsinline preload="metadata" poster="/api/community/shared/posts/${Number(p.id)}/preview.jpg" src="${esc(mediaPath(p.media_url))}" aria-label="Video de la publicación"></video>`;
    }
    const external = window.ConnectExternal?.render(p.link, 'guest-post-'+p.id) || '';
    const link = !external && safeLink(p.link);
    const pick = p.pick ? `<section class="report"><strong>${esc(p.pick.event)}</strong><p>${esc(p.pick.market)} · ${esc(p.pick.selection)} · Cuota ${esc(p.pick.odds)} · ${esc(p.pick.units)} unidades</p></section>` : '';
    return `<article class="card post guest-post"><div class="post-head"><span class="avatar" aria-hidden="true">${esc(p.author?.[0] || 'P')}</span><div class="post-author"><strong>${esc(p.author)}</strong><small>${esc(new Date(p.created_at*1000).toLocaleString('es-MX'))}</small></div><span class="tag">${esc(sports[p.sport] || p.sport)}</span></div>${p.is_official ? '<span class="tag official-badge">Publicación oficial · Administrador</span>' : ''}<p class="post-text">${esc(p.content)}</p>${pick}${(p.corrections || []).map(c=>'<p>Corrección: '+esc(c.note)+'</p>').join('')}${media}${external}${link ? `<a class="button" href="${esc(link)}" target="_blank" rel="noopener noreferrer">Ver enlace →</a>` : ''}<div class="guest-post-actions"><span>♡ ${Number(p.likes)||0} Me gusta · ${Number(p.comments)||0} comentarios</span><a href="${permalink(p.id)}" target="_top">Ver publicación →</a></div></article>`;
  }
  let active = false, loading = false, next = null, generation = 0, controller = new AbortController();
  const seen = new Set();
  function pauseVideos() { home.querySelectorAll('video').forEach(v => v.pause()); }
  function stop() {
    generation++; controller.abort(); controller = new AbortController(); loading = false;
    pauseVideos(); feed.replaceChildren(); seen.clear(); next = null; status.textContent = ''; more.hidden = true;
  }
  async function load(append = false) {
    if (!active || loading || (append && !next)) return;
    const request = generation;
    loading = true; more.disabled = true; status.textContent = 'Cargando publicaciones…';
    try {
      const response = await fetch('/api/community/public-feed?limit=12'+(append?'&before='+next:''), {cache:'no-store', signal:controller.signal});
      if (!response.ok) throw Error('No se pudieron cargar las publicaciones. Pulsa Actualizar para reintentar.');
      const data = await response.json();
      if (request !== generation || !active) return;
      for (const post of data.items) {
        if (!Number.isInteger(post.id) || seen.has(post.id)) continue;
        seen.add(post.id); feed.insertAdjacentHTML('beforeend', render(post));
      }
      next = data.next; more.hidden = !next;
      status.textContent = seen.size ? '' : 'Todavía no hay publicaciones públicas disponibles.';
      window.proheatCarousel?.scan(feed); window.ConnectExternal?.scan(feed);
      for (const video of feed.querySelectorAll('video:not([data-guest-bound])')) {
        video.dataset.guestBound = '1'; video.loop = false;
        video.addEventListener('play', () => {
          for (const other of home.querySelectorAll('video')) if (other !== video) other.pause();
          document.dispatchEvent(new Event('connect-native-playing'));
        });
      }
    } catch (error) {
      if (error.name === 'AbortError' || request !== generation) return;
      status.textContent = error.message;
      more.hidden = false; more.textContent = 'Actualizar';
    } finally {
      if (request === generation) { loading = false; more.disabled = false; }
    }
  }
  const hide = (element, value) => { if (element && element.hidden !== value) element.hidden = value; };
  function sync() {
    const signed = Boolean(localStorage.getItem('token')) && localStorage.getItem('proheat_manual_logout') !== '1';
    const show = !signed && new URLSearchParams(location.search).get('entrar') !== '1';
    document.body.classList.toggle('connect-guest-mode', !signed);
    hide(navigation, signed); hide(originalNav, !signed); hide(home, !show);
    if (!signed) hide(welcome, show);
    if (show !== active) {
      active = show; stop();
      if (active) load();
    }
  }
  more.addEventListener('click', () => { more.textContent = 'Ver más publicaciones'; load(Boolean(next)); });
  document.addEventListener('community-reset', () => queueMicrotask(sync));
  document.addEventListener('connect-external-playing', pauseVideos);
  window.addEventListener('pagehide', pauseVideos);
  window.addEventListener('storage', sync);
  window.addEventListener('pageshow', sync);
  const observer = new MutationObserver(sync);
  observer.observe(app, {attributes:true,attributeFilter:['hidden']});
  observer.observe(welcome, {attributes:true,attributeFilter:['hidden']});
  sync();
})();
