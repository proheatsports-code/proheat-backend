"""Official read-only APIs. Never downloads media or follows provider-supplied URLs."""
import json,os,re,time
from datetime import datetime,timezone
from urllib.parse import urlencode,urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError,URLError

class ProviderError(Exception):
 def __init__(self,message='La plataforma no respondió. Reintenta más tarde.',reauth=False):super().__init__(message);self.reauth=reauth
class NoRedirect(HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs):return None

def http(method,host,path,*,params=None,form=None,body=None,token=None):
 if host not in {'graph.facebook.com','open.tiktokapis.com'} or not path.startswith('/') or '?' in path:raise ProviderError('Ruta de proveedor no permitida.')
 url='https://'+host+path+('?' +urlencode(params) if params else '')
 headers={'Accept':'application/json','User-Agent':'ProHeat-Connect-Sync/1.0'};data=None
 if token:headers['Authorization']='Bearer '+token
 if form is not None:data=urlencode(form).encode();headers['Content-Type']='application/x-www-form-urlencoded'
 if body is not None:data=json.dumps(body).encode();headers['Content-Type']='application/json'
 try:
  with build_opener(NoRedirect()).open(Request(url,data=data,headers=headers,method=method),timeout=15) as r:
   raw=r.read(2_000_001)
   if len(raw)>2_000_000:raise ProviderError('Respuesta demasiado grande.')
   result=json.loads(raw)
 except HTTPError as e:
  code=None
  try:error=json.loads(e.read(32768)).get('error',{});code=error.get('code') if isinstance(error,dict) else error
  except Exception:pass
  if e.code in {401,403} or code in {190,102,200,10,'invalid_grant','invalid_token','access_token_invalid','scope_not_authorized'}:raise ProviderError('Permiso denegado o conexión vencida. Vuelve a conectar la cuenta.',True) from None
  raise ProviderError('La plataforma limitó o rechazó la consulta. Reintenta más tarde.') from None
 except (URLError,TimeoutError,ValueError,OSError):raise ProviderError() from None
 err=result.get('error')
 code=err.get('code') if isinstance(err,dict) else err
 if code not in (None,'ok',0,''):
  raise ProviderError('La plataforma rechazó la consulta. Revisa permisos o vuelve a conectar.',str(code) in {'190','access_token_invalid','scope_not_authorized','invalid_grant','invalid_token'})
 return result

def version():
 v=os.getenv('PROHEAT_META_GRAPH_VERSION','v27.0')
 if not re.fullmatch(r'v\d+\.\d+',v):raise ProviderError('Versión de API Meta no válida.')
 return '/'+v

def stamp(v):
 if isinstance(v,(int,float)):return int(v)
 try:return int(datetime.fromisoformat(str(v).replace('Z','+00:00')).timestamp())
 except (ValueError,TypeError):return 0

def exchange(provider,code,redirect):
 if provider=='tiktok':
  t=http('POST','open.tiktokapis.com','/v2/oauth/token/',form={'client_key':os.environ['PROHEAT_TIKTOK_CLIENT_KEY'],'client_secret':os.environ['PROHEAT_TIKTOK_CLIENT_SECRET'],'code':code,'grant_type':'authorization_code','redirect_uri':redirect})
  if not {'user.info.basic','video.list'}.issubset(set(t.get('scope','').split(','))):raise ProviderError('TikTok requiere user.info.basic y video.list.',True)
  u=http('GET','open.tiktokapis.com','/v2/user/info/',params={'fields':'open_id,display_name'},token=t['access_token'])['data']['user']
  return [{'provider':'tiktok','remote_id':u['open_id'],'label':u.get('display_name','TikTok'),'token':t['access_token'],'refresh':t.get('refresh_token',''),'expires':int(time.time())+int(t['expires_in']),'refresh_expires':int(time.time())+int(t.get('refresh_expires_in',0))}]
 secret=os.environ['PROHEAT_META_APP_SECRET'];app_id=os.environ['PROHEAT_META_APP_ID']
 short=http('POST','graph.facebook.com',version()+'/oauth/access_token',form={'client_id':app_id,'client_secret':secret,'redirect_uri':redirect,'code':code})
 t=http('POST','graph.facebook.com',version()+'/oauth/access_token',form={'grant_type':'fb_exchange_token','client_id':app_id,'client_secret':secret,'fb_exchange_token':short['access_token']})
 token=t['access_token'];expires=int(time.time())+int(t.get('expires_in',3600));assets=[];after=None
 for _ in range(5):
  params={'fields':'id,name,access_token'+(',instagram_business_account{id,username}' if provider=='instagram' else ''),'limit':100}
  if after:params['after']=after
  pages=http('GET','graph.facebook.com',version()+'/me/accounts',params=params,token=token)
  for p in pages.get('data',[]):
   if provider=='facebook':assets.append({'provider':provider,'remote_id':p['id'],'label':p.get('name','Página Facebook'),'token':p.get('access_token',token),'refresh':'','expires':expires})
   elif p.get('instagram_business_account'):
    ig=p['instagram_business_account'];assets.append({'provider':'instagram','remote_id':ig['id'],'label':'@'+ig.get('username',ig['id']),'token':token,'refresh':'','expires':expires})
  after=pages.get('paging',{}).get('cursors',{}).get('after') if pages.get('paging',{}).get('next') else None
  if not after:return assets
 raise ProviderError('Demasiadas páginas conectadas. Selecciona una cuenta con menos activos.')

