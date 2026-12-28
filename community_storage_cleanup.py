"""Opt-in site policy: user 80->20%, community 90->20%.

Planning never mutates data. Deletions and a persistent unlink queue share the
upload transaction; physical files are removed only after that transaction commits.
"""
import asyncio
from collections import Counter, defaultdict
import json
import logging
import os
from pathlib import Path
import time
from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StrictBool

USER_LIMIT = 250 * 1024 * 1024
SCHEMA = '''
CREATE TABLE IF NOT EXISTS community_storage_policy (
 id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER NOT NULL DEFAULT 0,
 updated_at INTEGER NOT NULL DEFAULT 0,actor TEXT NOT NULL DEFAULT '');
INSERT OR IGNORE INTO community_storage_policy(id) VALUES(1);
CREATE TABLE IF NOT EXISTS community_storage_unlink (
 filename TEXT PRIMARY KEY,created_at INTEGER NOT NULL,last_error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS community_storage_runs (
 id INTEGER PRIMARY KEY AUTOINCREMENT,created_at INTEGER NOT NULL,report TEXT NOT NULL);
'''

def total_limit():
    value=int(os.getenv('PROHEAT_COMMUNITY_MAX_BYTES',str(1024**3)))
    if value <= 0:raise ValueError('PROHEAT_COMMUNITY_MAX_BYTES debe ser positivo.')
    return value

def table(c,name):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())

def active(c):
    return bool(c.execute('SELECT enabled FROM community_storage_policy WHERE id=1').fetchone()[0])

def safe_name(name):
    return bool(name and Path(name).name==name and '/' not in name and '\\' not in name and name not in {'.','..'})

def plan(c, incoming_user=None, incoming_size=0):
    """Compute both rules on one consistent snapshot; reserve is never deleted."""
    limit=total_limit()
    media={r['id']:dict(r) for r in c.execute('SELECT * FROM community_media')}
    posts=[dict(r) for r in c.execute('SELECT * FROM community_posts WHERE deleted=0 ORDER BY created_at,id')]
    attachments=defaultdict(list)
    for r in c.execute('SELECT post_id,media_id FROM community_post_media ORDER BY position'):
        attachments[r[0]].append(r[1])
    references=defaultdict(set)
    for p in posts:
        mids=list(dict.fromkeys(attachments[p['id']] or ([p['media_id']] if p['media_id'] else [])))
        # Include the primary even if legacy data disagrees with the carousel.
        if p['media_id'] and p['media_id'] not in mids:mids.insert(0,p['media_id'])
        p['mids']=mids
        for mid in mids:references[mid].add(p['id'])
    protected={r[0] for r in c.execute('SELECT avatar_id FROM community_profiles WHERE avatar_id IS NOT NULL')}
    if table(c,'community_scheduled_posts'):
        for r in c.execute("SELECT media_id,payload FROM community_scheduled_posts WHERE status IN ('scheduled','blocked')"):
            if r[0]:protected.add(r[0])
            data=json.loads(r[1])
            if not isinstance(data,dict):raise ValueError('Publicación programada con formato inválido; limpieza detenida.')
            protected.update(data.get('media_ids') or [])
            if data.get('media_id'):protected.add(data['media_id'])
    picks={r[0] for r in c.execute('SELECT post_id FROM community_picks')} if table(c,'community_picks') else set()
    jobs=set()
    if table(c,'community_instagram_jobs'):
        jobs={r[0] for r in c.execute("SELECT post_id FROM community_instagram_jobs WHERE status NOT IN ('published','cancelled') OR lease_until>?",(int(time.time()),))}
    if table(c,'community_content_checks'):
        protected.update(r[0] for r in c.execute("SELECT media_id FROM community_content_checks WHERE status='processing'"))
    used=Counter()
    for m in media.values():used[m['user_id']]+=max(0,int(m['size']))
    total=sum(used.values());before=total;original=dict(used)
    counts=Counter(p['user_id'] for p in posts)
    eligible=defaultdict(list);blocked=Counter()
    for p in posts:
        if not p['mids']:continue # Text-only posts do not recover media quota.
        if p['id'] in picks or p['id'] in jobs:
            blocked[p['user_id']]+=1;continue
        rows=[media.get(mid) for mid in p['mids']]
        if any(not r or r['user_id']!=p['user_id'] or r['purpose']!='post' or not r['mime'].startswith(('image/','video/')) or not safe_name(r['filename']) or r['id'] in protected or references[r['id']]!={p['id']} for r in rows):
            blocked[p['user_id']]+=1;continue
        p['files']=rows;p['bytes']=sum(max(0,int(r['size'])) for r in rows)
        if p['bytes']>0:eligible[p['user_id']].append(p)
    selected=[];selected_ids=set();rules=[]
    # Remember the global trigger before the personal cleanups reduce its usage.
    global_trigger=(total+incoming_size)*100>=limit*90
    def take(p,reason):
        nonlocal total
        selected.append({**p,'rule':reason});selected_ids.add(p['id'])
        used[p['user_id']]-=p['bytes'];total-=p['bytes']
    for uid in sorted(used):
        extra=incoming_size if uid==incoming_user else 0
        if (used[uid]+extra)*100 < USER_LIMIT*80:continue
        target=USER_LIMIT*20//100
        for p in eligible[uid]:
            if used[uid]<=target:break
            take(p,'user_80_20')
        rules.append({'rule':'user_80_20','user_id':uid,'before_bytes':original[uid],'after_bytes':used[uid],'target_bytes':target,'target_reached':used[uid]<=target})
    if global_trigger:
        target=limit*20//100
        # Rank once after personal cleanups. Count all remaining active posts,
        # including text and protected posts; delete only eligible media posts.
        counts.subtract(p['user_id'] for p in selected)
        priority=sorted(used,key=lambda uid:(-counts[uid],uid))
        for uid in priority:
            for p in eligible[uid]:
                if total<=target:break
                if p['id'] not in selected_ids:take(p,'global_90_20')
            if total<=target:break
        rules.append({'rule':'global_90_20','before_bytes':before,'after_bytes':total,'target_bytes':target,'target_reached':total<=target,'priority':'most_posts_then_oldest'})
    return {'before_bytes':before,'after_bytes':total,'freed_bytes':before-total,'deleted_posts':len(selected),'user_before':original,'user_after':dict(used),'protected_posts':dict(blocked),'rules':rules,'posts':selected,'global_limit_bytes':limit,'user_limit_bytes':USER_LIMIT}

