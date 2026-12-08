"""Multi-user social sources. OAuth grants, encrypted tokens and native Connect publishing."""
import asyncio,contextlib,hashlib,hmac,json,os,re,secrets,sqlite3,time,sys,logging
from pathlib import Path
from urllib.parse import urlencode,urlsplit
from fastapi import Depends,HTTPException,Request
from fastapi.responses import FileResponse,RedirectResponse
from pydantic import BaseModel,Field,StrictBool
import community_external_links as links
import social_sync_providers as providers

SCHEMA='''
CREATE TABLE IF NOT EXISTS community_social_sources(
 id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, provider TEXT NOT NULL,
 remote_id TEXT NOT NULL, label TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'own',
 credential_ref INTEGER, secret TEXT NOT NULL DEFAULT '', expires INTEGER NOT NULL DEFAULT 0,
 enabled INTEGER NOT NULL DEFAULT 0, mode TEXT NOT NULL DEFAULT 'draft', channel_id INTEGER,
 sport TEXT NOT NULL DEFAULT 'football', created_at INTEGER NOT NULL, watermark INTEGER NOT NULL,
 next_at INTEGER NOT NULL DEFAULT 0, last_at INTEGER, error TEXT NOT NULL DEFAULT '',
 failures INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0,
 disconnected INTEGER NOT NULL DEFAULT 0, UNIQUE(owner,provider,remote_id));
CREATE TABLE IF NOT EXISTS community_social_items(
 id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER NOT NULL, owner TEXT NOT NULL,
 provider TEXT NOT NULL, remote_id TEXT NOT NULL, link TEXT NOT NULL, content TEXT NOT NULL,
 channel_id INTEGER, sport TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'draft', post_id INTEGER,
 created_at INTEGER NOT NULL, UNIQUE(owner,provider,remote_id));
CREATE TABLE IF NOT EXISTS community_social_oauth(
 state_hash TEXT PRIMARY KEY, owner TEXT NOT NULL, provider TEXT NOT NULL,
 cookie_hash TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS community_social_leases(source_id INTEGER PRIMARY KEY,nonce TEXT NOT NULL,expires INTEGER NOT NULL);
'''
PROVIDERS={'instagram','facebook','tiktok'}

class CallbackLogFilter(logging.Filter):
 def filter(self,record):
  if isinstance(record.args,tuple) and len(record.args)>=3 and isinstance(record.args[2],str) and record.args[2].startswith('/api/community/social/callback/'):
   args=list(record.args);args[2]=args[2].split('?',1)[0];record.args=tuple(args)
  return True


def active():return os.getenv('PROHEAT_SOCIAL_SYNC_ENABLED','false').lower()=='true'
def cipher():
 try:
  try:from cryptography.fernet import Fernet
  except ImportError:
   deps=os.getenv('PROHEAT_SOCIAL_DEPS_PATH','')
   if not deps or not Path(deps).is_dir():raise
   sys.path.insert(0,deps)
   from cryptography.fernet import Fernet
  return Fernet(os.environ['PROHEAT_SOCIAL_SYNC_KEY'].encode())
 except (ImportError,KeyError,ValueError):raise HTTPException(503,'Configura el cifrado de conexiones en el servidor.') from None
def encrypt(data):return cipher().encrypt(json.dumps(data).encode()).decode()
def decrypt(data):
 try:return json.loads(cipher().decrypt(data.encode()))
 except HTTPException:raise
 except Exception:raise HTTPException(503,'No se pudo abrir la conexión. Revisa la clave del servidor.') from None
def origin():
 value=os.getenv('PROHEAT_SOCIAL_PUBLIC_ORIGIN','').rstrip('/');u=urlsplit(value)
 if u.scheme!='https' or not u.hostname or u.username or u.password or u.path or u.query or u.fragment:raise HTTPException(503,'Configura un dominio HTTPS público para las autorizaciones.')
 return value

def ready(provider):
 if not active():return False
 try:cipher();origin()
 except HTTPException:return False
 keys=['PROHEAT_TIKTOK_CLIENT_KEY','PROHEAT_TIKTOK_CLIENT_SECRET'] if provider=='tiktok' else ['PROHEAT_META_APP_ID','PROHEAT_META_APP_SECRET']
 return all(os.getenv(k) for k in keys)
