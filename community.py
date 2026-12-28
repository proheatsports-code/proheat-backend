"""Comunidad ProHeat: native account sessions, private media, and additive tables."""
import contextlib
import community_storage_cleanup as storage_cleanup
import asyncio
import community_video_limits
import community_external_links as external_links
import community_image_memory as image_memory
import community_carousels as carousel
import community_auto_moderation as auto_moderation
import community_content_permissions as content_permissions
import community_user_moderation as access_control
import json
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, StrictBool
import community_business as business
import community_instagram_publish  # PH_INSTAGRAM_PUBLISH_V1

SPORTS = {'football':'Fútbol','american_football':'Fútbol americano','basketball':'Básquetbol',
          'baseball':'Béisbol','hockey':'Hockey','boxing':'Boxeo','other':'Otros deportes'}
SCHEMA = carousel.SCHEMA + '''
CREATE TABLE IF NOT EXISTS community_profiles (
 user_id TEXT PRIMARY KEY, display_name TEXT NOT NULL, bio TEXT NOT NULL DEFAULT '',
 sports TEXT NOT NULL DEFAULT '[]', account_type TEXT NOT NULL DEFAULT 'member', avatar_id TEXT);
CREATE TABLE IF NOT EXISTS community_posts (
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, content TEXT NOT NULL,
 sport TEXT NOT NULL, media_id TEXT UNIQUE, link TEXT NOT NULL DEFAULT '',
 created_at INTEGER NOT NULL, hidden INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS community_comments (
 id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER NOT NULL, user_id TEXT NOT NULL,
 content TEXT NOT NULL, parent_id INTEGER, created_at INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS community_reactions (user_id TEXT, post_id INTEGER, PRIMARY KEY(user_id,post_id));
CREATE TABLE IF NOT EXISTS community_saves (user_id TEXT, post_id INTEGER, PRIMARY KEY(user_id,post_id));
CREATE TABLE IF NOT EXISTS community_follows (user_id TEXT, target_id TEXT, PRIMARY KEY(user_id,target_id));
CREATE TABLE IF NOT EXISTS community_blocks (user_id TEXT, target_id TEXT, PRIMARY KEY(user_id,target_id));
CREATE TABLE IF NOT EXISTS community_media (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL, purpose TEXT NOT NULL, mime TEXT NOT NULL,
 size INTEGER NOT NULL, filename TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS community_reports (
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, kind TEXT NOT NULL, target_id TEXT NOT NULL,
 reason TEXT NOT NULL, created_at INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'open');
CREATE UNIQUE INDEX IF NOT EXISTS community_report_open ON community_reports(user_id,kind,target_id) WHERE state='open';
CREATE TABLE IF NOT EXISTS community_user_state (user_id TEXT PRIMARY KEY, suspended INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS community_audit (id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT, action TEXT, target TEXT, reason TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS community_throttle (user_id TEXT, action TEXT, bucket INTEGER, count INTEGER, PRIMARY KEY(user_id,action,bucket));
CREATE INDEX IF NOT EXISTS community_posts_author ON community_posts(user_id,id);
CREATE INDEX IF NOT EXISTS community_comments_post ON community_comments(post_id,id);
'''

class ProfileIn(BaseModel):
    display_name: str = Field(min_length=1,max_length=60)
    bio: str = Field(default='',max_length=500)
    sports: list[str] = Field(default_factory=list,max_length=7)
    account_type: str = 'member'
    avatar_id: str | None = None

class PickIn(BaseModel):
    event: str = Field(min_length=3,max_length=160)
    market: str = Field(min_length=2,max_length=100)
    selection: str = Field(min_length=1,max_length=160)
    odds: float = Field(gt=1,le=1000,allow_inf_nan=False)
    units: float = Field(gt=0,le=1000,allow_inf_nan=False)
    event_at: int = Field(ge=1)

class PostIn(BaseModel):
    publish_instagram: StrictBool = False
    media_ids:list[str]=Field(default_factory=list,max_length=10)
    allow_download:StrictBool=False
    allow_share:StrictBool=False
    channel_id: int | None = None
    pick: PickIn | None = None
    content: str = Field(default='',max_length=3000)
    sport: str = 'football'
    media_id: str | None = None
    link: str = Field(default='',max_length=500)

class CommentIn(BaseModel):
    content: str = Field(min_length=1,max_length=1000)
    parent_id: int | None = None

class ActiveIn(BaseModel):
    active: bool

class ReportIn(BaseModel):
    kind: str
    target_id: str = Field(min_length=1,max_length=100)
    reason: str = Field(min_length=3,max_length=1000)

class ModerateIn(BaseModel):
    active: bool
    reason: str = Field(min_length=3,max_length=500)

class ResolveIn(BaseModel):
    state: str