def summary(result):
    users={}
    for p in result['posts']:
        u=users.setdefault(p['user_id'],{'user_id':p['user_id'],'posts':0,'freed_bytes':0})
        u['posts']+=1;u['freed_bytes']+=p['bytes']
    return {key:result[key] for key in ('before_bytes','after_bytes','freed_bytes','deleted_posts','rules','global_limit_bytes','user_limit_bytes')} | {'users':list(users.values()),'protected_posts':sum(result['protected_posts'].values())}

def apply(c,result):
    now=int(time.time())
    for p in result['posts']:
        c.execute("UPDATE community_posts SET deleted=1,content='',link='' WHERE id=? AND deleted=0",(p['id'],))
        for row in p['files']:
            c.execute('INSERT OR IGNORE INTO community_storage_unlink(filename,created_at) VALUES(?,?)',(row['filename'],now))
            c.execute('DELETE FROM community_media WHERE id=?',(row['id'],))
            for name in ('community_image_fingerprints','community_content_checks'):
                if table(c,name):c.execute('DELETE FROM '+name+' WHERE media_id=?',(row['id'],))
        c.execute('DELETE FROM community_post_media WHERE post_id=?',(p['id'],))
        c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES(?,?,?,?,?)',('storage_policy','auto_cleanup',str(p['id']),json.dumps({'rule':p['rule'],'bytes':p['bytes'],'owner':p['user_id']},ensure_ascii=False),now))
    if result['rules']:
        c.execute('INSERT INTO community_storage_runs(created_at,report) VALUES(?,?)',(now,json.dumps(summary(result),ensure_ascii=False)))
        # Keep policy run summaries bounded. The existing per-post audit is retained.
        c.execute('DELETE FROM community_storage_runs WHERE id NOT IN (SELECT id FROM community_storage_runs ORDER BY id DESC LIMIT 100)')

def validate_image(source,mime):
    # A malformed upload must not cause an otherwise valid cleanup to commit.
    from PIL import Image
    try:
        with Image.open(source) as image:
            if image.format!={'image/png':'PNG','image/jpeg':'JPEG','image/webp':'WEBP'}.get(mime):raise ValueError('Formato inválido')
            if image.width*image.height>25_000_000:raise ValueError('Resolución demasiado grande')
            image.verify()
    except (OSError,ValueError,Image.DecompressionBombError):
        raise HTTPException(422,'La imagen no es válida o supera 25 millones de píxeles. Usa JPG, PNG o WebP válido.')

