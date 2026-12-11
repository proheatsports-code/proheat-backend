"""Public views and browser-based guest likes. Private media never passes this gate."""
import community_auto_moderation as auto_moderation
import community_carousels as carousel
import hashlib
import hmac
import html
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import HTTPException, Request, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool

COOKIE='ph_connect_guest'
SCHEMA='''
CREATE TABLE IF NOT EXISTS community_public_meta (key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS community_guest_likes (
 post_id INTEGER NOT NULL,visitor_hash TEXT NOT NULL,created_at INTEGER NOT NULL,
 PRIMARY KEY(post_id,visitor_hash));
CREATE TABLE IF NOT EXISTS community_public_limits (
 digest TEXT NOT NULL,action TEXT NOT NULL,bucket INTEGER NOT NULL,count INTEGER NOT NULL,
 PRIMARY KEY(digest,action,bucket));
'''
def ready(c):return bool(c.execute("SELECT 1 FROM sqlite_master WHERE name='community_guest_likes'").fetchone())
def guest_count(c,pid):return c.execute('SELECT count(*) FROM community_guest_likes WHERE post_id=?',(pid,)).fetchone()[0] if ready(c) else 0
def secret(c):return c.execute("SELECT value FROM community_public_meta WHERE key='guest_signing_key'").fetchone()[0].encode()
def cookie_hash(c,value):
    if not value or not re.fullmatch(r'[a-f0-9]{48}\.[a-f0-9]{64}',value):return None
    token,sig=value.split('.')
    key=secret(c)
    if not hmac.compare_digest(hmac.new(key,token.encode(),hashlib.sha256).hexdigest(),sig):return None
    return hmac.new(key,('visitor:'+token).encode(),hashlib.sha256).hexdigest()
def remove_guest(c,pid,request):
    if not ready(c):return
    who=cookie_hash(c,request.cookies.get(COOKIE))
    if who:c.execute('DELETE FROM community_guest_likes WHERE post_id=? AND visitor_hash=?',(pid,who))

class LikeIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    active:StrictBool

