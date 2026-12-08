'use strict';
(()=>{
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function parse(value){try{const u=new URL(value);if(u.protocol!=='https:'||u.username||u.password||(u.port&&u.port!=='443'))return null;
 const h=u.hostname.toLowerCase(),p=u.pathname;let m,id,provider,url;
 if(['youtube.com','www.youtube.com','m.youtube.com','youtu.be'].includes(h)){
 id=h==='youtu.be'?p.slice(1):p==='/watch'?u.searchParams.get('v'):p.match(/^\/(?:shorts|embed|live)\/([\w-]{11})\/?$/)?.[1];
 if(!/^[\w-]{11}$/.test(id||''))return null;provider='youtube';url='https://www.youtube.com/watch?v='+id;
 }else if(['instagram.com','www.instagram.com'].includes(h)&&(m=p.match(/^\/(p|reel|tv)\/([\w-]{1,80})\/?$/))){provider='instagram';id=m[2];url=`https://www.instagram.com/${m[1]}/${id}/`;
 }else if(['tiktok.com','www.tiktok.com','m.tiktok.com'].includes(h)&&(m=p.match(/^\/@([\w.]{1,64})\/(video|photo)\/(\d{5,25})\/?$/))){provider='tiktok';id=m[3];url=`https://www.tiktok.com/@${m[1]}/${m[2]}/${id}`;
 }else if(['facebook.com','www.facebook.com','m.facebook.com','web.facebook.com'].includes(h)){
 if(!(/^\/(?:[\w.-]+\/)?(?:videos|posts|reel)\/[\w.-]{1,120}\/?$/.test(p)||(['/watch','/watch/','/video.php'].includes(p)&&/^\d{5,30}$/.test(u.searchParams.get('v')||''))||(['/photo','/photo.php','/story.php','/permalink.php'].includes(p)&&(u.searchParams.get('fbid')||u.searchParams.get('story_fbid')))))return null;
 provider='facebook';url='https://www.facebook.com'+p+u.search;id=url;
 }else return null;
 return {provider,id,url};}catch{return null;}}
const names={youtube:'YouTube',tiktok:'TikTok',instagram:'Instagram',facebook:'Facebook'};
function source(d){switch(d.provider){case 'youtube':return `https://www.youtube.com/embed/${d.id}?enablejsapi=1&origin=${encodeURIComponent(location.origin)}&playsinline=1&autoplay=0&mute=1&loop=0&rel=0`;case 'tiktok':return `https://www.tiktok.com/player/v1/${d.id}?autoplay=0&loop=0&controls=1&description=1`;case 'instagram':return d.url+'embed/';case 'facebook':return 'https://www.facebook.com/plugins/'+(/\/videos\/|\/reel\/|\/watch|video.php/.test(d.url)?'video.php':'post.php')+'?href='+encodeURIComponent(d.url)+'&show_text=true&width=500&autoplay=false';}}
function render(value,key='',preview=false){const d=parse(value);if(!d)return '';const name=names[d.provider];return `<section class="connect-external ${d.provider}" data-external-key="${esc(key||d.url)}" data-external-provider="${d.provider}" data-external-url="${esc(d.url)}" data-external-preview="${preview}"><header><strong>${name}</strong><a href="${esc(d.url)}" target="_blank" rel="noopener noreferrer">Ver original ↗</a></header><iframe src="${esc(source(d))}" title="Publicación de ${name}" loading="eager" allow="autoplay; encrypted-media; fullscreen; picture-in-picture" allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe><footer><p class="external-status" role="status"></p>${['instagram','facebook'].includes(d.provider)?'La reproducción depende del reproductor original. ':''}Si el contenido no está disponible, <a href="${esc(d.url)}" target="_blank" rel="noopener noreferrer">ábrelo en ${name}</a>.</footer></section>`;}
const entries=new Map(),completed=new Set();let current=null,ytPromise=null;
function youtubeAPI(){if(window.YT?.Player)return Promise.resolve(window.YT);if(ytPromise)return ytPromise;ytPromise=new Promise((resolve,reject)=>{const previous=window.onYouTubeIframeAPIReady;window.onYouTubeIframeAPIReady=()=>{previous?.();resolve(window.YT);};const s=document.createElement('script');s.src='https://www.youtube.com/iframe_api';s.onerror=()=>reject(Error('YouTube no disponible'));document.head.append(s);});return ytPromise;}
function send(s,type,value){s.frame.contentWindow?.postMessage({'x-tiktok-player':true,type,value},'https://www.tiktok.com');}
function pause(s){if(s.provider==='youtube')s.player?.pauseVideo?.();if(s.provider==='tiktok')send(s,'pause');}
function choose(){let best=null,ratio=0;if(!document.hidden)for(const s of entries.values())if(s.root.isConnected&&!s.preview&&!s.userPaused&&!completed.has(s.key)&&s.ratio>=.6&&s.ratio>ratio){best=s;ratio=s.ratio;}
 if(best===current)return;for(const s of entries.values())if(s!==best)pause(s);current=best;if(!best||!best.ready||best.started&&best.ended)return;
 // Automatic playback can be blocked by browser policy; official controls remain usable.
 if(best.provider==='youtube'){best.player?.mute();best.player?.playVideo();}if(best.provider==='tiktok'){send(best,'mute');send(best,'play');}best.started=true;
}
const observer=typeof IntersectionObserver==='function'?new IntersectionObserver(events=>{for(const e of events){const s=entries.get(e.target);if(s)s.ratio=e.isIntersecting?e.intersectionRatio:0;}choose();},{threshold:[0,.6,.8,1]}):null;
function finish(s){s.ended=true;completed.add(s.key);s.root.querySelector('.external-status').textContent='Video finalizado. No se repetirá automáticamente.';if(current===s)current=null;choose();}
function scan(root=document){for(const [node,s]of entries)if(!node.isConnected){pause(s);observer?.unobserve(node);s.player?.destroy?.();entries.delete(node);if(current===s)current=null;}
 for(const node of root.querySelectorAll('.connect-external')){if(entries.has(node))continue;const s={root:node,frame:node.querySelector('iframe'),provider:node.dataset.externalProvider,key:node.dataset.externalKey,preview:node.dataset.externalPreview==='true',ratio:0,ready:false,started:false,ended:false,userPaused:false};entries.set(node,s);observer?.observe(node);
 if(s.provider==='youtube')youtubeAPI().then(YT=>{if(!node.isConnected)return;s.player=new YT.Player(s.frame,{events:{onReady:()=>{s.ready=true;if(current===s)current=null;choose();},onStateChange:e=>{if(e.data===0)finish(s);if(e.data===1){for(const other of entries.values())if(other!==s)pause(other);document.dispatchEvent(new Event('connect-external-playing'));}if(e.data===2&&current===s&&s.ratio>=.6&&!document.hidden){s.userPaused=true;current=null;}},onError:()=>{node.querySelector('.external-status').textContent='No se puede reproducir aquí. Usa Ver original.';}}});}).catch(()=>{node.querySelector('.external-status').textContent='Usa los controles del reproductor o Ver original.';});
 }choose();}
window.addEventListener('message',e=>{if(e.origin!=='https://www.tiktok.com')return;const d=e.data;if(!d||d['x-tiktok-player']!==true)return;const s=[...entries.values()].find(x=>x.provider==='tiktok'&&x.frame.contentWindow===e.source);if(!s)return;if(d.type==='onPlayerReady'){s.ready=true;send(s,'mute');if(current===s)current=null;choose();}if(d.type==='onStateChange'&&d.value===0)finish(s);if(d.type==='onStateChange'&&d.value===1){for(const other of entries.values())if(other!==s)pause(other);document.dispatchEvent(new Event('connect-external-playing'));}});
document.addEventListener('visibilitychange',()=>{if(document.hidden){for(const s of entries.values())pause(s);current=null;}else choose();});
window.addEventListener('pagehide',()=>{for(const s of entries.values())pause(s);current=null;});
document.addEventListener('community-reset',()=>{for(const s of entries.values()){pause(s);s.player?.destroy?.();}entries.clear();completed.clear();observer?.disconnect();current=null;});
document.addEventListener('connect-native-playing',()=>{for(const s of entries.values())pause(s);current=null;});
let queued=false;new MutationObserver(()=>{if(queued)return;queued=true;queueMicrotask(()=>{queued=false;scan();});}).observe(document.body,{childList:true,subtree:true});
function setup(){const input=document.getElementById('postLink');if(!input)return;const box=document.createElement('div');box.className='external-composer-preview';input.closest('label').after(box);let timer;input.addEventListener('input',()=>{clearTimeout(timer);timer=setTimeout(()=>{box.innerHTML=render(input.value,'composer-preview',true);scan(box);},500);});document.getElementById('composer')?.addEventListener('reset',()=>{box.replaceChildren();});document.getElementById('createDialog')?.addEventListener('close',()=>{box.replaceChildren();});}
window.ConnectExternal={parse,render,scan};setup();scan();
})();