def before_upload(c,uid,size):
    if not active(c):return None
    result=plan(c,uid,size);apply(c,result)
    return summary(result)

def drain(db,media_dir):
    """Best effort: DB errors or unlink errors cannot invalidate a committed upload."""
    try:
        root=Path(media_dir).resolve()
        with db(True) as c:
            rows=c.execute('SELECT filename FROM community_storage_unlink ORDER BY created_at,filename LIMIT 500').fetchall()
            for row in rows:
                name=row[0];candidate=root/name;path=candidate.resolve()
                if not safe_name(name) or candidate.is_symlink() or path.parent!=root:
                    c.execute("UPDATE community_storage_unlink SET last_error='Ruta no válida' WHERE filename=?",(name,));continue
                if c.execute('SELECT 1 FROM community_media WHERE filename=?',(name,)).fetchone():continue
                try:path.unlink(missing_ok=True)
                except OSError:
                    c.execute("UPDATE community_storage_unlink SET last_error='No se pudo borrar el archivo' WHERE filename=?",(name,));continue
                c.execute('DELETE FROM community_storage_unlink WHERE filename=?',(name,))
    except Exception:
        logging.getLogger(__name__).exception('No se pudo completar la eliminación física de medios de Connect')

class PolicyIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    enabled:StrictBool
    confirmation:str=''

class Worker:
    def __init__(self,ctx):self.ctx=ctx;self.task=None;self.stop=None
    def cycle(self):
        if not self.ctx['enabled']():return
        with self.ctx['db'](True) as c:
            if active(c):apply(c,plan(c))
        drain(self.ctx['db'],self.ctx['media_dir'])
    async def loop(self):
        while not self.stop.is_set():
            try:await asyncio.to_thread(self.cycle)
            except Exception:logging.getLogger(__name__).exception('Limpieza automática de Connect detenida en este ciclo')
            try:await asyncio.wait_for(self.stop.wait(),timeout=60)
            except asyncio.TimeoutError:pass
    async def start(self):
        if not self.ctx['enabled']():return
        with self.ctx['db']() as c:c.executescript(SCHEMA)
        self.stop=asyncio.Event();self.task=asyncio.create_task(self.loop())
    async def shutdown(self):
        if self.task:self.stop.set();await self.task

def install(app,native,ctx):
    db=ctx['db'];actor=ctx['actor'];worker=Worker(ctx)
    app.router.add_event_handler('startup',worker.start)
    app.router.add_event_handler('shutdown',worker.shutdown)
    def admin(u):
        if u.get('role')!='superadmin':raise HTTPException(403,'Solo el administrador principal puede configurar la limpieza.')
    @app.get('/api/community/storage/me')
    def my_storage(u=Depends(actor)):
        with db() as c:
            used=c.execute('SELECT coalesce(sum(size),0) FROM community_media WHERE user_id=?',(u['user_id'],)).fetchone()[0]
            return {'enabled':active(c),'used_bytes':used,'limit_bytes':USER_LIMIT,'user_trigger':80,'global_trigger':90,'target':20}
    @app.get('/api/community/admin/storage/preview')
    def preview(u=Depends(actor)):
        admin(u)
        with db() as c:
            c.execute('BEGIN')
            result=summary(plan(c));result['enabled']=active(c)
            names={r[0]:r[1] for r in c.execute('SELECT user_id,display_name FROM community_profiles')}
            for user in result['users']:user['display_name']=names.get(user['user_id'],user['user_id'])
            result['pending_files']=c.execute('SELECT count(*) FROM community_storage_unlink').fetchone()[0]
            last=c.execute('SELECT created_at,report FROM community_storage_runs ORDER BY id DESC LIMIT 1').fetchone()
            result['last_run']={'created_at':last[0],**json.loads(last[1])} if last else None
            return result
    @app.put('/api/community/admin/storage/policy')
    def set_policy(payload:PolicyIn,u=Depends(actor)):
        admin(u)
        if payload.enabled and payload.confirmation!='ACTIVAR LIMPIEZA 80 90 20':
            raise HTTPException(422,'Confirma el borrado permanente para activar la política.')
        with db(True) as c:
            c.execute('UPDATE community_storage_policy SET enabled=?,updated_at=?,actor=? WHERE id=1',(int(payload.enabled),int(time.time()),u['user_id']))
            c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES(?,?,?,?,?)',(u['user_id'],'storage_policy','all_users','enabled' if payload.enabled else 'disabled',int(time.time())))
        return {'enabled':payload.enabled}
