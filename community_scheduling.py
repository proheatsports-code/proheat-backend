"""Durable one-time post scheduling. Publication and job completion share one transaction."""
import asyncio
import json
import logging
import time
from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, StrictInt
import community_business as business

SCHEMA='''
CREATE TABLE IF NOT EXISTS community_scheduled_posts (
 id INTEGER PRIMARY KEY AUTOINCREMENT,user_id TEXT NOT NULL,payload TEXT NOT NULL,
 scheduled_at INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'scheduled',
 created_at INTEGER NOT NULL,updated_at INTEGER NOT NULL,published_at INTEGER,
 post_id INTEGER UNIQUE,reason TEXT NOT NULL DEFAULT '',media_id TEXT);
CREATE INDEX IF NOT EXISTS community_scheduled_due ON community_scheduled_posts(status,scheduled_at);
CREATE INDEX IF NOT EXISTS community_scheduled_owner ON community_scheduled_posts(user_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS community_scheduled_media ON community_scheduled_posts(media_id)
 WHERE media_id IS NOT NULL AND status IN ('scheduled','blocked');
'''

def media_reserved(c,mid,except_id=None):
    if not mid:return False
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='community_scheduled_posts'").fetchone():return False
    return bool(c.execute("""SELECT 1 FROM community_scheduled_posts s WHERE s.status IN ('scheduled','blocked') AND s.id!=?
        AND (s.media_id=? OR EXISTS(SELECT 1 FROM json_each(s.payload,'$.media_ids') j WHERE j.value=?))""",(except_id or -1,mid,mid)).fetchone())


class Scheduler:
    def __init__(self,ctx):self.ctx=ctx;self.task=None;self.stop=None
    def audit(self,c,uid,action,target,reason):
        c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(uid,action,str(target),reason,int(time.time())))
    def publish_due(self,now=None):
        if not self.ctx['enabled']():return 0
        now=int(time.time()) if now is None else now
        db=self.ctx['db'];count=0
        with db() as c:ids=[r[0] for r in c.execute("SELECT id FROM community_scheduled_posts WHERE status='scheduled' AND scheduled_at<=? ORDER BY scheduled_at,id LIMIT 25",(now,))]
        for sid in ids:
            try:
                with db(True) as c:
                    row=c.execute("SELECT * FROM community_scheduled_posts WHERE id=? AND status='scheduled' AND scheduled_at<=?",(sid,now)).fetchone()
                    if not row:continue
                    if not self.ctx['enabled']():continue
                    native_user=c.execute('SELECT * FROM users WHERE user_id=?',(row['user_id'],)).fetchone()
                    if not native_user:raise HTTPException(409,'La cuenta ya no existe.')
                    u=dict(native_user)
                    sus=c.execute('SELECT suspended FROM community_user_state WHERE user_id=?',(row['user_id'],)).fetchone()
                    if sus and sus[0]:raise HTTPException(409,'Acceso a Comunidad suspendido.')
                    p=self.ctx['PostIn'].model_validate(json.loads(row['payload']))
                    self.ctx['validate_post'](c,p,u,now,schedule_id=sid)
                    pid=self.ctx['persist_post'](c,p,u,now)
                    c.execute("UPDATE community_scheduled_posts SET status='published',post_id=?,published_at=?,updated_at=?,reason='' WHERE id=?",(pid,now,now,sid))
                    self.audit(c,u['user_id'],'scheduled_post_published',sid,'Publicación #'+str(pid))
                    count+=1
            except Exception as error:
                # The publishing transaction has rolled back before changing the job state.
                reason=str(error.detail) if isinstance(error,HTTPException) else 'No se pudo publicar; revisa y reprograma la publicación.'
                if not isinstance(error,HTTPException):logging.getLogger(__name__).exception('Scheduled job %s failed',sid)
                with db(True) as c:
                    r=c.execute("SELECT user_id FROM community_scheduled_posts WHERE id=? AND status='scheduled'",(sid,)).fetchone()
                    if r:
                        c.execute("UPDATE community_scheduled_posts SET status='blocked',reason=?,updated_at=? WHERE id=?",(reason,now,sid))
                        self.audit(c,r[0],'scheduled_post_blocked',sid,reason)
        return count
    async def loop(self):
        while not self.stop.is_set():
            try:await asyncio.to_thread(self.publish_due)
            except Exception:logging.getLogger(__name__).exception('Scheduled post worker failed; will retry')
            try:await asyncio.wait_for(self.stop.wait(),timeout=15)
            except asyncio.TimeoutError:pass
    async def start(self):
        if not self.ctx['enabled']():return
        with self.ctx['db']() as c:c.executescript(SCHEMA)
        self.stop=asyncio.Event();self.task=asyncio.create_task(self.loop())
    async def shutdown(self):
        if self.task:self.stop.set();await self.task