def redirect_uri(provider):return origin()+'/api/community/social/callback/'+provider

def authorize_url(provider,state):
 redirect=redirect_uri(provider)
 if provider=='tiktok':return 'https://www.tiktok.com/v2/auth/authorize/?'+urlencode({'client_key':os.environ['PROHEAT_TIKTOK_CLIENT_KEY'],'redirect_uri':redirect,'response_type':'code','scope':'user.info.basic,video.list','state':state})
 scopes=['pages_show_list','pages_read_engagement']
 if provider=='instagram':
  scopes+=['instagram_basic']
  if os.getenv('PROHEAT_SOCIAL_INSTAGRAM_DISCOVERY')=='true':scopes+=['instagram_manage_insights']
 return 'https://www.facebook.com/'+providers.version().strip('/')+'/dialog/oauth?'+urlencode({'client_id':os.environ['PROHEAT_META_APP_ID'],'redirect_uri':redirect,'state':state,'response_type':'code','scope':','.join(scopes)})

def take_state(c,state,cookie,provider,now):
 key=hashlib.sha256(state.encode()).hexdigest();r=c.execute('SELECT * FROM community_social_oauth WHERE state_hash=?',(key,)).fetchone()
 if not r or r['expires']<now or r['provider']!=provider or not hmac.compare_digest(r['cookie_hash'],hashlib.sha256(cookie.encode()).hexdigest()):raise HTTPException(400,'La autorización venció o no corresponde a este navegador. Vuelve a conectar.')
 c.execute('DELETE FROM community_social_oauth WHERE state_hash=?',(key,));return r['owner']

class Settings(BaseModel):
 enabled:StrictBool=False
 mode:str='draft'
 channel_id:int|None=None
 sport:str='football'
class Discovery(BaseModel):
 source_id:int
 username:str=Field(min_length=1,max_length=80)
 provider:str='instagram'

