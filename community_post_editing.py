"""Owner-only caption and attachment edits; immutable picks and durable audit."""
import hashlib
import json
import time
from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
import community_carousels as carousel
import community_auto_moderation as moderation
import community_image_memory as memory
import community_user_moderation as access
import community_business as business
import community_scheduling as scheduling

SCHEMA='''CREATE TABLE IF NOT EXISTS community_post_edits (
 id INTEGER PRIMARY KEY AUTOINCREMENT,post_id INTEGER NOT NULL,actor TEXT NOT NULL,
 before_json TEXT NOT NULL,after_json TEXT NOT NULL,created_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS community_post_edits_post ON community_post_edits(post_id,id);'''

class EditIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    content:str=Field(max_length=3000)
    media_ids:list[str]=Field(max_length=10)
    revision:str=Field(pattern=r'^[a-f0-9]{64}$')

def install(app,native,ctx):
    db,actor=ctx['db'],ctx['actor']
    def init():
        if ctx['enabled']():
            with db() as c:c.executescript(SCHEMA)
    app.router.add_event_handler('startup',init)

    def own(c,pid,u,write=False):
        row=ctx['get_post'](c,pid,u,withdraw=True)
        if row['user_id']!=u['user_id']:raise HTTPException(403,'Solo puedes editar tus publicaciones.')
        access.can_publish(c,u)
        if write:
            ch=c.execute('SELECT ch.* FROM community_post_channels pc JOIN community_channels ch ON ch.id=pc.channel_id WHERE pc.post_id=?',(pid,)).fetchone()
            if ch and (not business.enabled() or not ch['enabled'] or ch['owner_id']!=u['user_id'] or not business.active(c,u['user_id'],'tipster')):
                raise HTTPException(403,'Necesitas un canal activo para editar su contenido.')
        return row

    def snapshot(c,row):
        value=dict(row)
        value['media_ids']=carousel.ids(c,row['id'],row['media_id'])
        return value

    def revision(c,row):
        value=snapshot(c,row)
        value['edit_sequence']=c.execute('SELECT coalesce(max(id),0) FROM community_post_edits WHERE post_id=?',(row['id'],)).fetchone()[0]
        return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

    def result(c,row):
        ids=carousel.ids(c,row['id'],row['media_id'])
        files=[]
        for mid in ids:
            r=c.execute('SELECT id,mime FROM community_media WHERE id=?',(mid,)).fetchone()
            if r:files.append({'id':r['id'],'mime':r['mime'],'status':(moderation.check(c,mid) or {}).get('status','approved')})
        return {'id':row['id'],'content':row['content'],'media_ids':ids,'files':files,'revision':revision(c,row),
                'has_pick':bool(c.execute('SELECT 1 FROM community_picks WHERE post_id=?',(row['id'],)).fetchone()),
                'pending':any(not moderation.available(c,mid) for mid in ids)}

    @app.get('/api/community/posts/{pid}/edit')
    def read_edit(pid:int,u=Depends(actor)):
        with db() as c:return result(c,own(c,pid,u))

    @app.patch('/api/community/posts/{pid}/edit')
    def save_edit(pid:int,payload:EditIn,u=Depends(actor)):
        with db(True) as c:
            row=own(c,pid,u,write=True)
            if payload.revision!=revision(c,row):raise HTTPException(409,'La publicación cambió. Cierra y abre el editor para cargar su versión actual.')
            ids=payload.media_ids
            if len(ids)!=len(set(ids)) or any(not 1<=len(mid)<=100 for mid in ids):raise HTTPException(422,'Archivos duplicados o identificadores inválidos.')
            if not payload.content.strip() and not ids and not row['link']:raise HTTPException(422,'Conserva texto, un archivo o un enlace en la publicación.')
            old=carousel.ids(c,pid,row['media_id'])
            for mid in ids:
                media=c.execute("SELECT filename,mime FROM community_media WHERE id=? AND user_id=? AND purpose='post'",(mid,u['user_id'])).fetchone()
                used=c.execute('SELECT 1 FROM community_posts p WHERE p.id<>? AND '+carousel.BIND,(pid,mid)).fetchone()
                if not media or used or scheduling.media_reserved(c,mid):raise HTTPException(400,'El archivo no es tuyo o está asociado o reservado en otra publicación.')
                target=(ctx['media_dir']/media['filename']).resolve()
                if target.parent!=ctx['media_dir'].resolve() or not target.is_file():raise HTTPException(409,'El archivo ya no está disponible.')
                if len(ids)>1 and not media['mime'].startswith('image/'):raise HTTPException(422,'Usa hasta 10 imágenes o un solo video.')
                if mid not in old:
                    memory.register(c,mid,ctx['media_dir'])
                    moderation.enqueue(c,mid)
            before=snapshot(c,row)
            if payload.content.strip()==row['content'] and ids==old:return result(c,row)
            ctx['throttle'](c,u,'edit_post',15)
            c.execute('DELETE FROM community_post_media WHERE post_id=?',(pid,))
            c.execute('UPDATE community_posts SET content=?,media_id=? WHERE id=?',(payload.content.strip(),ids[0] if ids else None,pid))
            for pos,mid in enumerate(ids):c.execute('INSERT INTO community_post_media(post_id,media_id,position) VALUES (?,?,?)',(pid,mid,pos))
            updated=c.execute('SELECT * FROM community_posts WHERE id=?',(pid,)).fetchone()
            now=int(time.time())
            c.execute('INSERT INTO community_post_edits(post_id,actor,before_json,after_json,created_at) VALUES (?,?,?,?,?)',
                      (pid,u['user_id'],json.dumps(before,ensure_ascii=False),json.dumps(snapshot(c,updated),ensure_ascii=False),now))
            c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',
                      (u['user_id'],'edit_post',str(pid),'Edición de texto o archivos; versión anterior conservada.',now))
            return result(c,updated)