def install(app,native,ctx):
    db=ctx['db']
    def init():
        if ctx['enabled']():
            with db() as c:
                c.executescript(SCHEMA)
                c.execute("INSERT OR IGNORE INTO community_public_meta VALUES ('guest_signing_key',?)",(secrets.token_hex(32),));c.commit()
    app.router.add_event_handler('startup',init)
    def gate(c,pid):
        if not ctx['enabled']():raise HTTPException(404,'Publicación no disponible.')
        r=c.execute('''SELECT p.*,v.display_name FROM community_posts p JOIN users u ON u.user_id=p.user_id
            JOIN community_profiles v ON v.user_id=p.user_id
            WHERE p.id=? AND p.hidden=0 AND p.deleted=0
            AND NOT EXISTS(SELECT 1 FROM community_post_channels pc WHERE pc.post_id=p.id)
            AND NOT EXISTS(SELECT 1 FROM community_user_state s WHERE s.user_id=p.user_id AND s.suspended=1)''',(pid,)).fetchone()
        if not r:raise HTTPException(404,'Publicación no disponible o de acceso privado.')
        for mid in carousel.ids(c,pid,r['media_id']):auto_moderation.require(c,mid)
        return r
    def optional_user(request):
        auth=request.headers.get('authorization','')
        if not auth:return None
        u=native['get_session_user_by_token'](native['get_token_from_header'](auth))
        return ctx['actor'](request,u)
    def rate(c,request,action,max_count):
        now=int(time.time());bucket=now//60
        ip=request.client.host if request.client else 'unknown'
        digest=hmac.new(secret(c),(str(now//86400)+':'+ip).encode(),hashlib.sha256).hexdigest()
        c.execute('DELETE FROM community_public_limits WHERE bucket<?',(bucket-2,))
        c.execute('INSERT INTO community_public_limits VALUES (?,?,?,1) ON CONFLICT(digest,action,bucket) DO UPDATE SET count=count+1',(digest,action,bucket))
        if c.execute('SELECT count FROM community_public_limits WHERE digest=? AND action=? AND bucket=?',(digest,action,bucket)).fetchone()[0]>max_count:
            raise HTTPException(429,'Espera un momento antes de repetir esta acción.')
    def state(c,r,visitor,u):
        pid=r['id'];total=c.execute('SELECT count(*) FROM community_reactions x JOIN users v ON v.user_id=x.user_id WHERE post_id=?',(pid,)).fetchone()[0]+guest_count(c,pid)
        liked=bool(c.execute('SELECT 1 FROM community_reactions WHERE post_id=? AND user_id=?',(pid,u['user_id'])).fetchone()) if u else bool(visitor and c.execute('SELECT 1 FROM community_guest_likes WHERE post_id=? AND visitor_hash=?',(pid,visitor)).fetchone())
        return {'likes':total,'liked':liked,'authenticated':bool(u)}
    def ensure_guest(c,request):
        value=request.cookies.get(COOKIE);who=cookie_hash(c,value)
        if who:return who,None
        rate(c,request,'new_guest',30)
        token=secrets.token_hex(24);value=token+'.'+hmac.new(secret(c),token.encode(),hashlib.sha256).hexdigest()
        return cookie_hash(c,value),value
    def response(data,request,cookie=None):
        res=JSONResponse(data,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
        if cookie:res.set_cookie(COOKIE,cookie,max_age=365*86400,httponly=True,secure=request.url.scheme=='https',samesite='lax',path='/api/community/')
        return res

    import community_link_previews
    community_link_previews.install(app,native,ctx,gate)

    @app.get('/comunidad/publicacion/{pid}',include_in_schema=False)
    def page(pid:int,request:Request):
        if not ctx['enabled']():raise HTTPException(404)
        with db() as c:
            try:r=gate(c,pid);title=r['display_name']+' en ProHeat Connect';description=(r['content'] or 'Mira esta publicación deportiva en ProHeat Connect.')[:180];public=True
            except HTTPException:title='Publicación de ProHeat Connect';description='Inicia sesión para consultar contenido con acceso restringido.';public=False
        template=(native['STATIC_DIR']/'comunidad/shared-post.html').read_text(encoding='utf-8')
        base=community_link_previews.origin(request)
        canonical=base+f'/comunidad/publicacion/{pid}'
        preview=base+(f'/api/community/shared/posts/{pid}/preview.jpg' if public and r['media_id'] else '/api/community/shared/preview-default.jpg')
        # Replace placeholders in one pass: user content cannot introduce template tokens.
        values={'TITLE':title,'DESCRIPTION':description,'CANONICAL':canonical,'PREVIEW':preview,'IMAGE_ALT':'Vista previa de la publicación' if public else 'ProHeat Connect'}
        text=re.sub(r'@@(TITLE|DESCRIPTION|CANONICAL|PREVIEW|IMAGE_ALT)@@',lambda m:html.escape(values[m[1]],quote=True),template)
        if request.query_params.get('preview')=='1':
            panel='<aside class="card"><h2>Vista previa para compartir</h2><p>En Telegram o WhatsApp se podrá solicitar esta imagen cuando el enlace tenga acceso público por Internet.</p><img src="'+html.escape(preview,quote=True)+'" alt="Vista previa del enlace"></aside>'
            text=text.replace('</main>',panel+'</main>')
        return HTMLResponse(text,headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff','X-Robots-Tag':'index, follow' if public else 'noindex',
            'Content-Security-Policy':"default-src 'self'; script-src 'self' https://www.youtube.com https://s.ytimg.com; style-src 'self'; img-src 'self'; media-src 'self'; connect-src 'self'; frame-src 'self' https://www.youtube.com https://www.instagram.com https://www.facebook.com https://www.tiktok.com; object-src 'none'; base-uri 'none'; frame-ancestors 'self'"})

    @app.get('/api/community/public-feed')
    def public_feed(before:int=Query(2147483647,ge=1),limit:int=Query(12,ge=1,le=20)):
        if not ctx['enabled']():raise HTTPException(404,'Comunidad no disponible.')
        with db() as c:
            rows=c.execute('''SELECT p.id,u.role FROM community_posts p
                JOIN users u ON u.user_id=p.user_id
                JOIN community_profiles v ON v.user_id=p.user_id
                WHERE p.id<? AND p.deleted=0 AND p.hidden=0
                AND NOT EXISTS(SELECT 1 FROM community_post_channels pc WHERE pc.post_id=p.id)
                AND NOT EXISTS(SELECT 1 FROM community_user_state s WHERE s.user_id=p.user_id AND s.suspended=1)
                AND '''+carousel.POST_SQL+''' ORDER BY p.id DESC LIMIT ?''',(before,limit+1)).fetchall()
            items=[]
            for candidate in rows[:limit]:
                pid=candidate['id']
                try:r=gate(c,pid)
                except HTTPException as error:
                    if error.status_code==404:continue
                    raise
                media=c.execute("SELECT mime FROM community_media WHERE id=? AND user_id=? AND purpose='post'",(r['media_id'],r['user_id'])).fetchone() if r['media_id'] else None
                media_type=media['mime'] if media else None
                base=f'/api/community/shared/posts/{pid}'
                mids=carousel.ids(c,pid,r['media_id'])
                pick=c.execute('SELECT event,market,selection,odds,units,event_at,published_at FROM community_picks WHERE post_id=?',(pid,)).fetchone()
                corrections=[dict(row) for row in c.execute('SELECT note,created_at FROM community_pick_corrections WHERE post_id=? ORDER BY id',(pid,))]
                items.append({'id':pid,'author':r['display_name'],'content':r['content'],
                    'sport':r['sport'],'created_at':r['created_at'],'is_official':candidate['role']=='superadmin',
                    'images':[base+f'/media?index={i}' for i,_ in enumerate(mids)] if media_type and media_type.startswith('image/') else [],
                    'media_url':base+'/media' if media else None,'media_type':media_type,
                    'link':r['link'],'permalink':f'/comunidad/publicacion/{pid}',
                    'pick':dict(pick) if pick else None,'corrections':corrections,
                    'likes':c.execute('SELECT count(*) FROM community_reactions WHERE post_id=?',(pid,)).fetchone()[0]+guest_count(c,pid),
                    'comments':c.execute('SELECT count(*) FROM community_comments WHERE post_id=? AND deleted=0',(pid,)).fetchone()[0]})
            return JSONResponse({'items':items,'next':rows[limit-1]['id'] if len(rows)>limit else None},
                headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})

    @app.get('/api/community/shared/posts/{pid}')
    def view(pid:int,request:Request):
        u=optional_user(request)
        with db(True) as c:
            r=gate(c,pid)
            if u:ctx['get_post'](c,pid,u)
            who,cookie=ensure_guest(c,request)
            # On sign-in, transfer this browser's guest vote instead of counting it twice.
            if u and c.execute('SELECT 1 FROM community_guest_likes WHERE post_id=? AND visitor_hash=?',(pid,who)).fetchone():
                c.execute('INSERT OR IGNORE INTO community_reactions VALUES (?,?)',(u['user_id'],pid))
                c.execute('DELETE FROM community_guest_likes WHERE post_id=? AND visitor_hash=?',(pid,who))
            media=c.execute('SELECT mime FROM community_media WHERE id=?',(r['media_id'],)).fetchone() if r['media_id'] else None
            pick=c.execute('SELECT event,market,selection,odds,units,event_at,published_at FROM community_picks WHERE post_id=?',(pid,)).fetchone()
            corrections=[dict(x) for x in c.execute('SELECT note,created_at FROM community_pick_corrections WHERE post_id=? ORDER BY id',(pid,))]
            d={'id':pid,'content':r['content'],'sport':r['sport'],'created_at':r['created_at'],'author':r['display_name'],
               'images':[f'/api/community/shared/posts/{pid}/media?index={i}' for i,_ in enumerate(carousel.ids(c,pid,r['media_id']))] if media and media['mime'].startswith('image/') else [],
               'media_url':f'/api/community/shared/posts/{pid}/media' if media else None,'media_type':media['mime'] if media else None,
               'link':r['link'],'pick':dict(pick) if pick else None,'corrections':corrections,**state(c,r,who,u)}
            return response(d,request,cookie)

    @app.put('/api/community/shared/posts/{pid}/like')
    def like(pid:int,p:LikeIn,request:Request):
        if request.headers.get('x-proheat-action')!='like':raise HTTPException(403,'Recarga la publicación para continuar.')
        origin=request.headers.get('origin')
        if origin and (urlsplit(origin).scheme,urlsplit(origin).netloc)!=(request.url.scheme,request.url.netloc):raise HTTPException(403,'Origen no permitido.')
        u=optional_user(request)
        with db(True) as c:
            r=gate(c,pid)
            if u:ctx['get_post'](c,pid,u)
            who=cookie_hash(c,request.cookies.get(COOKIE))
            if not who:raise HTTPException(428,'Recarga la publicación antes de dar Me gusta.')
            rate(c,request,'like',60)
            if u:
                remove_guest(c,pid,request)
                if p.active:c.execute('INSERT OR IGNORE INTO community_reactions VALUES (?,?)',(u['user_id'],pid))
                else:c.execute('DELETE FROM community_reactions WHERE user_id=? AND post_id=?',(u['user_id'],pid))
            elif p.active:c.execute('INSERT OR IGNORE INTO community_guest_likes VALUES (?,?,?)',(pid,who,int(time.time())))
            else:c.execute('DELETE FROM community_guest_likes WHERE post_id=? AND visitor_hash=?',(pid,who))
            return response(state(c,r,who,u),request)

    @app.get('/api/community/shared/posts/{pid}/media')
    def media(pid:int,index:int=Query(0,ge=0,le=9)):
        with db() as c:
            r=gate(c,pid)
            mids=carousel.ids(c,pid,r['media_id'])
            if index>=len(mids):raise HTTPException(404)
            mid=mids[index]
            m=c.execute("SELECT filename,mime FROM community_media WHERE id=? AND user_id=? AND purpose='post'",(mid,r['user_id'])).fetchone()
            if not m or m['mime'] not in {'image/png','image/jpeg','image/webp','video/mp4','video/webm'}:raise HTTPException(404)
            target=(ctx['media_dir']/m['filename']).resolve()
            if target.parent!=ctx['media_dir'].resolve() or not target.is_file():raise HTTPException(404)
            return FileResponse(target,media_type=m['mime'],headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Content-Disposition':'inline'})

    import community_post_views
    community_post_views.install(app, native, ctx, locals())