def install(app,native,ctx):
    service=Scheduler(ctx);app.state.community_scheduler=service
    app.router.add_event_handler('startup',service.start)
    app.router.add_event_handler('shutdown',service.shutdown)
    PostIn=ctx['PostIn'];db=ctx['db'];actor=ctx['actor']
    class ScheduledIn(BaseModel):
        model_config=ConfigDict(extra='forbid')
        post:PostIn
        scheduled_at:StrictInt
    def mine(c,sid,u):
        r=c.execute('SELECT * FROM community_scheduled_posts WHERE id=? AND user_id=?',(sid,u['user_id'])).fetchone()
        if not r:raise HTTPException(404,'Publicación programada no encontrada.')
        return r
    def serialize(r):
        d={k:r[k] for k in ('id','scheduled_at','status','created_at','updated_at','published_at','post_id','reason')};d['post']=json.loads(r['payload']);d['timezone']='America/Mexico_City';return d
    def validate(c,p,u,sid=None):
        now=int(time.time())
        if not now+30<=p.scheduled_at<=now+366*86400:raise HTTPException(422,'Programa al menos 30 segundos después y como máximo un año adelante.')
        selfcheck=c.execute("SELECT count(*) FROM community_scheduled_posts WHERE user_id=? AND status IN ('scheduled','blocked') AND id!=?",(u['user_id'],sid or -1)).fetchone()[0]
        if selfcheck>=100:raise HTTPException(409,'Tienes 100 publicaciones pendientes; cancela o publica algunas.')
        ctx['validate_post'](c,p.post,u,now,publication_at=p.scheduled_at,schedule_id=sid)
    @app.get('/api/community/scheduled-posts')
    def listing(before:int=Query(2147483647,ge=1),u=Depends(actor)):
        with db() as c:
            rows=c.execute('SELECT * FROM community_scheduled_posts WHERE user_id=? AND id<? ORDER BY id DESC LIMIT 30',(u['user_id'],before)).fetchall()
            return {'items':[serialize(r) for r in rows],'next':rows[-1]['id'] if len(rows)==30 else None,'timezone':'America/Mexico_City'}
    @app.post('/api/community/scheduled-posts')
    def create(p:ScheduledIn,u=Depends(actor)):
        with db(True) as c:
            ctx['throttle'](c,u,'schedule',15);validate(c,p,u);ctx['ensure_profile'](c,u);now=int(time.time())
            sid=c.execute('''INSERT INTO community_scheduled_posts(user_id,payload,scheduled_at,created_at,updated_at,media_id)
                VALUES (?,?,?,?,?,?)''',(u['user_id'],p.post.model_dump_json(),p.scheduled_at,now,now,p.post.media_id)).lastrowid
            service.audit(c,u['user_id'],'scheduled_post_created',sid,'Programada para '+str(p.scheduled_at))
            return serialize(mine(c,sid,u))
    @app.put('/api/community/scheduled-posts/{sid}')
    def edit(sid:int,p:ScheduledIn,u=Depends(actor)):
        with db(True) as c:
            r=mine(c,sid,u)
            if r['status'] not in ('scheduled','blocked'):raise HTTPException(409,'Solo se editan publicaciones pendientes o detenidas.')
            ctx['throttle'](c,u,'schedule_edit',20);validate(c,p,u,sid);now=int(time.time())
            c.execute("UPDATE community_scheduled_posts SET payload=?,scheduled_at=?,updated_at=?,status='scheduled',reason='',media_id=? WHERE id=?",(p.post.model_dump_json(),p.scheduled_at,now,p.post.media_id,sid))
            service.audit(c,u['user_id'],'scheduled_post_updated',sid,'Edición y reprogramación antes de publicar.')
            return serialize(mine(c,sid,u))
    @app.post('/api/community/scheduled-posts/{sid}/cancel')
    def cancel(sid:int,u=Depends(actor)):
        with db(True) as c:
            r=mine(c,sid,u)
            if r['status'] not in ('scheduled','blocked'):raise HTTPException(409,'La publicación ya se publicó o canceló.')
            c.execute("UPDATE community_scheduled_posts SET status='cancelled',updated_at=?,reason='' WHERE id=?",(int(time.time()),sid))
            service.audit(c,u['user_id'],'scheduled_post_cancelled',sid,'Cancelada antes de publicar.')
            return {'ok':True}