def refresh_tiktok(refresh):
 t=http('POST','open.tiktokapis.com','/v2/oauth/token/',form={'client_key':os.environ['PROHEAT_TIKTOK_CLIENT_KEY'],'client_secret':os.environ['PROHEAT_TIKTOK_CLIENT_SECRET'],'grant_type':'refresh_token','refresh_token':refresh})
 if not t.get('access_token') or not t.get('refresh_token'):raise ProviderError('No se pudo renovar TikTok. Vuelve a conectar.',True)
 return t

def revoke_tiktok(token):
 return http('POST','open.tiktokapis.com','/v2/oauth/revoke/',form={'client_key':os.environ['PROHEAT_TIKTOK_CLIENT_KEY'],'client_secret':os.environ['PROHEAT_TIKTOK_CLIENT_SECRET'],'token':token})

def feed(source,credential):
 """At most 500 posts, newest first. Watermark overlaps to tolerate ties/delays."""
 p=source['provider'];token=credential['token'];cursor=None;result=[];floor=max(source['created_at'],source['watermark']-120)
 for _ in range(10):
  if p=='tiktok':
   body={'max_count':20}
   if cursor:body['cursor']=cursor
   response=http('POST','open.tiktokapis.com','/v2/video/list/',params={'fields':'id,create_time,share_url,title,video_description'},body=body,token=token)['data'];rows=response.get('videos',[]);more=response.get('has_more');cursor=response.get('cursor')
   normalized=[{'remote_id':str(x['id']),'link':x.get('share_url',''),'created_at':stamp(x.get('create_time'))} for x in rows]
  else:
   fields='id,permalink,timestamp'
   if source['kind']=='discovery':
    suffix='.after('+str(cursor)+')' if cursor else ''
    expansion='business_discovery.username('+source['remote_id']+'){username,media.limit(50)'+suffix+'{'+fields+'}}'
    response=http('GET','graph.facebook.com',version()+'/'+credential['remote_id'],params={'fields':expansion},token=token).get('business_discovery',{}).get('media',{});rows=response.get('data',[]);cursor=response.get('paging',{}).get('cursors',{}).get('after');more=bool(cursor)
   else:
    edge='published_posts' if p=='facebook' else 'media';fields='id,permalink_url,created_time' if p=='facebook' else fields
    params={'fields':fields,'limit':50}
    if cursor:params['after']=cursor
    response=http('GET','graph.facebook.com',version()+'/'+source['remote_id']+'/'+edge,params=params,token=token);rows=response.get('data',[]);more=bool(response.get('paging',{}).get('next'));cursor=response.get('paging',{}).get('cursors',{}).get('after')
   normalized=[{'remote_id':str(x['id']),'link':x.get('permalink_url',x.get('permalink','')),'created_at':stamp(x.get('created_time',x.get('timestamp')))} for x in rows]
  result.extend(x for x in normalized if x['created_at']>=floor)
  if not more or not rows or (normalized and all(x['created_at']<floor for x in normalized)):return result
  if not cursor:raise ProviderError('No se recibió un cursor válido. No se avanzó la sincronización.')
 raise ProviderError('Hay demasiadas novedades para una consulta. No se avanzó la sincronización.')
