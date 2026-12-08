"""Per-post controls for Connect sharing/download features; does not provide DRM."""
import time
from fastapi import Depends,HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel,ConfigDict,StrictBool
SCHEMA='''CREATE TABLE IF NOT EXISTS community_content_permissions (
 post_id INTEGER PRIMARY KEY,allow_download INTEGER NOT NULL DEFAULT 0,allow_share INTEGER NOT NULL DEFAULT 0);'''
def private(c,pid):return bool(c.execute('SELECT 1 FROM community_post_channels WHERE post_id=?',(pid,)).fetchone())
def flags(c,pid):
    if not private(c,pid):return {'allow_download':True,'allow_share':True}
    ready=c.execute("SELECT 1 FROM sqlite_master WHERE name='community_content_permissions'").fetchone()
    r=c.execute('SELECT allow_download,allow_share FROM community_content_permissions WHERE post_id=?',(pid,)).fetchone() if ready else None
    return {'allow_download':bool(r and r[0]),'allow_share':bool(r and r[1])}
def save(c,pid,download,share):
    c.execute('INSERT INTO community_content_permissions VALUES (?,?,?) ON CONFLICT(post_id) DO UPDATE SET allow_download=excluded.allow_download,allow_share=excluded.allow_share',(pid,int(download),int(share)))
def require(c,r,u,kind):
    if r['user_id']!=u['user_id'] and not flags(c,r['id'])['allow_'+kind]:raise HTTPException(403,'El autor no permite '+('descargar este archivo.' if kind=='download' else 'compartir esta publicación.'))
class Permissions(BaseModel):
    model_config=ConfigDict(extra='forbid')
    allow_download:StrictBool
    allow_share:StrictBool

def install(app,native,ctx):
    db=ctx['db'];actor=ctx['actor']
    def init():
        if ctx['enabled']():
            with db() as c:c.executescript(SCHEMA)
    app.router.add_event_handler('startup',init)
    @app.patch('/api/community/posts/{pid}/permissions')
    def change(pid:int,p:Permissions,u=Depends(actor)):
        with db(True) as c:
            r=ctx['get_post'](c,pid,u)
            if r['user_id']!=u['user_id']:raise HTTPException(403,'Solo el autor puede cambiar estos permisos.')
            if not private(c,pid):raise HTTPException(409,'Estos controles corresponden a publicaciones de canales privados.')
            save(c,pid,p.allow_download,p.allow_share)
            c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(u['user_id'],'content_permissions',str(pid),f'Descarga={p.allow_download}; compartir={p.allow_share}',int(time.time())))
            return ctx['post_row'](c,r,u)
    @app.get('/api/community/posts/{pid}/share')
    def share(pid:int,u=Depends(actor)):
        with db() as c:
            r=ctx['get_post'](c,pid,u);require(c,r,u,'share');restricted=private(c,pid)
            return {'path':f'/comunidad/?post={pid}' if restricted else f'/comunidad/publicacion/{pid}','requires_channel_access':restricted}
    @app.get('/api/community/posts/{pid}/download')
    def download(pid:int,u=Depends(actor)):
        with db() as c:
            r=ctx['get_post'](c,pid,u);require(c,r,u,'download')
            m=c.execute("SELECT filename,mime FROM community_media WHERE id=? AND user_id=? AND purpose='post'",(r['media_id'],r['user_id'])).fetchone() if r['media_id'] else None
            if not m:raise HTTPException(404,'Esta publicación no tiene un archivo descargable.')
            target=(ctx['media_dir']/m['filename']).resolve()
            if target.parent!=ctx['media_dir'].resolve() or not target.is_file():raise HTTPException(404)
            return FileResponse(target,media_type=m['mime'],filename=f'proheat-publicacion-{pid}'+target.suffix,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
