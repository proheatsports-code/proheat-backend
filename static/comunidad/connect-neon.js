'use strict';
(()=>{
const hero=document.querySelector('.connect-hero');if(hero)hero.setAttribute('aria-label','La pasión se vive en Connect: fútbol, básquetbol y béisbol');
const title=document.getElementById('feedTitle');if(title)title.textContent='Publicaciones en Connect';
const discovery=document.querySelector('.discovery');if(discovery&&!discovery.querySelector('[data-neon-features]')){const cards=document.createElement('div');cards.dataset.neonFeatures='1';cards.innerHTML='<section class="card neon-feature"><span class="neon-icon" aria-hidden="true">◎</span><h2>Picks gratuitas</h2><p>Consulta los pronósticos publicados por ProHeat Sports.</p><a class="button" href="/?vista=clasica" target="_top">Ver picks oficiales →</a></section><section class="card neon-feature"><span class="neon-icon" aria-hidden="true">▥</span><h2>Análisis deportivo</h2><p>Estadísticas, pronósticos y contenido de ProHeat.</p><a class="button" href="/?vista=clasica" target="_top">Ver análisis →</a></section><section class="card neon-feature"><span class="neon-icon" aria-hidden="true">♜</span><h2>Quinielas y torneos</h2><p>Crea tu quiniela gratis y compite con tu comunidad.</p><a class="button" href="/quinielas/" data-free-quinielas target="_top">Crear quiniela gratis →</a></section>';discovery.prepend(cards);}
const home=document.querySelector('header nav a[href="/"]');if(home){home.href='/?vista=clasica';home.textContent='Picks y análisis';}
// The homepage hosts the same real Connect feed, not a copy with invented activity.
if(window.parent!==window){document.querySelectorAll('header a').forEach(a=>{a.target='_top';});}
const local=['127.0.0.1','localhost'].includes(location.hostname);document.querySelectorAll('[data-free-quinielas]').forEach(a=>{a.href=local?'http://127.0.0.1:5173/quinielas/':'/quinielas/';});
})();