class Service:
 def __init__(self,ctx):self.ctx=ctx;self.db=ctx['db']
 def owned(self,c,sid,owner):
  r=c.execute('SELECT * FROM community_social_sources WHERE id=? AND owner=? AND disconnected=0',(sid,owner)).fetchone()
  if not r:raise HTTPException(404,'Fuente no encontrada.')
  return dict(r)
 def actor(self,c,uid):return dict(self.ctx['user_exists'](c,uid))
 def save_account(self,c,owner,account,now):
  p=account['provider'];rid=str(account['remote_id'])
  if p not in PROVIDERS or not account.get('token') or (p!='tiktok' and not rid.isdigit()):raise providers.ProviderError('La plataforma no devolvió una cuenta válida.')
  secret=encrypt({'token':account['token'],'refresh':account.get('refresh',''),'refresh_expires':account.get('refresh_expires',0)})
  old=c.execute('SELECT id FROM community_social_sources WHERE owner=? AND provider=? AND remote_id=?',(owner,p,rid)).fetchone()
  if old:
   c.execute("UPDATE community_social_sources SET label=?,secret=?,expires=?,created_at=CASE WHEN disconnected=1 THEN ? ELSE created_at END,watermark=CASE WHEN disconnected=1 THEN ? ELSE watermark END,kind='own',credential_ref=NULL,disconnected=0,enabled=0,error='',failures=0,revision=revision+1 WHERE id=?",(account['label'][:120],secret,account['expires'],now,now,old['id']));return old['id']
  return c.execute('INSERT INTO community_social_sources(owner,provider,remote_id,label,secret,expires,created_at,watermark) VALUES(?,?,?,?,?,?,?,?)',(owner,p,rid,account['label'][:120],secret,account['expires'],now,now)).lastrowid
 def publish(self,c,item,u):
  payload=self.ctx['PostIn'](content=item['content'],link=item['link'],sport=item['sport'],channel_id=item['channel_id'],allow_download=False,allow_share=False)
  now=int(time.time());self.ctx['validate_post'](c,payload,u,now)
  pid=self.ctx['persist_post'](c,payload,u,now)
  c.execute("UPDATE community_social_items SET state='published',post_id=? WHERE id=?",(pid,item['id']))
  return pid
 def configure(self,c,sid,owner,payload):
  s=self.owned(c,sid,owner);u=self.actor(c,owner)
  if payload.mode not in {'draft','auto'}:raise HTTPException(422,'Elige borrador o automática.')
  if payload.enabled and not ready(s['provider']):raise HTTPException(503,'La conexión real aún no está configurada en el servidor.')
  self.ctx['validate_post'](c,self.ctx['PostIn'](content='Validación de destino',sport=payload.sport,channel_id=payload.channel_id),u,int(time.time()))
  # A pending item retains its captured destination; changing settings cannot silently make it public.
  c.execute('UPDATE community_social_sources SET enabled=?,mode=?,channel_id=?,sport=?,error=\'\',next_at=0,failures=0,revision=revision+1 WHERE id=?',(int(payload.enabled),payload.mode,payload.channel_id,payload.sport,sid))
 def credential(self,c,s):
  actual=s
  if s['credential_ref']:
   actual=self.owned(c,s['credential_ref'],s['owner'])
  if not actual['secret']:raise providers.ProviderError('Conexión eliminada. Vuelve a conectar.',True)
  data=decrypt(actual['secret']);data['remote_id']=actual['remote_id'];data['id']=actual['id'];data['expires']=actual['expires'];data['revision']=actual['revision'];data['stored_secret']=actual['secret'];return data
 def poll(self,sid,manual=False):
  if not active():raise HTTPException(503,'Sincronización desactivada.')
  now=int(time.time());nonce=secrets.token_hex(24)
  with self.db(True) as c:
   s=c.execute('SELECT * FROM community_social_sources WHERE id=? AND enabled=1 AND disconnected=0',(sid,)).fetchone()
   if not s:return {'status':'paused'}
   s=dict(s)
   if not ready(s['provider']):
    c.execute('UPDATE community_social_sources SET error=?,next_at=? WHERE id=?',('Falta configurar la plataforma o el cifrado del servidor.',now+900,sid))
    return {'status':'unconfigured'}
   if s['next_at']>now:return {'status':'wait','next_at':s['next_at']}
   c.execute('DELETE FROM community_social_leases WHERE source_id=? AND expires<?',(sid,now))
   try:c.execute('INSERT INTO community_social_leases VALUES(?,?,?)',(sid,nonce,now+600))
   except sqlite3.IntegrityError:return {'status':'busy'}
  try:
   with self.db() as c:
    cred=self.credential(c,s);u=self.actor(c,s['owner']);self.ctx['validate_post'](c,self.ctx['PostIn'](content='Sincronización',channel_id=s['channel_id'],sport=s['sport']),u,now)
   if cred['expires']<=now+300:
    if s['provider']!='tiktok' or not cred.get('refresh'):raise providers.ProviderError('La conexión venció. Vuelve a conectar la cuenta.',True)
    if cred.get('refresh_expires') and cred['refresh_expires']<=now:raise providers.ProviderError('La autorización TikTok venció. Vuelve a conectar.',True)
    t=providers.refresh_tiktok(cred['refresh']);secret=encrypt({'token':t['access_token'],'refresh':t['refresh_token'],'refresh_expires':now+int(t.get('refresh_expires_in',0))})
    with self.db(True) as c:
     current=self.owned(c,cred['id'],s['owner'])
     if current['secret']!=cred['stored_secret']:return {'status':'changed'}
     c.execute('UPDATE community_social_sources SET secret=?,expires=? WHERE id=?',(secret,now+int(t['expires_in']),cred['id']))
    cred['token']=t['access_token']
   rows=providers.feed(s,cred);made=0;skipped=0
   with self.db(True) as c:
    current=self.owned(c,sid,s['owner']);lease=c.execute('SELECT nonce FROM community_social_leases WHERE source_id=?',(sid,)).fetchone()
    if current['revision']!=s['revision'] or not current['enabled'] or not lease or lease['nonce']!=nonce:return {'status':'changed'}
    u=self.actor(c,s['owner']);self.ctx['validate_post'](c,self.ctx['PostIn'](content='Sincronización',channel_id=current['channel_id'],sport=current['sport']),u,now)
    watermark=current['watermark']
    for row in sorted(rows,key=lambda x:(x['created_at'],x['remote_id'])):
     if row['created_at']<=s['created_at']:continue
     if row['created_at']>now+300:skipped+=1;continue
     watermark=max(watermark,row['created_at'])
     try:url=links.normalize(row['link'])
     except HTTPException:skipped+=1;continue
     # Only official provider links, never a quiniela/another provider returned by an API.
     host=urlsplit(url).hostname
     if host!={'instagram':'www.instagram.com','facebook':'www.facebook.com','tiktok':'www.tiktok.com'}[s['provider']]:skipped+=1;continue
     content='Compartido de '+s['label']+' en '+s['provider'].capitalize()+'.'
     cursor=c.execute('INSERT OR IGNORE INTO community_social_items(source_id,owner,provider,remote_id,link,content,channel_id,sport,created_at) VALUES(?,?,?,?,?,?,?,?,?)',(sid,s['owner'],s['provider'],row['remote_id'],url,content,current['channel_id'],current['sport'],row['created_at']))
     if cursor.rowcount!=1:continue
     item=dict(c.execute('SELECT * FROM community_social_items WHERE id=?',(cursor.lastrowid,)).fetchone())
     existing=c.execute('SELECT id FROM community_posts WHERE user_id=? AND link=? ORDER BY id LIMIT 1',(s['owner'],url)).fetchone()
     if existing:c.execute("UPDATE community_social_items SET state='published',post_id=? WHERE id=?",(existing['id'],item['id']))
     elif current['mode']=='auto':self.publish(c,item,u)
     made+=1
    warning=(str(skipped)+' publicaciones sin enlace insertable; no se importaron.') if skipped else ''
    c.execute('UPDATE community_social_sources SET watermark=?,last_at=?,next_at=?,error=?,failures=0 WHERE id=?',(watermark,now,now+900,warning,sid))
   return {'status':'ok','new':made,'skipped':skipped}
  except Exception as error:
   message=str(error) if isinstance(error,(providers.ProviderError,HTTPException)) else 'No se completó la consulta. Reintenta más tarde.'
   if isinstance(error,HTTPException):message=str(error.detail)
   reauth=isinstance(error,providers.ProviderError) and error.reauth
   with self.db(True) as c:
    c.execute('UPDATE community_social_sources SET error=?,failures=failures+1,next_at=?,enabled=CASE WHEN ? THEN 0 ELSE enabled END WHERE id=? AND revision=?',(message[:240],now+min(21600,60*2**min(s['failures'],8)),int(reauth),sid,s['revision']))
   return {'status':'error','detail':message[:240]}
  finally:
   with self.db(True) as c:c.execute('DELETE FROM community_social_leases WHERE source_id=? AND nonce=?',(sid,nonce))

