'use strict';
(()=>{
 if(!['/','/index.html','/static/index.html'].includes(location.pathname)||new URLSearchParams(location.search).get('vista')==='clasica'||window.parent!==window)return;
 const host=document.createElement('main');host.id='proheat-connect-home';const frame=document.createElement('iframe');frame.src='/comunidad/?inicio=1';frame.title='ProHeat Connect: publicaciones y creación';frame.allow='autoplay; fullscreen; picture-in-picture';frame.setAttribute('allowfullscreen','');host.append(frame);document.body.append(host);document.body.classList.add('proheat-connect-home-active');document.title='ProHeat Sports | Connect';
})();
