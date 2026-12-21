"""Opt-in publishing to the configured official Instagram; no secrets in responses."""
import asyncio
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import Request as URLRequest, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError
from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse
import community_auto_moderation as moderation
import community_carousels as carousel

SCHEMA = '''CREATE TABLE IF NOT EXISTS community_instagram_jobs (
 post_id INTEGER PRIMARY KEY, owner TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, next_at INTEGER NOT NULL DEFAULT 0,
 container_id TEXT NOT NULL DEFAULT '', remote_id TEXT NOT NULL DEFAULT '',
 error TEXT NOT NULL DEFAULT '', grant_token TEXT NOT NULL DEFAULT '', expires INTEGER NOT NULL DEFAULT 0,
 exports TEXT NOT NULL DEFAULT '[]', snapshot TEXT NOT NULL DEFAULT '', lease TEXT NOT NULL DEFAULT '', lease_until INTEGER NOT NULL DEFAULT 0);
 CREATE INDEX IF NOT EXISTS community_instagram_due ON community_instagram_jobs(status,next_at);'''
ACTIVE = ('pending', 'preparing', 'processing', 'publishing')
LABELS = {'pending':'Pendiente', 'preparing':'Preparando', 'processing':'Procesando en Instagram',
          'publishing':'Confirmando envÃ­o', 'published':'Publicada', 'error':'Error',
          'review':'Revisar envÃ­o', 'cancelled':'Cancelada'}

def enabled():
    return os.getenv('PROHEAT_INSTAGRAM_ENABLED','false').lower() == 'true'

def allowed(u):
    ids = os.getenv('PROHEAT_INSTAGRAM_ADMIN_IDS','admin_default_001').split(',')
    return u.get('role') == 'superadmin' and u.get('user_id') in {x.strip() for x in ids}

def config():
    token = os.getenv('PROHEAT_INSTAGRAM_ACCESS_TOKEN','')
    account = os.getenv('PROHEAT_INSTAGRAM_ACCOUNT_ID','')
    origin = os.getenv('PROHEAT_PUBLIC_BASE_URL','https://www.proheatsports.com').rstrip('/')
    p = urlsplit(origin)
    version = os.getenv('PROHEAT_META_GRAPH_VERSION','v27.0')
    if not token or not re.fullmatch(r'\d{5,30}',account) or not re.fullmatch(r'v\d+\.\d+',version):
        raise HTTPException(503,'Falta configurar Instagram en el servidor.')
    if p.scheme != 'https' or not p.hostname or p.username or p.password or p.query or p.fragment or p.path:
        raise HTTPException(503,'PROHEAT_PUBLIC_BASE_URL debe ser el origen HTTPS pÃºblico sin rutas.')
    return token, account, origin, version

def validate(c, payload, u):
    if not getattr(payload,'publish_instagram',False): return
    if not allowed(u): raise HTTPException(403,'Solo la cuenta oficial autorizada puede publicar en Instagram.')
    if not enabled(): raise HTTPException(409,'La publicaciÃ³n en Instagram estÃ¡ desactivada en el servidor.')
    config()
    if payload.channel_id: raise HTTPException(422,'Instagram solo admite publicaciones del muro pÃºblico.')
    if len(payload.content) > 2200: raise HTTPException(422,'Instagram admite hasta 2200 caracteres. Acorta el texto.')
    mids = carousel.payload_ids(payload)
    if not mids: raise HTTPException(422,'Para Instagram adjunta una imagen o video; los enlaces externos no se copian.')
    for mid in mids:
        row = c.execute('SELECT mime FROM community_media WHERE id=? AND user_id=?',(mid,u['user_id'])).fetchone()
        if not row or row['mime'] not in {'image/jpeg','image/png','image/webp','video/mp4'}:
            raise HTTPException(422,'Instagram admite imÃ¡genes JPEG/PNG/WebP y videos MP4. Convierte el WebM antes de enviarlo.')
        if len(mids)>1 and not row['mime'].startswith('image/'):
            raise HTTPException(422,'Para Instagram usa un video individual o un carrusel de imÃ¡genes.')