def install_community(app, native):
    db_connect = native['db_connect']
    media_dir = Path(os.getenv('PROHEAT_COMMUNITY_MEDIA_DIR', native['DATA_DIR'] / 'community_media'))
    static = native['STATIC_DIR'] / 'comunidad'

    def enabled():
        return os.getenv('PROHEAT_COMMUNITY_ENABLED','false').lower() == 'true'

    @contextlib.contextmanager
    def db(write=False):
        c = db_connect()
        c.execute('PRAGMA busy_timeout=10000')
        try:
            if write:c.execute('BEGIN IMMEDIATE')
            yield c
            if write:c.commit()
        finally:c.close()

    def init():
        if enabled():
            public_dirs=[native.get(key) for key in ('STATIC_DIR','UPLOADS_DIR','VIDEO_UPLOADS_DIR')]
            if any(media_dir.resolve().is_relative_to(Path(folder).resolve()) for folder in public_dirs if folder):
                raise RuntimeError('La carpeta de Comunidad debe estar fuera de los directorios publicos.')
            with db() as c:c.executescript(SCHEMA + business.SCHEMA)
            media_dir.mkdir(parents=True,exist_ok=True)
    app.router.add_event_handler('startup',init)

    class BodyLimit:
        def __init__(self, app):self.app=app
        async def __call__(self,scope,receive,send):
            if scope['type']!='http' or not scope['path'].startswith('/api/community'):
                return await self.app(scope,receive,send)
            if not enabled():
                return await JSONResponse({'detail':'Comunidad todavía no está habilitada.'},status_code=404)(scope,receive,send)
            is_media=scope['path']=='/api/community/media' and scope.get('method')=='POST'
            is_proof=bool(re.fullmatch(r'/api/community/payments/orders/phch_[a-f0-9]{32}/proof',scope['path'])) and scope.get('method')=='POST'
            is_subscriber_proof=bool(re.fullmatch(r'/api/community/creator-payments/requests/sub_[a-f0-9]{32}/proof',scope['path'])) and scope.get('method')=='PUT'
            is_proof=is_proof or is_subscriber_proof
            maximum=102*1024*1024 if is_media else (6*1024*1024 if is_proof else 65536)
            headers=dict(scope.get('headers',[]))
            try:declared=int(headers.get(b'content-length',b'0'))
            except ValueError:declared=maximum+1
            if declared>maximum:
                return await JSONResponse({'detail':'Archivo demasiado grande.'},status_code=413)(scope,receive,send)
            if is_media or is_proof:
                try:
                    upload_user=native['get_session_user_by_token'](native['get_token_from_header'](headers.get(b'authorization',b'').decode('latin1')))
                    with db() as c:
                        suspended=c.execute('SELECT suspended FROM community_user_state WHERE user_id=?',(upload_user['user_id'],)).fetchone()
                    if suspended and suspended[0] and not admin(upload_user):raise HTTPException(403,'Tu acceso a Comunidad está suspendido.')
                    with db() as c:access_control.check_request(c,upload_user,scope['path'],scope['method'])
                except HTTPException as error:
                    return await JSONResponse({'detail':error.detail},status_code=error.status_code)(scope,receive,send)
            size=0
            async def bounded():
                nonlocal size
                message=await receive();size+=len(message.get('body',b''))
                if size>maximum:raise HTTPException(413,'Archivo demasiado grande.')
                return message
            async def no_cache(message):
                if message['type']=='http.response.start':
                    message['headers']=[(k,v) for k,v in message.get('headers',[]) if k.lower() not in {b'cache-control',b'x-content-type-options'}]+[(b'cache-control',b'no-store'),(b'x-content-type-options',b'nosniff')]
                await send(message)
            await self.app(scope,bounded,no_cache)
    app.add_middleware(BodyLimit)

    def admin(u):return u.get('role') in {'superadmin','subadmin'}

    def actor(request:Request,u=Depends(native['require_logged_user'])):
        if not enabled():raise HTTPException(404,'Comunidad no habilitada.')
        with db() as c:
            access_control.check_access(c,u)
        # Only community use counts; administration does not simulate user activity.
        if '/admin/' not in request.url.path:
            now=int(time.time())
            with db(True) as c:
                c.execute('UPDATE community_activity SET last_seen=? WHERE user_id=? AND last_seen<=?',(now,u['user_id'],now-60))
        with db() as c:access_control.check_request(c,u,request.url.path,request.method)
        return u

    def moderator(u=Depends(actor)):
        if not admin(u):raise HTTPException(403,'Solo moderadores.')
        return u

    def blocked(c,a,b):
        return bool(c.execute('SELECT 1 FROM community_blocks WHERE (user_id=? AND target_id=?) OR (user_id=? AND target_id=?)',(a,b,b,a)).fetchone())

    def user_exists(c,uid):
        row=c.execute('SELECT user_id,name,role FROM users WHERE user_id=?',(uid,)).fetchone()
        if not row:raise HTTPException(404,'Perfil no encontrado.')
        return row

    def require_pair(c,u,target):
        user_exists(c,target)
        if target==u['user_id']:raise HTTPException(400,'Selecciona otra persona.')
        if blocked(c,u['user_id'],target):raise HTTPException(404,'Perfil no disponible.')

    def throttle(c,u,action,limit=30,seconds=60):
        bucket=int(time.time())//seconds
        c.execute('DELETE FROM community_throttle WHERE bucket < ? AND action=?',(bucket-2,action))
        c.execute('INSERT INTO community_throttle VALUES (?,?,?,1) ON CONFLICT(user_id,action,bucket) DO UPDATE SET count=count+1',(u['user_id'],action,bucket))
        n=c.execute('SELECT count FROM community_throttle WHERE user_id=? AND action=? AND bucket=?',(u['user_id'],action,bucket)).fetchone()[0]
        if n>limit:raise HTTPException(429,'Espera un momento antes de repetir esta acción.')

    def ensure_profile(c,u):
        c.execute('INSERT OR IGNORE INTO community_profiles(user_id,display_name) VALUES (?,?)',(u['user_id'],u['name'][:60]))

    def profile(c,uid,viewer):
        native_user=user_exists(c,uid)
        if access_control.state(c,uid)=='removed' and not admin(viewer):raise HTTPException(404,'Perfil no disponible.')
        if blocked(c,viewer['user_id'],uid):raise HTTPException(404,'Perfil no disponible.')
        r=c.execute('SELECT * FROM community_profiles WHERE user_id=?',(uid,)).fetchone()
        if not r:raise HTTPException(404,'Esta persona todavía no participa en Comunidad.')
        result=dict(r);result['sports']=json.loads(result['sports'])
        if not auto_moderation.available(c,result['avatar_id']):result['avatar_id']=None
        result['is_moderator']=native_user['role'] in {'superadmin','subadmin'}
        for name,sql in [('followers','SELECT count(*) FROM community_follows WHERE target_id=?'),('following','SELECT count(*) FROM community_follows WHERE user_id=?')]:
            result[name]=c.execute(sql,(uid,)).fetchone()[0]
        result['followed']=bool(c.execute('SELECT 1 FROM community_follows WHERE user_id=? AND target_id=?',(viewer['user_id'],uid)).fetchone())
        return result

    def get_post(c,pid,u,review=False,withdraw=False):
        r=c.execute('SELECT p.* FROM community_posts p JOIN users u ON u.user_id=p.user_id WHERE p.id=? AND p.deleted=0',(pid,)).fetchone()
        if not r or (r['hidden'] and not(review and admin(u))) or (blocked(c,u['user_id'],r['user_id']) and not(review and admin(u))):
            raise HTTPException(404,'Publicación no disponible.')
        suspended=c.execute('SELECT suspended FROM community_user_state WHERE user_id=?',(r['user_id'],)).fetchone()
        if suspended and suspended[0] and not(review and admin(u)):raise HTTPException(404,'Publicación no disponible.')
        if not business.can_read_post(c,u['user_id'],pid,review and admin(u)):raise HTTPException(404,'Publicación no disponible.')
        if not (withdraw and (r['user_id']==u['user_id'] or u.get('role')=='superadmin')):
            for mid in carousel.ids(c,pid,r['media_id']):auto_moderation.require(c,mid)
        return r

    def post_row(c,r,u):
        result=dict(r);result['author']=profile(c,r['user_id'],u)
        checks=[auto_moderation.check(c,mid) for mid in carousel.ids(c,r['id'],r['media_id'])];checks=[x for x in checks if x]
        result['content_check']=next(({'status':x['status']} for x in checks if x['status']!='approved'),({'status':'approved'} if checks else None))
        result['media_ids']=carousel.ids(c,r['id'],r['media_id'])
        for name,table in [('reactions','community_reactions'),('comments','community_comments')]:
            extra=' AND deleted=0' if name=='comments' else ''
            result[name]=c.execute(f'SELECT count(*) FROM {table} WHERE post_id=?'+extra,(r['id'],)).fetchone()[0]
            if name=='reactions':
                from community_public_sharing import guest_count
                result[name]+=guest_count(c,r['id'])
        for name,table in [('liked','community_reactions'),('saved','community_saves')]:
            result[name]=bool(c.execute(f'SELECT 1 FROM {table} WHERE user_id=? AND post_id=?',(u['user_id'],r['id'])).fetchone())
        if r['media_id']:
            m=c.execute('SELECT mime FROM community_media WHERE id=?',(r['media_id'],)).fetchone();result['media_type']=m[0] if m else None
        ch=c.execute('SELECT channel_id FROM community_post_channels WHERE post_id=?',(r['id'],)).fetchone()
        result['channel_id']=ch[0] if ch else None
        result.update(content_permissions.flags(c,r['id']))
        result['can_download']=r['user_id']==u['user_id'] or result['allow_download']
        result['can_share']=r['user_id']==u['user_id'] or result['allow_share']
        result['is_official']=not ch and user_exists(c,r['user_id'])['role']=='superadmin'
        pick=c.execute('SELECT * FROM community_picks WHERE post_id=?',(r['id'],)).fetchone()
        result['pick']=dict(pick) if pick else None
        result['corrections']=[dict(x) for x in c.execute('SELECT note,created_at FROM community_pick_corrections WHERE post_id=? ORDER BY id',(r['id'],))]
        return result

    @app.get('/community-config',include_in_schema=False)
    def config():
        return JSONResponse({'enabled':enabled()},headers={'Cache-Control':'no-store'})

    @app.get('/comunidad',include_in_schema=False)
    def community_redirect():return RedirectResponse('/comunidad/',status_code=307)

    @app.get('/comunidad/',include_in_schema=False)
    def community_home():
        if not enabled():raise HTTPException(404,'Comunidad todavía no está habilitada.')
        return FileResponse(static/'index.html',headers={'Cache-Control':'no-store','Content-Security-Policy':"default-src 'self'; script-src 'self' https://www.youtube.com https://s.ytimg.com; style-src 'self'; img-src 'self' blob:; media-src 'self' blob:; connect-src 'self'; frame-src 'self' https://www.youtube.com https://www.instagram.com https://www.facebook.com https://www.tiktok.com; object-src 'none'; base-uri 'self'; frame-ancestors 'self'"})

    @app.get('/api/community/me')
    def me(u=Depends(actor)):
        with db(True) as c:
            ensure_profile(c,u)
            now=int(time.time())
            c.execute('INSERT INTO community_activity VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET last_seen=excluded.last_seen',(u['user_id'],now,now))
            return {'profile':profile(c,u['user_id'],u),'sports':SPORTS,'is_moderator':admin(u),'is_business_admin':u.get('role')=='superadmin','business_enabled':business.enabled(),'access_state':access_control.state(c,u['user_id'])}

    @app.patch('/api/community/me')
    def edit_me(payload:ProfileIn,u=Depends(actor)):
        if not payload.display_name.strip():raise HTTPException(422,'Escribe tu nombre público.')
        if payload.account_type not in {'member','business','creator'} or any(x not in SPORTS for x in payload.sports):raise HTTPException(422,'Perfil inválido.')
        with db(True) as c:
            throttle(c,u,'profile',10);ensure_profile(c,u)
            if payload.avatar_id:
                avatar=c.execute("SELECT 1 FROM community_media WHERE id=? AND user_id=? AND purpose='avatar' AND mime LIKE 'image/%'",(payload.avatar_id,u['user_id'])).fetchone()
                if not avatar:raise HTTPException(400,'La foto debe ser tuya y de tipo imagen.')
                auto_moderation.enqueue(c,payload.avatar_id)
            c.execute('UPDATE community_profiles SET display_name=?,bio=?,sports=?,account_type=?,avatar_id=? WHERE user_id=?',
                      (payload.display_name.strip(),payload.bio.strip(),json.dumps(list(dict.fromkeys(payload.sports))),payload.account_type,payload.avatar_id,u['user_id']))
            return profile(c,u['user_id'],u)

    @app.get('/api/community/people')
    def people(q:str=Query('',max_length=60),u=Depends(actor)):
        with db() as c:
            rows=c.execute('SELECT user_id FROM community_profiles WHERE instr(lower(display_name),lower(?))>0 ORDER BY display_name LIMIT 100',(q.strip(),)).fetchall()
            result=[]
            for r in rows:
                try:result.append(profile(c,r[0],u))
                except HTTPException:continue
                if len(result)>=20:break
            return result

    @app.get('/api/community/profiles/{uid}')
    def get_profile(uid:str,u=Depends(actor)):
        with db() as c:return profile(c,uid,u)

    @app.get('/api/community/official-posts')
    def official_posts(before:int=Query(2147483647,ge=1),limit:int=Query(3,ge=1,le=12),u=Depends(actor)):
        uid=u['user_id']
        with db() as c:
            rows=c.execute("""SELECT p.* FROM community_posts p JOIN users n ON n.user_id=p.user_id
                JOIN community_profiles v ON v.user_id=p.user_id
                WHERE n.role='superadmin' AND p.id<? AND p.deleted=0 AND p.hidden=0
                AND NOT EXISTS (SELECT 1 FROM community_content_checks ac WHERE ac.status<>'approved' AND (ac.media_id=p.media_id OR ac.media_id IN (SELECT pm.media_id FROM community_post_media pm WHERE pm.post_id=p.id)))
                AND NOT EXISTS (SELECT 1 FROM community_post_channels pc WHERE pc.post_id=p.id)
                AND NOT EXISTS (SELECT 1 FROM community_user_state s WHERE s.user_id=p.user_id AND s.suspended=1)
                AND NOT EXISTS (SELECT 1 FROM community_blocks b WHERE
                    (b.user_id=? AND b.target_id=p.user_id) OR (b.user_id=p.user_id AND b.target_id=?))
                ORDER BY p.id DESC LIMIT ?""",(before,uid,uid,limit+1)).fetchall()
            page=rows[:limit]
            return {'items':[post_row(c,r,u) for r in page],'next':page[-1]['id'] if len(rows)>limit else None}

    @app.get('/api/community/posts')
    def feed(mode:str='recent',sport:str='',author:str='',exclude_official:bool=False,before:int=Query(2147483647,ge=1),limit:int=Query(12,ge=1,le=20),u=Depends(actor)):
        if mode not in {'recent','following','saved'} or (sport and sport not in SPORTS):raise HTTPException(422,'Filtro inválido.')
        uid=u['user_id'];where=['p.id<?','p.deleted=0','p.hidden=0','NOT EXISTS (SELECT 1 FROM community_post_channels pc WHERE pc.post_id=p.id)'];args=[before]
        where.append(carousel.POST_SQL)
        if exclude_official and not author:where.append("u.role<>'superadmin'")
        if sport:where.append('p.sport=?');args.append(sport)
        if author:where.append('p.user_id=?');args.append(author)
        if mode=='following':where.append('p.user_id IN (SELECT target_id FROM community_follows WHERE user_id=?)');args.append(uid)
        if mode=='saved':where.append('p.id IN (SELECT post_id FROM community_saves WHERE user_id=?)');args.append(uid)
        where.append('NOT EXISTS (SELECT 1 FROM community_blocks b WHERE (b.user_id=? AND b.target_id=p.user_id) OR (b.user_id=p.user_id AND b.target_id=?))');args.extend([uid,uid])
        where.append('NOT EXISTS (SELECT 1 FROM community_user_state s WHERE s.user_id=p.user_id AND s.suspended=1)')
        with db() as c:
            rows=c.execute('SELECT p.* FROM community_posts p JOIN users u ON u.user_id=p.user_id WHERE '+' AND '.join(where)+' ORDER BY p.id DESC LIMIT ?',args+[limit]).fetchall()
            return {'items':[post_row(c,r,u) for r in rows],'next':rows[-1]['id'] if len(rows)==limit else None,'access_state':access_control.state(c,uid)}

    def validate_post(c,payload,u,now,publication_at=None,schedule_id=None):
        community_instagram_publish.validate(c,payload,u)
        access_control.can_publish(c,u)
        attachments=carousel.payload_ids(payload);payload.media_ids=attachments;payload.media_id=attachments[0] if attachments else None
        if payload.sport not in SPORTS:raise HTTPException(422,'Selecciona un deporte.')
        payload.link=external_links.normalize(payload.link) if payload.link.strip() else external_links.from_content(payload.content)
        if not payload.content.strip() and not payload.media_id and not payload.link:raise HTTPException(422,'Escribe algo, adjunta un archivo o agrega un enlace compatible.')
        for mid in attachments:
            r=c.execute("SELECT filename,mime FROM community_media WHERE id=? AND user_id=? AND purpose='post'",(mid,u['user_id'])).fetchone()
            used=c.execute('SELECT 1 FROM community_posts p WHERE '+carousel.BIND,(mid,)).fetchone()
            import community_scheduling
            if not r or used or community_scheduling.media_reserved(c,mid,schedule_id):raise HTTPException(400,'El archivo no es tuyo o ya está asociado o reservado.')
            if len(attachments)>1 and not r['mime'].startswith('image/'):raise HTTPException(422,'El carrusel admite hasta 10 imágenes. Los videos se publican individualmente.')
            if not (media_dir/r['filename']).is_file():raise HTTPException(409,'El archivo adjunto ya no está disponible.')
            image_memory.register(c,mid,media_dir)
            auto_moderation.enqueue(c,mid)
            if schedule_id is not None and not auto_moderation.available(c,mid):raise HTTPException(409,'Una imagen sigue pendiente o fue rechazada. Revisa y reprograma después de aprobar todas.')
        if (payload.channel_id or payload.pick) and not business.enabled():raise HTTPException(404,'Canales todavía no habilitados.')
        if payload.channel_id:
            ch=c.execute('SELECT * FROM community_channels WHERE id=?',(payload.channel_id,)).fetchone()
            if not ch or not ch['enabled'] or ch['owner_id']!=u['user_id'] or not business.active(c,u['user_id'],'tipster'):raise HTTPException(403,'Solo el tipster activo puede publicar en su canal privado.')
        if payload.pick and payload.pick.event_at<=max(now,publication_at or now):raise HTTPException(422,'La publicación del pick debe ser anterior al encuentro.')

    def persist_post(c,payload,u,now):
        ensure_profile(c,u)
        cursor=c.execute('INSERT INTO community_posts(user_id,content,sport,media_id,link,created_at) VALUES (?,?,?,?,?,?)',
                         (u['user_id'],payload.content.strip(),payload.sport,payload.media_id,payload.link.strip(),now))
        pid=cursor.lastrowid
        for position,mid in enumerate(carousel.payload_ids(payload)):c.execute('INSERT INTO community_post_media VALUES (?,?,?)',(pid,mid,position))
        if payload.channel_id:c.execute('INSERT INTO community_post_channels VALUES (?,?)',(pid,payload.channel_id))
        if payload.channel_id:content_permissions.save(c,pid,payload.allow_download,payload.allow_share)
        if payload.pick:
            pick=payload.pick
            c.execute('INSERT INTO community_picks VALUES (?,?,?,?,?,?,?,?)',(pid,pick.event,pick.market,pick.selection,pick.odds,pick.units,pick.event_at,now))
        community_instagram_publish.enqueue(c,payload,u,pid,now)
        return pid

    @app.post('/api/community/posts')
    def create_post(payload:PostIn,u=Depends(actor)):
        with db(True) as c:
            throttle(c,u,'post',4);now=int(time.time());validate_post(c,payload,u,now)
            pid=persist_post(c,payload,u,now)
            return post_row(c,c.execute('SELECT * FROM community_posts WHERE id=?',(pid,)).fetchone(),u)

    @app.get('/api/community/posts/{pid}')
    def read_post(pid:int,u=Depends(actor)):
        with db() as c:return post_row(c,get_post(c,pid,u),u)

    @app.delete('/api/community/posts/{pid}')
    def delete_post(pid:int,u=Depends(actor)):
        filenames=[]
        with db(True) as c:
            r=get_post(c,pid,u,review=True,withdraw=True)
            if r['user_id']!=u['user_id'] and not admin(u):raise HTTPException(403,'Solo puedes eliminar tus publicaciones.')
            if c.execute('SELECT 1 FROM community_picks WHERE post_id=?',(pid,)).fetchone() and not admin(u):raise HTTPException(409,'Los picks publicados se conservan; agrega una corrección. Moderación puede ocultarlos.')
            c.execute("UPDATE community_posts SET deleted=1,content='' WHERE id=?",(pid,))
            for mid in carousel.ids(c,pid,r['media_id']):
                file=c.execute('SELECT filename FROM community_media WHERE id=?',(mid,)).fetchone()
                if file:filenames.append(file[0])
                c.execute('DELETE FROM community_media WHERE id=?',(mid,))
            c.execute("INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)",(u['user_id'],'delete_post',str(pid),'Eliminación',int(time.time())))
        for filename in filenames:
            target=(media_dir/filename).resolve()
            if target.parent==media_dir.resolve():target.unlink(missing_ok=True)
        return {'ok':True}

    @app.put('/api/community/posts/{pid}/{action}')
    def interaction(pid:int,action:str,payload:ActiveIn,request:Request,u=Depends(actor)):
        if action not in {'like','save'}:raise HTTPException(404)
        table='community_reactions' if action=='like' else 'community_saves'
        with db(True) as c:
            get_post(c,pid,u);throttle(c,u,'interaction',80)
            if action=='like':
                from community_public_sharing import remove_guest
                remove_guest(c,pid,request)
            if payload.active:c.execute(f'INSERT OR IGNORE INTO {table} VALUES (?,?)',(u['user_id'],pid))
            else:c.execute(f'DELETE FROM {table} WHERE user_id=? AND post_id=?',(u['user_id'],pid))
        return {'active':payload.active}

    @app.get('/api/community/posts/{pid}/comments')
    def comments(pid:int,after:int=Query(0,ge=0),u=Depends(actor)):
        with db() as c:
            get_post(c,pid,u)
            rows=c.execute('''SELECT x.* FROM community_comments x JOIN users n ON n.user_id=x.user_id
            WHERE x.post_id=? AND x.deleted=0 AND x.id>? AND NOT EXISTS (
            SELECT 1 FROM community_blocks b WHERE (b.user_id=? AND b.target_id=x.user_id) OR (b.user_id=x.user_id AND b.target_id=?))
            AND NOT EXISTS (SELECT 1 FROM community_user_state s WHERE s.user_id=x.user_id AND s.suspended=1)
            ORDER BY x.id LIMIT 50''',(pid,after,u['user_id'],u['user_id'])).fetchall()
            return {'items':[{**dict(r),'author':profile(c,r['user_id'],u)} for r in rows],'next':rows[-1]['id'] if len(rows)==50 else None}

    @app.post('/api/community/posts/{pid}/comments')
    def add_comment(pid:int,payload:CommentIn,u=Depends(actor)):
        if not payload.content.strip():raise HTTPException(422,'Escribe tu comentario.')
        with db(True) as c:
            access_control.can_publish(c,u);get_post(c,pid,u);throttle(c,u,'comment',20);ensure_profile(c,u)
            if payload.parent_id:
                parent=c.execute('SELECT * FROM community_comments WHERE id=? AND post_id=? AND deleted=0',(payload.parent_id,pid)).fetchone()
                if not parent or blocked(c,u['user_id'],parent['user_id']):raise HTTPException(400,'Respuesta no disponible.')
            cursor=c.execute('INSERT INTO community_comments(post_id,user_id,content,parent_id,created_at) VALUES (?,?,?,?,?)',(pid,u['user_id'],payload.content.strip(),payload.parent_id,int(time.time())))
            return {'id':cursor.lastrowid}

    @app.delete('/api/community/comments/{cid}')
    def remove_comment(cid:int,u=Depends(actor)):
        with db(True) as c:
            r=c.execute('SELECT * FROM community_comments WHERE id=? AND deleted=0',(cid,)).fetchone()
            if not r:raise HTTPException(404)
            get_post(c,r['post_id'],u,review=True)
            if r['user_id']!=u['user_id'] and not admin(u):raise HTTPException(403)
            c.execute("UPDATE community_comments SET deleted=1,content='' WHERE id=?",(cid,))
            c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(u['user_id'],'delete_comment',str(cid),'Eliminación',int(time.time())))
        return {'ok':True}

    @app.put('/api/community/profiles/{uid}/follow')
    def follow(uid:str,payload:ActiveIn,u=Depends(actor)):
        with db(True) as c:
            require_pair(c,u,uid);profile(c,uid,u);throttle(c,u,'follow')
            if payload.active:c.execute('INSERT OR IGNORE INTO community_follows VALUES (?,?)',(u['user_id'],uid))
            else:c.execute('DELETE FROM community_follows WHERE user_id=? AND target_id=?',(u['user_id'],uid))
        return {'active':payload.active}

    @app.get('/api/community/blocks')
    def blocks(u=Depends(actor)):
        with db() as c:
            return [dict(r) for r in c.execute('SELECT b.target_id,p.display_name FROM community_blocks b JOIN community_profiles p ON p.user_id=b.target_id WHERE b.user_id=?',(u['user_id'],)).fetchall()]

    @app.put('/api/community/profiles/{uid}/block')
    def block(uid:str,payload:ActiveIn,u=Depends(actor)):
        with db(True) as c:
            user_exists(c,uid);throttle(c,u,'block',20)
            if uid==u['user_id']:raise HTTPException(400,'No puedes bloquearte.')
            if payload.active:
                c.execute('INSERT OR IGNORE INTO community_blocks VALUES (?,?)',(u['user_id'],uid))
                c.execute('DELETE FROM community_follows WHERE (user_id=? AND target_id=?) OR (user_id=? AND target_id=?)',(u['user_id'],uid,uid,u['user_id']))
            else:c.execute('DELETE FROM community_blocks WHERE user_id=? AND target_id=?',(u['user_id'],uid))
        return {'active':payload.active}

    @app.post('/api/community/reports')
    def report(payload:ReportIn,u=Depends(actor)):
        if len(payload.reason.strip())<3:raise HTTPException(422,'Describe el motivo.')
        with db(True) as c:
            if payload.kind=='post':get_post(c,payload.target_id,u)
            elif payload.kind=='comment':
                row=c.execute('SELECT * FROM community_comments WHERE id=? AND deleted=0',(payload.target_id,)).fetchone()
                if not row:raise HTTPException(404)
                get_post(c,row['post_id'],u)
                if blocked(c,u['user_id'],row['user_id']):raise HTTPException(404)
            elif payload.kind=='user':profile(c,payload.target_id,u)
            else:raise HTTPException(422,'Reporte inválido.')
            throttle(c,u,'report',10,3600)
            c.execute('INSERT OR IGNORE INTO community_reports(user_id,kind,target_id,reason,created_at) VALUES (?,?,?,?,?)',(u['user_id'],payload.kind,payload.target_id,payload.reason.strip(),int(time.time())))
        return {'ok':True}

    @app.post('/api/community/media')
    async def upload(purpose:str=Form('post'),file:UploadFile=File(...),u=Depends(actor)):
        if purpose not in {'post','avatar'}:raise HTTPException(422)
        prefix=await file.read(32)
        mime,ext=(None,None)
        if prefix.startswith(b'\x89PNG\r\n\x1a\n'):mime,ext='image/png','.png'
        elif prefix.startswith(b'\xff\xd8\xff'):mime,ext='image/jpeg','.jpg'
        elif prefix[:4]==b'RIFF' and prefix[8:12]==b'WEBP':mime,ext='image/webp','.webp'
        elif prefix[4:8]==b'ftyp':mime,ext='video/mp4','.mp4'
        elif prefix.startswith(b'\x1a\x45\xdf\xa3'):mime,ext='video/webm','.webm'
        if not mime or (purpose=='avatar' and not mime.startswith('image/')):raise HTTPException(415,'Usa JPG, PNG, WebP, MP4 o WebM; foto de perfil solo imagen.')
        limit=(4 if mime.startswith('image/') else 100)*1024*1024
        mid=uuid.uuid4().hex;filename=mid+ext;target=media_dir/filename;size=0;committed=False
        try:
            with target.open('xb') as output:
                chunk=prefix
                while chunk:
                    size+=len(chunk)
                    if size>limit:raise HTTPException(413,'Máximo 4 MB por imagen o 100 MB por video (máximo 5 minutos).')
                    output.write(chunk);chunk=await file.read(65536)
            if mime.startswith('video/'):
                await asyncio.to_thread(community_video_limits.validate, target)
            else:
                await asyncio.to_thread(storage_cleanup.validate_image,target,mime)
            with db(True) as c:
                access_control.can_publish(c,u);throttle(c,u,'upload',20,3600)
                storage_cleanup.before_upload(c,u['user_id'],size)
                used=c.execute('SELECT coalesce(sum(size),0) FROM community_media WHERE user_id=?',(u['user_id'],)).fetchone()[0]
                total=c.execute('SELECT coalesce(sum(size),0) FROM community_media').fetchone()[0]
                if used+size>storage_cleanup.USER_LIMIT:raise HTTPException(413,'Tu cuota de archivos está llena. Revisa Almacenamiento y limpieza automática.')
                if total+size>storage_cleanup.total_limit():raise HTTPException(413,'La cuota global de Connect está llena. El administrador puede revisar Almacenamiento y limpieza automática.')
                c.execute('INSERT INTO community_media VALUES (?,?,?,?,?,?,?)',(mid,u['user_id'],purpose,mime,size,filename,int(time.time())))
                image_memory.register(c,mid,media_dir)
                auto_moderation.enqueue(c,mid)
            committed=True
            await asyncio.to_thread(storage_cleanup.drain,db,media_dir)
            return {'id':mid,'mime':mime,'size':size}
        except BaseException:
            if not committed:target.unlink(missing_ok=True)
            raise
        finally:await file.close()

    @app.delete('/api/community/media/{mid}')
    def delete_media(mid:str,u=Depends(actor)):
        with db(True) as c:
            row=c.execute('SELECT * FROM community_media WHERE id=? AND user_id=?',(mid,u['user_id'])).fetchone()
            if not row:raise HTTPException(404)
            if c.execute('SELECT 1 FROM community_posts p WHERE ? IN (SELECT pm.media_id FROM community_post_media pm WHERE pm.post_id=p.id UNION SELECT p.media_id) AND deleted=0',(mid,)).fetchone() or c.execute('SELECT 1 FROM community_profiles WHERE avatar_id=?',(mid,)).fetchone():
                raise HTTPException(409,'El archivo está en uso.')
            import community_scheduling
            if community_scheduling.media_reserved(c,mid):raise HTTPException(409,'El archivo está reservado por una publicación programada.')
            c.execute('DELETE FROM community_media WHERE id=?',(mid,))
        (media_dir/row['filename']).unlink(missing_ok=True)
        return {'ok':True}

    @app.get('/api/community/media/{mid}')
    def media(mid:str,download:bool=False,u=Depends(actor)):
        with db() as c:
            row=c.execute('SELECT * FROM community_media WHERE id=?',(mid,)).fetchone()
            if not row:raise HTTPException(404)
            auto_moderation.require(c,mid)
            user_exists(c,row['user_id'])
            if blocked(c,u['user_id'],row['user_id']):raise HTTPException(404)
            if row['purpose']=='post':
                post=c.execute('SELECT p.id FROM community_posts p WHERE ? IN (SELECT pm.media_id FROM community_post_media pm WHERE pm.post_id=p.id UNION SELECT p.media_id)',(mid,)).fetchone()
                if post:
                    attached=get_post(c,post[0],u)
                    if download:content_permissions.require(c,attached,u,'download')
                elif row['user_id']!=u['user_id']:raise HTTPException(404)
            elif not c.execute('SELECT 1 FROM community_profiles WHERE avatar_id=?',(mid,)).fetchone() and row['user_id']!=u['user_id']:raise HTTPException(404)
            suspended=c.execute('SELECT suspended FROM community_user_state WHERE user_id=?',(row['user_id'],)).fetchone()
            if suspended and suspended[0]:raise HTTPException(404)
            target=(media_dir/row['filename']).resolve()
            if target.parent!=media_dir.resolve() or not target.is_file():raise HTTPException(404)
            if download:return FileResponse(target,media_type=row['mime'],filename='proheat-archivo'+target.suffix,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
            return FileResponse(target,media_type=row['mime'],headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Content-Disposition':'inline'})

    @app.get('/api/community/admin/reports')
    def reports(state:str='open',u=Depends(moderator)):
        if state not in {'open','resolved','dismissed'}:raise HTTPException(422)
        with db() as c:
            rows=[dict(r) for r in c.execute('SELECT * FROM community_reports WHERE state=? ORDER BY id DESC LIMIT 100',(state,)).fetchall()]
            for r in rows:
                if r['kind']=='post':target=c.execute('SELECT id,user_id,content,hidden,deleted FROM community_posts WHERE id=?',(r['target_id'],)).fetchone()
                elif r['kind']=='comment':target=c.execute('SELECT id,user_id,post_id,content,deleted FROM community_comments WHERE id=?',(r['target_id'],)).fetchone()
                elif r['kind']=='campaign':target=c.execute('SELECT id,title,content FROM community_campaigns WHERE id=?',(r['target_id'],)).fetchone()
                else:target=c.execute('SELECT user_id,display_name,bio FROM community_profiles WHERE user_id=?',(r['target_id'],)).fetchone()
                r['target']=dict(target) if target else None
            return rows

    @app.put('/api/community/admin/reports/{rid}')
    def resolve(rid:int,payload:ResolveIn,u=Depends(moderator)):
        if payload.state not in {'resolved','dismissed'}:raise HTTPException(422)
        with db(True) as c:
            if not c.execute('SELECT 1 FROM community_reports WHERE id=?',(rid,)).fetchone():raise HTTPException(404)
            c.execute('UPDATE community_reports SET state=? WHERE id=?',(payload.state,rid))
            c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(u['user_id'],'report_'+payload.state,str(rid),'Revisión',int(time.time())))
        return {'ok':True}

    @app.put('/api/community/admin/posts/{pid}/hidden')
    def hide(pid:int,payload:ModerateIn,u=Depends(moderator)):
        if len(payload.reason.strip())<3:raise HTTPException(422,'Describe el motivo.')
        with db(True) as c:
            if not c.execute('SELECT 1 FROM community_posts WHERE id=?',(pid,)).fetchone():raise HTTPException(404)
            c.execute('UPDATE community_posts SET hidden=? WHERE id=?',(int(payload.active),pid))
            c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(u['user_id'],'hide' if payload.active else 'restore',str(pid),payload.reason.strip(),int(time.time())))
        return {'ok':True}

    @app.put('/api/community/admin/users/{uid}/suspended')
    def suspend(uid:str,payload:ModerateIn,u=Depends(moderator)):
        if len(payload.reason.strip())<3:raise HTTPException(422,'Describe el motivo.')
        with db(True) as c:
            target=user_exists(c,uid)
            if target['role'] in {'superadmin','subadmin'}:raise HTTPException(400,'No puedes suspender a un moderador desde Comunidad.')
            if access_control.state(c,uid) in {'muted','removed'}:raise HTTPException(409,'Usa los controles de acceso del administrador principal para este estado.')
            access_control.set_state(c,uid,'suspended' if payload.active else 'approved',u['user_id'],payload.reason.strip())
            c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(u['user_id'],'suspend' if payload.active else 'unsuspend',uid,payload.reason.strip(),int(time.time())))
        return {'ok':True}

    auto_moderation.install(app,native,locals())
    content_permissions.install(app,native,locals())
    access_control.install(app,native,locals())
    import community_public_sharing
    community_public_sharing.install(app,native,locals())
    import community_scheduling
    community_scheduling.install(app,native,{**locals(),'PostIn':PostIn})
    import community_subscriber_payments
    community_subscriber_payments.install(app,native,locals())
    business.install(app,native,{**locals(),'SPORTS':SPORTS})
    import community_admin
    community_admin.install(app,native,locals())

    import community_social_sync
    community_social_sync.install(app,native,{**locals(),'PostIn':PostIn,'SPORTS':SPORTS})

    import community_comment_visibility
    community_comment_visibility.install(app,native,locals())

    import community_post_editing
    community_post_editing.install(app,native,locals())

    community_instagram_publish.install(app,native,{**locals(),"PostIn":PostIn})
    storage_cleanup.install(app,native,locals())