def install(app,native,ctx):
 service=Service(ctx);db=ctx['db'];actor=ctx['actor'];prefix='/api/community/social'
 logger=logging.getLogger('uvicorn.access')
 if not any(isinstance(f,CallbackLogFilter) for f in logger.filters):logger.addFilter(CallbackLogFilter())
 def require_ready(provider):
  if provider not in PROVIDERS:raise HTTPException(404)
  if not ready(provider):raise HTTPException(503,'Faltan las credenciales, el dominio HTTPS o el cifrado del servidor. No se ha conectado ninguna cuenta.')
 @app.get('/comunidad/fuentes/',include_in_schema=False)
 def page():
  if not ctx['enabled']():raise HTTPException(404)
  return FileResponse(native['STATIC_DIR']/'comunidad/social-sources.html',headers={'Cache-Control':'no-store','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; object-src 'none'"})
 @app.get(prefix+'/sources')
 def list_sources(u=Depends(actor)):
  with db() as c:
   rows=[dict(r) for r in c.execute('SELECT id,provider,label,kind,enabled,mode,channel_id,sport,created_at,last_at,next_at,error,expires FROM community_social_sources WHERE owner=? AND disconnected=0 ORDER BY id DESC',(u['user_id'],))]
   channels=[dict(r) for r in c.execute('SELECT id,name FROM community_channels WHERE owner_id=? AND enabled=1',(u['user_id'],))] if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='community_channels'").fetchone() else []
  return {'sources':rows,'channels':channels,'ready':{p:ready(p) for p in sorted(PROVIDERS)},'discovery':os.getenv('PROHEAT_SOCIAL_INSTAGRAM_DISCOVERY')=='true','facebook_public':os.getenv('PROHEAT_SOCIAL_FACEBOOK_PPCA')=='true','sports':ctx['SPORTS'] if 'SPORTS' in ctx else {'football':'Fútbol'},'interval_minutes':15}
 @app.post(prefix+'/connect/{provider}')
 def connect(provider:str,request:Request,u=Depends(actor)):
  require_ready(provider)
  if request.headers.get('origin',str(request.base_url).rstrip('/'))!=origin():raise HTTPException(409,'Abre Connect desde el dominio HTTPS configurado antes de conectar cuentas.')
  state=secrets.token_urlsafe(36);cookie=secrets.token_urlsafe(36);now=int(time.time())
  with db(True) as c:
   ctx['throttle'](c,u,'social_connect',4);c.execute('DELETE FROM community_social_oauth WHERE expires<?',(now,));c.execute('INSERT INTO community_social_oauth VALUES(?,?,?,?,?)',(hashlib.sha256(state.encode()).hexdigest(),u['user_id'],provider,hashlib.sha256(cookie.encode()).hexdigest(),now+600))
  from fastapi.responses import JSONResponse
  r=JSONResponse({'url':authorize_url(provider,state)});r.set_cookie('ph_social_'+state[:12],cookie,max_age=600,httponly=True,secure=True,samesite='lax',path=prefix+'/callback/');return r
 @app.get(prefix+'/callback/{provider}',include_in_schema=False)
 def callback(provider:str,request:Request,state:str='',code:str='',error:str=''):
  require_ready(provider)
  if not state or len(state)>160 or len(code)>4096:raise HTTPException(400,'Respuesta de autorización no válida.')
  cookie_name='ph_social_'+state[:12];cookie=request.cookies.get(cookie_name,'')
  with db(True) as c:owner=take_state(c,state,cookie,provider,int(time.time()))
  result='cancelada'
  if code and not error:
   try:
    assets=providers.exchange(provider,code,redirect_uri(provider))
    with db(True) as c:
     u=service.actor(c,owner);ctx['validate_post'](c,ctx['PostIn'](content='Conexión social'),u,int(time.time()))
     for account in assets:service.save_account(c,owner,account,int(time.time()))
    result='conectada' if assets else 'sin_cuentas_compatibles'
   except (providers.ProviderError,HTTPException,KeyError):result='permisos_o_conexion_incompletos'
  r=RedirectResponse('/comunidad/fuentes/?conexion='+result,status_code=303,headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'});r.delete_cookie(cookie_name,path=prefix+'/callback/');return r
 @app.put(prefix+'/sources/{sid}')
 def settings(sid:int,payload:Settings,u=Depends(actor)):
  with db(True) as c:service.configure(c,sid,u['user_id'],payload)
  return {'ok':True}
 @app.post(prefix+'/sources/{sid}/sync')
 def sync(sid:int,u=Depends(actor)):
  with db(True) as c:service.owned(c,sid,u['user_id']);ctx['throttle'](c,u,'social_sync',4)
  return service.poll(sid,True)
 @app.delete(prefix+'/sources/{sid}')
 def disconnect(sid:int,u=Depends(actor)):
  with db(True) as c:
   s=service.owned(c,sid,u['user_id']);secret=s['secret'];c.execute('UPDATE community_social_sources SET secret=\'\',enabled=0,disconnected=1,revision=revision+1 WHERE id=? OR credential_ref=?',(sid,sid));c.execute('DELETE FROM community_social_oauth WHERE owner=?',(u['user_id'],))
  # Revocation is best effort; local disconnection is immediate even if the provider is unavailable.
  if s['provider']=='tiktok' and secret:
   try:providers.revoke_tiktok(decrypt(secret)['token'])
   except Exception:pass
  return {'ok':True}
 @app.get(prefix+'/drafts')
 def drafts(u=Depends(actor)):
  with db() as c:return {'items':[dict(r) for r in c.execute("SELECT id,source_id,provider,link,content,channel_id,sport,created_at FROM community_social_items WHERE owner=? AND state='draft' ORDER BY id DESC LIMIT 100",(u['user_id'],))]}
 @app.post(prefix+'/drafts/{iid}/publish')
 def publish_draft(iid:int,u=Depends(actor)):
  with db(True) as c:
   item=c.execute("SELECT * FROM community_social_items WHERE id=? AND owner=? AND state='draft'",(iid,u['user_id'])).fetchone()
   if not item:raise HTTPException(404)
   service.owned(c,item['source_id'],u['user_id']);ctx['throttle'](c,u,'post',4);pid=service.publish(c,dict(item),u)
  return {'post_id':pid}
 @app.delete(prefix+'/drafts/{iid}')
 def discard(iid:int,u=Depends(actor)):
  with db(True) as c:
   cursor=c.execute("UPDATE community_social_items SET state='discarded' WHERE id=? AND owner=? AND state='draft'",(iid,u['user_id']))
   if cursor.rowcount!=1:raise HTTPException(404)
  return {'ok':True}
 @app.post(prefix+'/discovery')
 def discovery(payload:Discovery,u=Depends(actor)):
  if payload.provider not in {'instagram','facebook'}:raise HTTPException(422,'Solo Instagram profesional o páginas públicas de Facebook con permisos aprobados.')
  flag='PROHEAT_SOCIAL_INSTAGRAM_DISCOVERY' if payload.provider=='instagram' else 'PROHEAT_SOCIAL_FACEBOOK_PPCA'
  if os.getenv(flag)!='true':raise HTTPException(503,'Este acceso de Meta aún no está habilitado y aprobado para la aplicación.')
  require_ready(payload.provider);name=payload.username.lstrip('@').strip()
  if payload.provider=='instagram' and not re.fullmatch(r'[A-Za-z0-9_.]{1,30}',name):raise HTTPException(422,'Usuario de Instagram no válido.')
  if payload.provider=='facebook' and not name.isdigit():raise HTTPException(422,'Usa el ID numérico de la página.')
  with db(True) as c:
   ctx['throttle'](c,u,'social_connect',4);s=service.owned(c,payload.source_id,u['user_id'])
   if s['provider']!=payload.provider or s['kind']!='own':raise HTTPException(422,'Selecciona una cuenta conectada de la misma red.')
   cred=service.credential(c,s)
  try:
   if payload.provider=='instagram':
    data=providers.http('GET','graph.facebook.com',providers.version()+'/'+s['remote_id'],params={'fields':'business_discovery.username('+name+'){username}'},token=cred['token']).get('business_discovery',{})
    if not data.get('username'):raise providers.ProviderError('La cuenta no está disponible.')
    name=data['username']
    if not re.fullmatch(r'[A-Za-z0-9_.]{1,30}',name):raise providers.ProviderError('Usuario no válido.')
    label='@'+name
   else:
    data=providers.http('GET','graph.facebook.com',providers.version()+'/'+name,params={'fields':'id,name'},token=cred['token']);label=data['name']
  except (providers.ProviderError,KeyError):raise HTTPException(422,'No se pudo consultar esa cuenta con los permisos actuales.') from None
  now=int(time.time())
  with db(True) as c:
   service.owned(c,s['id'],u['user_id'])
   try:c.execute("INSERT INTO community_social_sources(owner,provider,remote_id,label,kind,credential_ref,created_at,watermark) VALUES(?,?,?,?,?,?,?,?)",(u['user_id'],payload.provider,name,label[:120],'discovery' if payload.provider=='instagram' else 'page_public',s['id'],now,now))
   except sqlite3.IntegrityError:raise HTTPException(409,'Esa fuente ya está agregada.') from None
  return {'ok':True}
 stop=None;task=None
 async def worker():
  while not stop.is_set():
   if active() and ctx['enabled']():
    with db() as c:ids=[r[0] for r in c.execute('SELECT id FROM community_social_sources WHERE enabled=1 AND disconnected=0 AND next_at<=? ORDER BY next_at LIMIT 20',(int(time.time()),))]
    for sid in ids:
     if stop.is_set():break
     try:await asyncio.to_thread(service.poll,sid)
     except Exception:pass # A failed source cannot kill the worker; poll persists safe per-source errors.
   try:await asyncio.wait_for(stop.wait(),timeout=30)
   except asyncio.TimeoutError:pass
 async def startup():
  nonlocal stop,task
  stop=asyncio.Event();task=None
  if ctx['enabled']():
   with db() as c:c.executescript(SCHEMA)
   if active():task=asyncio.create_task(worker())
 async def shutdown():
  if stop:stop.set()
  if task:await task
 app.router.add_event_handler('startup',startup);app.router.add_event_handler('shutdown',shutdown)
 return service