def enqueue(c, payload, u, pid, now):
    if getattr(payload,'publish_instagram',False):
        validate(c,payload,u)
        c.execute('INSERT INTO community_instagram_jobs(post_id,owner,created_at,updated_at) VALUES (?,?,?,?)',
                  (pid,u['user_id'],now,now))

def summary(row):
    return {k:row[k] for k in ('post_id','status','created_at','updated_at','remote_id','error')}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

class Graph:
    def call(self, method, path, data=None):
        token, _, _, version = config()
        if not re.fullmatch(r'[A-Za-z0-9_/]+',path): raise RuntimeError('Invalid Graph path')
        url='https://graph.facebook.com/'+version+'/'+path
        body=None
        if method=='GET': url += '?'+urlencode(data or {})
        else: body=urlencode(data or {}).encode()
        request=URLRequest(url,data=body,method=method,headers={'Authorization':'Bearer '+token,'Content-Type':'application/x-www-form-urlencoded'})
        try:
            with build_opener(NoRedirect).open(request,timeout=35) as res:
                raw=res.read(2_000_001)
                if len(raw)>2_000_000: raise RuntimeError('Graph response too large')
                return json.loads(raw)
        except HTTPError as e:
            # Meta messages may include URLs or credentials. Store codes, never raw errors.
            try: code=json.loads(e.read(100_000)).get('error',{}).get('code','')
            except Exception: code=''
            raise RuntimeError('Instagram rechazÃ³ la solicitud (HTTP '+str(e.code)+', cÃ³digo '+str(code)+').') from None
        except Exception:
            raise RuntimeError('No se pudo confirmar la respuesta de Instagram. Revisa el estado antes de reintentar.') from None

