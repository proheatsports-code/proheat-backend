/* Public resources only. No APIs, sessions, media, reports or form replay. */
'use strict';
const CACHE='proheat-app-public-v1';
const PREFIX='proheat-app-public-';
const PUBLIC_ASSETS=[
 '/static/proheat-app/offline.html',
 '/static/proheat-app/offline.js?v=1',
 '/static/proheat-app/app.css?v=1',
 '/static/proheat-app/app.js?v=1',
 '/static/proheat-app/icon-192.png',
 '/static/proheat-app/icon-512.png',
 '/static/proheat-app/icon-maskable-512.png',
 '/static/proheat-app/apple-touch-icon.png'
];
const PUBLIC_KEYS=new Set(PUBLIC_ASSETS);
self.addEventListener('install',event=>{
 event.waitUntil((async()=>{
  const cache=await caches.open(CACHE);
  await cache.addAll(PUBLIC_ASSETS.map(url=>new Request(url,{cache:'reload',credentials:'omit'})));
 })());
});
self.addEventListener('activate',event=>{
 event.waitUntil((async()=>{
  for(const key of await caches.keys())if(key.startsWith(PREFIX)&&key!==CACHE)await caches.delete(key);
  await self.clients.claim();
 })());
});
self.addEventListener('message',event=>{
 if(event.data?.type==='PH_APP_ACTIVATE')self.skipWaiting();
});
self.addEventListener('fetch',event=>{
 const request=event.request,url=new URL(request.url);
 if(request.method!=='GET'||url.origin!==self.location.origin||request.headers.has('Authorization')||request.headers.has('Range'))return;
 const key=url.pathname+url.search;
 if(PUBLIC_KEYS.has(key)){
  event.respondWith((async()=>{const cache=await caches.open(CACHE);return await cache.match(key)||fetch(request);})());return;
 }
 // Every module page remains network-only. A failed navigation gets a generic
 // public connection screen, never a cached authenticated page or API response.
 const modulePage=['/','/app','/app/','/comunidad','/comunidad/','/quinielas','/quinielas/'].includes(url.pathname)||url.pathname.startsWith('/quinielas/');
 if(request.mode==='navigate'&&modulePage){
  event.respondWith((async()=>{
   try{return await fetch(request);}catch{
    const cache=await caches.open(CACHE),offline=await cache.match('/static/proheat-app/offline.html');
    if(!offline)return Response.error();
    return new Response(await offline.text(),{status:503,headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}});
   }
  })());
 }
});
