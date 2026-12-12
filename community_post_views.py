"""Post impressions with the explicit ProHeat Admin exception and access gates."""
import time
import uuid
from urllib.parse import urlsplit
from fastapi import HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

ADMIN_ID = 'admin_default_001'
SCHEMA = '''
CREATE TABLE IF NOT EXISTS community_post_view_totals (
 post_id INTEGER PRIMARY KEY, total INTEGER NOT NULL DEFAULT 0 CHECK(total>=0));
CREATE TABLE IF NOT EXISTS community_post_view_unique (
 post_id INTEGER NOT NULL, viewer_key TEXT NOT NULL, created_at INTEGER NOT NULL,
 PRIMARY KEY(post_id,viewer_key));
CREATE TABLE IF NOT EXISTS community_post_view_events (
 post_id INTEGER NOT NULL, viewer_key TEXT NOT NULL, event_id TEXT NOT NULL, created_at INTEGER NOT NULL,
 PRIMARY KEY(post_id,event_id));
'''
class ViewIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    event_id: str = Field(min_length=36,max_length=36)

def count(c,pid):
    row=c.execute('SELECT total FROM community_post_view_totals WHERE post_id=?',(pid,)).fetchone()
    return row[0] if row else 0

def register_view(c,post,viewer_key,event_id,user):
    try:
        parsed=uuid.UUID(event_id)
        if parsed.version != 4 or str(parsed)!=event_id:raise ValueError()
    except (ValueError,AttributeError):raise HTTPException(422,'Identificador de visualizacion invalido.')
    author_admin=post['user_id']==ADMIN_ID and bool(c.execute("SELECT 1 FROM users WHERE user_id=? AND role='superadmin'",(ADMIN_ID,)).fetchone())
    viewer_admin=bool(user and user['user_id']==ADMIN_ID and user.get('role')=='superadmin')
    repeat=author_admin or viewer_admin
    previous=c.execute('SELECT viewer_key FROM community_post_view_events WHERE post_id=? AND event_id=?',(post['id'],event_id)).fetchone()
    if previous:
        # A lost first guest response must not double-count or lose the browser's unique-view marker.
        if not repeat and previous[0].startswith('guest:') and viewer_key.startswith('guest:'):
            c.execute('INSERT OR IGNORE INTO community_post_view_unique VALUES (?,?,?)',(post['id'],viewer_key,int(time.time())))
        return {'post_id':post['id'],'views':count(c,post['id']),'counted':False}
    if not repeat and c.execute('SELECT 1 FROM community_post_view_unique WHERE post_id=? AND viewer_key=?',(post['id'],viewer_key)).fetchone():
        return {'post_id':post['id'],'views':count(c,post['id']),'counted':False}
    c.execute('INSERT INTO community_post_view_events VALUES (?,?,?,?)',(post['id'],viewer_key,event_id,int(time.time())))
    inserted=1 if repeat else c.execute('INSERT OR IGNORE INTO community_post_view_unique VALUES (?,?,?)',(post['id'],viewer_key,int(time.time()))).rowcount
    if inserted:
        c.execute('''INSERT INTO community_post_view_totals(post_id,total) VALUES (?,1)
            ON CONFLICT(post_id) DO UPDATE SET total=total+1''',(post['id'],))
    return {'post_id':post['id'],'views':count(c,post['id']),'counted':bool(inserted)}

def public_origin_matches(value,request):
    # Use the configured public origin, not Railway's internal HTTP transport
    # or untrusted forwarded headers. Local trials use the existing origin helper.
    from community_link_previews import origin as public_origin
    expected=urlsplit(public_origin(request))
    try:
        supplied=urlsplit(value.strip())
        if supplied.username is not None or supplied.password is not None or supplied.path or supplied.query or supplied.fragment:
            return False
        def normalized(url):
            if url.scheme not in ('http','https') or not url.hostname:return None
            return (url.scheme.lower(),url.hostname.lower(),url.port or (443 if url.scheme=='https' else 80))
        return normalized(supplied) is not None and normalized(supplied)==normalized(expected)
    except ValueError:
        return False

def install(app,native,ctx,public):
    db=ctx['db']
    def init():
        if ctx['enabled']():
            with db() as c:c.executescript(SCHEMA)
    app.router.add_event_handler('startup',init)
    def accessible(c,pid,u):
        return ctx['get_post'](c,pid,u) if u else public['gate'](c,pid)
    @app.get('/api/community/post-views')
    def totals(request:Request,ids:str=Query(...,max_length=400)):
        if not ctx['enabled']():raise HTTPException(404)
        parts=ids.split(',')
        if not parts or len(parts)>25 or any(not p.isascii() or not p.isdigit() or not 0<int(p)<2**63 for p in parts):
            raise HTTPException(422,'Publicaciones invalidas.')
        u=public['optional_user'](request)
        result={};durations={}
        with db() as c:
            for pid in dict.fromkeys(map(int,parts)):
                try:post=accessible(c,pid,u)
                except HTTPException as e:
                    if e.status_code in (403,404):continue
                    raise
                result[str(pid)]=count(c,pid)
                proheat=post['user_id']==ADMIN_ID and bool(c.execute("SELECT 1 FROM users WHERE user_id=? AND role='superadmin'",(ADMIN_ID,)).fetchone())
                durations[str(pid)]=500 if proheat else 1000
        return public['response']({'views':result,'minimum_visible_ms':durations},request)
    @app.post('/api/community/posts/{pid}/view')
    def view(pid:int,payload:ViewIn,request:Request):
        if not ctx['enabled']():raise HTTPException(404)
        if not 0<pid<2**63:raise HTTPException(404)
        if request.headers.get('x-proheat-action')!='view':raise HTTPException(403,'Solicitud de vista invalida.')
        origin=request.headers.get('origin')
        if origin and not public_origin_matches(origin,request):
            raise HTTPException(403,'Origen no permitido.')
        u=public['optional_user'](request)
        with db(True) as c:
            post=accessible(c,pid,u)
            if u:
                who='user:'+u['user_id'];cookie=None
                ctx['throttle'](c,u,'post_view',600)
            else:
                public['rate'](c,request,'post_view',1200)
                visitor,cookie=public['ensure_guest'](c,request)
                who='guest:'+visitor
            data=register_view(c,post,who,payload.event_id,u)
            return public['response'](data,request,cookie)