class Service:
    def __init__(self,ctx,graph=None):
        self.ctx=ctx; self.db=ctx['db']; self.graph=graph or Graph(); self.task=None; self.stop=None
        self.folder=Path(ctx['media_dir'])/'instagram_exports'
    def current(self,c,job):
        p=c.execute('SELECT * FROM community_posts WHERE id=?',(job['post_id'],)).fetchone()
        if not p or p['deleted'] or p['hidden']: raise HTTPException(409,'La publicaciÃ³n fue retirada u ocultada.')
        u=c.execute('SELECT * FROM users WHERE user_id=?',(job['owner'],)).fetchone()
        if not u or not allowed(dict(u)): raise HTTPException(403,'La cuenta ya no estÃ¡ autorizada.')
        self.ctx['get_post'](c,p['id'],dict(u)) # Includes moderation, membership and account checks.
        if c.execute('SELECT 1 FROM community_post_channels WHERE post_id=?',(p['id'],)).fetchone():
            raise HTTPException(403,'No se envÃ­a contenido de canales privados.')
        mids=carousel.ids(c,p['id'],p['media_id'])
        if not mids or len(p['content'])>2200: raise HTTPException(409,'Revisa el texto o los archivos de la publicaciÃ³n.')
        media=[]
        for mid in mids:
            row=c.execute('SELECT * FROM community_media WHERE id=?',(mid,)).fetchone()
            if not row or not moderation.available(c,mid): raise HTTPException(409,'Archivo pendiente o rechazado por moderaciÃ³n.')
            media.append(dict(row))
        return dict(p),media
    def update(self,pid,nonce,**values):
        with self.db(True) as c:
            keys=list(values);args=[values[k] for k in keys]
            return c.execute('UPDATE community_instagram_jobs SET '+','.join(k+'=?' for k in keys)+' WHERE post_id=? AND lease=?',args+[pid,nonce]).rowcount==1
    def claim(self,pid,now):
        nonce=secrets.token_hex(24)
        with self.db(True) as c:
            j=c.execute('SELECT * FROM community_instagram_jobs WHERE post_id=?',(pid,)).fetchone()
            if not j or j['status'] not in ACTIVE or j['next_at']>now or j['lease_until']>now:return None
            c.execute('UPDATE community_instagram_jobs SET lease=?,lease_until=? WHERE post_id=?',(nonce,now+600,pid))
            return dict(j),nonce
    def prepare_exports(self,job,media):
        from PIL import Image, ImageOps
        self.folder.mkdir(parents=True,exist_ok=True)
        exports=[]
        for i,m in enumerate(media):
            source=Path(self.ctx['media_dir'])/m['filename']
            if source.parent.resolve()!=Path(self.ctx['media_dir']).resolve() or not source.is_file():
                raise HTTPException(409,'Archivo adjunto no disponible.')
            if m['mime'].startswith('image/'):
                name=f'{job["post_id"]}-{secrets.token_hex(12)}.jpg'
                target=self.folder/name
                with Image.open(source) as original:
                    
                    if original.width*original.height>40_000_000:raise HTTPException(422,'Imagen demasiado grande para exportar.')
                    original.load(); im=ImageOps.exif_transpose(original).convert('RGBA')
                    # Export only. Original Connect media is never modified or cropped.
                    ratio=im.width/im.height
                    w,h=(1080,1350) if ratio<0.8 else (1080,566) if ratio>1.91 else (1080,round(1080/ratio))
                    if len(media)>1:w=h=1080
                    im.thumbnail((w,h))
                    canvas=Image.new('RGB',(w,h),'black');canvas.paste(im,((w-im.width)//2,(h-im.height)//2),im)
                    canvas.save(target,'JPEG',quality=90)
                exports.append({'name':name,'mime':'image/jpeg','mid':m['id']})
            elif len(media)==1 and m['mime']=='video/mp4':
                exports.append({'name':m['filename'],'mime':'video/mp4','mid':m['id']})
            else:raise HTTPException(422,'Formato no compatible con Instagram.')
        return exports
    def process(self,pid,now=None):
        if not enabled() or not self.ctx['enabled']():return
        now=int(time.time()) if now is None else now
        claimed=self.claim(pid,now)
        if not claimed:return
        job,nonce=claimed; publishing=job['status']=='publishing'
        try:
            _,account,origin,_=config()
            with self.db() as c:
                # While moderation is pending keep the job waiting, not public.
                p=c.execute('SELECT * FROM community_posts WHERE id=?',(pid,)).fetchone()
                mids=carousel.ids(c,pid,p['media_id']) if p else []
                if p and not p['deleted'] and not p['hidden'] and any(not moderation.available(c,m) for m in mids):
                    if publishing: raise HTTPException(409,'El contenido cambiÃ³ durante la confirmaciÃ³n del envÃ­o.')
                    self.update(pid,nonce,next_at=now+30,error='Esperando aprobaciÃ³n de todos los archivos.');return
                post,media=self.current(c,job)
            cid=job['container_id']
            if publishing:
                status=self.graph.call('GET',cid,{'fields':'status_code'}).get('status_code') if cid else ''
                self.update(pid,nonce,status='published' if status=='PUBLISHED' else 'review',error='' if status=='PUBLISHED' else 'EnvÃ­o sin confirmaciÃ³n. Comprueba Instagram; no se reenviarÃ¡ automÃ¡ticamente.',updated_at=now)
                return
            if not cid:
                self.update(pid,nonce,status='preparing',updated_at=now)
                exports=self.prepare_exports(job,media);grant=secrets.token_urlsafe(32)
                self.update(pid,nonce,exports=json.dumps(exports),grant_token=grant,expires=now+86400,snapshot=json.dumps([post['content'],[m['id'] for m in media]]))
                children=[]
                for i,e in enumerate(exports):
                    url=f'{origin}/api/community/instagram/media/{pid}/{i}/{grant}'
                    data={'image_url':url} if e['mime']=='image/jpeg' else {'video_url':url,'media_type':'REELS'}
                    if len(exports)>1:data['is_carousel_item']='true'
                    elif post['content']:data['caption']=post['content']
                    children.append(str(self.graph.call('POST',account+'/media',data)['id']))
                if len(children)>1:
                    cid=str(self.graph.call('POST',account+'/media',{'media_type':'CAROUSEL','children':','.join(children),'caption':post['content']})['id'])
                else:cid=children[0]
                self.update(pid,nonce,status='processing',container_id=cid,updated_at=now,next_at=now+15,error='')
                return
            status=self.graph.call('GET',cid,{'fields':'status_code'}).get('status_code')
            if status=='IN_PROGRESS':
                if now-job['created_at']>86400:raise HTTPException(409,'Instagram no terminÃ³ el procesamiento. Revisa la publicaciÃ³n.')
                self.update(pid,nonce,next_at=now+30);return
            if status=='PUBLISHED':self.update(pid,nonce,status='published',updated_at=now,error='');return
            if status!='FINISHED':raise HTTPException(409,'Instagram no pudo procesar el archivo. Estado: '+str(status))
            # Recheck withdrawal and moderation immediately before external publication.
            if not enabled():return
            with self.db() as c:
                latest,latest_media=self.current(c,job)
                if job['snapshot']!=json.dumps([latest['content'],[m['id'] for m in latest_media]]):
                    raise HTTPException(409,'La publicaciÃ³n cambiÃ³ durante la preparaciÃ³n. Reintenta para enviar la versiÃ³n actual.')
            # Commit intent BEFORE sending. A crash/timeout can never trigger a blind resend.
            if not self.update(pid,nonce,status='publishing',updated_at=now):return
            publishing=True
            result=self.graph.call('POST',account+'/media_publish',{'creation_id':cid})
            self.update(pid,nonce,status='published',remote_id=str(result['id']),updated_at=now,error='')
        except Exception as e:
            detail=e.detail if isinstance(e,HTTPException) else str(e) if isinstance(e,RuntimeError) else 'No se pudo preparar el envÃ­o. Revisa el archivo y la configuraciÃ³n.'
            # HTTP errors are sanitized; arbitrary exceptions never reach clients.
            self.update(pid,nonce,status='publishing' if publishing else 'error',next_at=now+30,updated_at=now,error=str(detail)[:300])
        finally:
            self.update(pid,nonce,lease='',lease_until=0)
    def cleanup(self):
        if not self.folder.is_dir():return
        cutoff=time.time()-172800
        for path in self.folder.glob('*.jpg'):
            if path.is_file() and path.stat().st_mtime<cutoff:path.unlink(missing_ok=True)
    def tick(self):
        self.cleanup()
        if not enabled():return
        with self.db() as c:
            ids=[x[0] for x in c.execute("SELECT post_id FROM community_instagram_jobs WHERE status IN ('pending','preparing','processing','publishing') AND next_at<=? ORDER BY post_id LIMIT 10",(int(time.time()),))]
        for pid in ids:self.process(pid)
    async def loop(self):
        while not self.stop.is_set():
            try:await asyncio.to_thread(self.tick)
            except Exception:pass # Do not log credential-bearing exceptions.
            try:await asyncio.wait_for(self.stop.wait(),timeout=15)
            except asyncio.TimeoutError:pass
    async def start(self):
        if not self.ctx['enabled']():return
        with self.db() as c:c.executescript(SCHEMA)
        self.stop=asyncio.Event();self.task=asyncio.create_task(self.loop())
    async def shutdown(self):
        if self.task:self.stop.set();await self.task

def install(app,native,ctx):
    service=Service(ctx);app.state.community_instagram=service
    app.router.add_event_handler('startup',service.start)
    app.router.add_event_handler('shutdown',service.shutdown)
    actor=ctx['actor']
    def official(u):
        if not allowed(u):raise HTTPException(403,'Solo la cuenta oficial autorizada.')
    @app.get('/api/community/instagram/status')
    def status(u=Depends(actor)):
        if not allowed(u):return {'authorized':False,'enabled':False}
        try:config();ready=True
        except HTTPException:ready=False
        return {'authorized':True,'enabled':enabled(),'configured':ready}
    @app.post('/api/community/instagram/check')
    def check(u=Depends(actor)):
        official(u);_,account,_,_=config()
        result=service.graph.call('GET',account,{'fields':'id,username'})
        if str(result.get('id'))!=account:raise HTTPException(409,'La cuenta configurada no coincide.')
        return {'ok':True,'username':result.get('username'),'account_id':account,'publishing_enabled':enabled()}
    @app.get('/api/community/instagram/jobs')
    def jobs(u=Depends(actor)):
        official(u)
        with ctx['db']() as c:
            return {'items':[summary(r) for r in c.execute('SELECT * FROM community_instagram_jobs WHERE owner=? ORDER BY post_id DESC LIMIT 50',(u['user_id'],))]}
    @app.post('/api/community/instagram/jobs/{pid}/retry')
    def retry(pid:int,u=Depends(actor)):
        official(u)
        if not enabled():raise HTTPException(409,'Instagram estÃ¡ desactivado.')
        with ctx['db'](True) as c:
            j=c.execute('SELECT * FROM community_instagram_jobs WHERE post_id=? AND owner=?',(pid,u['user_id'])).fetchone()
            if not j or j['status']!='error' or j['lease_until']>time.time():raise HTTPException(409,'Solo se reintentan errores previos al envÃ­o. Los envÃ­os dudosos requieren revisiÃ³n en Instagram.')
            service.current(c,j)
            c.execute("UPDATE community_instagram_jobs SET status='pending',container_id='',error='',next_at=0 WHERE post_id=?",(pid,))
        return {'ok':True}
    @app.post('/api/community/instagram/jobs/{pid}/cancel')
    def cancel(pid:int,u=Depends(actor)):
        official(u)
        with ctx['db'](True) as c:
            n=c.execute("UPDATE community_instagram_jobs SET status='cancelled',grant_token='',updated_at=? WHERE post_id=? AND owner=? AND status IN ('pending','processing','error') AND lease_until<=?",(int(time.time()),pid,u['user_id'],int(time.time()))).rowcount
            if not n:raise HTTPException(409,'El envÃ­o ya comenzÃ³ o no se puede cancelar. Cancelar aquÃ­ no elimina una publicaciÃ³n de Instagram.')
        return {'ok':True}
    @app.get('/api/community/instagram/media/{pid}/{index}/{grant}')
    def media(pid:int,index:int,grant:str):
        if not enabled():raise HTTPException(404)
        with ctx['db']() as c:
            j=c.execute('SELECT * FROM community_instagram_jobs WHERE post_id=?',(pid,)).fetchone()
            if not j or not j['grant_token'] or not hmac.compare_digest(grant,j['grant_token']) or j['expires']<time.time() or j['status'] not in ACTIVE:
                raise HTTPException(404)
            try:
                _,items=service.current(c,j)
                exports=json.loads(j['exports']);e=exports[index] if 0<=index<len(exports) else None
                if not e or e['mid'] not in {m['id'] for m in items}:raise HTTPException(404)
                path=(service.folder if e['mime']=='image/jpeg' else Path(ctx['media_dir']))/e['name']
                if path.name!=e['name'] or not path.is_file():raise HTTPException(404)
            except HTTPException:raise HTTPException(404) from None
        return FileResponse(path,media_type=e['mime'],headers={'Cache-Control':'no-store','X-Robots-Tag':'noindex, nofollow'})
    return service
