"""Local media quarantine. Decisions survive restarts and disabled workers.

No text classifier or external inference calls. Legacy published files are not
retroactively assessed. SQL and read gates remain active for tracked files.
"""
import community_carousels as carousel
import community_image_memory as image_memory
import asyncio
import json
import logging
import math
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from fastapi import Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt

SCHEMA='''
CREATE TABLE IF NOT EXISTS community_content_checks (
 media_id TEXT PRIMARY KEY,status TEXT NOT NULL,reason TEXT NOT NULL DEFAULT '',
 score REAL,frames INTEGER NOT NULL DEFAULT 0,model TEXT NOT NULL DEFAULT '',
 created_at INTEGER NOT NULL,updated_at INTEGER NOT NULL,revision INTEGER NOT NULL DEFAULT 1,
 lease TEXT NOT NULL DEFAULT '',reviewer TEXT NOT NULL DEFAULT '',approved_at INTEGER);
CREATE INDEX IF NOT EXISTS community_content_pending ON community_content_checks(status,created_at);
'''
POST_SQL="NOT EXISTS (SELECT 1 FROM community_content_checks ac WHERE ac.media_id=p.media_id AND ac.status<>'approved')"

def enabled():return os.getenv('PROHEAT_CONTENT_ANALYSIS','false').lower()=='true'
def check(c,mid):
    if not mid:return None
    r=c.execute('SELECT * FROM community_content_checks WHERE media_id=?',(mid,)).fetchone()
    return dict(r) if r else None
def available(c,mid):
    r=check(c,mid)
    return not r or r['status']=='approved'
def require(c,mid):
    if not available(c,mid):raise HTTPException(404,'Archivo pendiente de revisión o rechazado.')
def enqueue(c,mid):
    if enabled() and mid:
        now=int(time.time())
        c.execute("INSERT OR IGNORE INTO community_content_checks(media_id,status,reason,created_at,updated_at) VALUES (?,'pending','En espera del análisis local.',?,?)",(mid,now,now))

class Decision(BaseModel):
    model_config=ConfigDict(extra='forbid')
    action:str
    reason:str=Field(min_length=3,max_length=500)
    revision:StrictInt

class Analyzer:
    def __init__(self,ctx):self.ctx=ctx;self.stop=None;self.task=None
    def analyze(self,row):
        source=(self.ctx['media_dir']/row['filename']).resolve()
        if source.parent!=self.ctx['media_dir'].resolve() or not source.is_file():raise RuntimeError('Archivo no disponible.')
        python=Path(os.getenv('PROHEAT_CONTENT_PYTHON',sys.executable))
        model=Path(os.getenv('PROHEAT_CONTENT_MODEL',str(Path(__file__).parent/'models'/'model_quantized.onnx')))
        if not python.is_file() or not model.is_file():raise RuntimeError('Detector sin preparar. Ejecuta preparar_detector.ps1 o revisa manualmente.')
        request={'path':str(source),'mime':row['mime'],'model':str(model.resolve()),'ffmpeg':os.getenv('PROHEAT_FFMPEG','')}
        # Resolving a venv Python symlink would bypass that environment on Linux.
        run=subprocess.run([str(python.absolute()),str(Path(__file__).with_name('community_content_scanner.py'))],input=json.dumps(request),text=True,capture_output=True,timeout=150,env={**os.environ,'OMP_NUM_THREADS':'1'},cwd=str(Path(__file__).parent))
        if run.returncode:raise RuntimeError('El detector local no pudo analizar el archivo. Revisa su instalación o decide manualmente.')
        result=json.loads(run.stdout)
        if result.get('outcome') not in {'approved','review'}:raise RuntimeError('Respuesta del detector inválida.')
        score=result.get('score')
        if score is not None and (not isinstance(score,(int,float)) or not math.isfinite(score) or not 0<=score<=1):raise RuntimeError('Puntuación inválida.')
        if result['outcome']=='approved' and (score is None or result.get('frames',0)<1 or score>=0.35):raise RuntimeError('Resultado incompleto del detector.')
        return result
    def process_one(self):
        if not enabled() or not self.ctx['enabled']():return False
        now=int(time.time());lease=uuid.uuid4().hex;db=self.ctx['db']
        with db(True) as c:
            # A crashed process is recovered only after its bounded subprocess lease expires.
            c.execute("UPDATE community_content_checks SET status='pending',lease='',revision=revision+1 WHERE status='processing' AND updated_at<?",(now-300,))
            row=c.execute("SELECT m.*,a.revision FROM community_content_checks a JOIN community_media m ON m.id=a.media_id WHERE a.status='pending' ORDER BY a.created_at,a.media_id LIMIT 1").fetchone()
            if not row:return False
            row=dict(row)
            c.execute("UPDATE community_content_checks SET status='processing',lease=?,updated_at=?,revision=revision+1 WHERE media_id=? AND status='pending'",(lease,now,row['id']))
        try:result=self.analyze(row)
        except Exception as e:
            logging.getLogger(__name__).warning('Local media check failed (%s)',type(e).__name__)
            result={'outcome':'error','reason':str(e) if isinstance(e,RuntimeError) else 'Análisis incompleto. Revisión manual o reintento necesario.','frames':0}
        with db(True) as c:
            current=check(c,row['id'])
            if result['outcome']=='approved' and c.execute('SELECT 1 FROM community_posts p JOIN community_picks k ON k.post_id=p.id WHERE ? IN (SELECT pm.media_id FROM community_post_media pm WHERE pm.post_id=p.id UNION SELECT p.media_id) AND k.event_at<=? AND (? IS NULL OR ?>=k.event_at)',(row['id'],int(time.time()),current['approved_at'] if current else None,current['approved_at'] if current else None)).fetchone():
                result={**result,'outcome':'review','reason':'El encuentro del pick ya comenzó durante la revisión. No se publica automáticamente.'}
            changed=c.execute("UPDATE community_content_checks SET status=?,reason=?,score=?,frames=?,model=?,updated_at=?,lease='',revision=revision+1,approved_at=CASE WHEN ?='approved' THEN coalesce(approved_at,?) ELSE approved_at END WHERE media_id=? AND status='processing' AND lease=?",(result['outcome'],str(result.get('reason',''))[:500],result.get('score'),result.get('frames',0),str(result.get('model',''))[:150],int(time.time()),result['outcome'],int(time.time()),row['id'],lease)).rowcount
            if changed:c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',('local_detector','content_'+result['outcome'],row['id'],str(result.get('reason',''))[:500],int(time.time())))
        return True
    async def loop(self):
        while not self.stop.is_set():
            try:more=await asyncio.to_thread(self.process_one)
            except Exception:
                logging.getLogger(__name__).exception('Local content worker failed');more=False
            try:await asyncio.wait_for(self.stop.wait(),timeout=0.1 if more else 3)
            except asyncio.TimeoutError:pass
    async def start(self):
        if not self.ctx['enabled']():return
        with self.ctx['db']() as c:c.executescript(SCHEMA)
        image_memory.startup(self.ctx['db'],self.ctx['media_dir'])
        if enabled():self.stop=asyncio.Event();self.task=asyncio.create_task(self.loop())
    async def shutdown(self):
        if self.task:self.stop.set();await self.task

def install(app,native,ctx):
    db=ctx['db'];actor=ctx['actor'];service=Analyzer(ctx);app.state.community_content_analyzer=service
    app.router.add_event_handler('startup',service.start)
    app.router.add_event_handler('shutdown',service.shutdown)
    def principal(u=Depends(ctx['moderator'])):
        if u.get('role')!='superadmin':raise HTTPException(403,'Solo el administrador principal revisa archivos públicos y privados.')
        return u
    @app.get('/admin/comunidad/contenido',include_in_schema=False)
    def page():
        if not ctx['enabled']():raise HTTPException(404)
        return FileResponse(native['STATIC_DIR']/'comunidad/content-review.html',headers={'Cache-Control':'no-store','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob:; media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'self'"})
    def listing(c,owner=None,state='all',before=2147483647):
        where=['a.rowid<?'];args=[before]
        if owner:where.append('m.user_id=?');args.append(owner)
        if state=='waiting':where.append("a.status IN ('pending','processing','review','error')")
        elif state!='all':where.append('a.status=?');args.append(state)
        rows=c.execute('''SELECT a.rowid AS cursor,a.*,m.user_id,m.mime,m.purpose,
            coalesce(v.display_name,u.name) AS display_name,
            p.id AS post_id,p.content,p.deleted,p.hidden,
            (SELECT channel_id FROM community_post_channels pc WHERE pc.post_id=p.id) AS channel_id
            FROM community_content_checks a JOIN community_media m ON m.id=a.media_id
            JOIN users u ON u.user_id=m.user_id LEFT JOIN community_profiles v ON v.user_id=m.user_id
            LEFT JOIN community_posts p ON m.id IN (SELECT pm.media_id FROM community_post_media pm WHERE pm.post_id=p.id UNION SELECT p.media_id) WHERE '''+' AND '.join(where)+' ORDER BY a.rowid DESC LIMIT 26',args).fetchall()
        items=[dict(r) for r in rows[:25]]
        return {'items':items,'next':items[-1]['cursor'] if len(rows)>25 else None,'enabled':enabled(),'scope':'Imágenes y fotogramas; no analiza texto ni audio. Videos: 1 fotograma por segundo, hasta 120 segundos.'}
    @app.get('/api/community/content-checks')
    def mine(before:int=Query(2147483647,ge=1),u=Depends(actor)):
        with db() as c:return listing(c,u['user_id'],before=before)
    @app.get('/api/community/admin/content-checks')
    def queue(state:str='waiting',before:int=Query(2147483647,ge=1),u=Depends(principal)):
        if state not in {'all','waiting','pending','processing','review','error','approved','rejected'}:raise HTTPException(422)
        with db() as c:return listing(c,state=state,before=before)
    @app.post('/api/community/admin/content-checks/{mid}/decision')
    def decide(mid:str,p:Decision,u=Depends(principal)):
        if p.action not in {'approve','reject','retry'} or len(p.reason.strip())<3:raise HTTPException(422,'Elige una acción y escribe el motivo.')
        with db(True) as c:
            r=check(c,mid)
            if not r:raise HTTPException(404)
            if r['revision']!=p.revision:raise HTTPException(409,'El análisis cambió. Actualiza el listado antes de decidir.')
            if p.action=='approve' and c.execute('SELECT 1 FROM community_posts p JOIN community_picks k ON k.post_id=p.id WHERE ? IN (SELECT pm.media_id FROM community_post_media pm WHERE pm.post_id=p.id UNION SELECT p.media_id) AND k.event_at<=? AND (? IS NULL OR ?>=k.event_at)',(mid,int(time.time()),r['approved_at'],r['approved_at'])).fetchone():raise HTTPException(409,'No se puede publicar un pick por primera vez después de iniciar el encuentro.')
            status={'approve':'approved','reject':'rejected','retry':'pending'}[p.action]
            fingerprint=c.execute('SELECT digest FROM community_image_fingerprints WHERE media_id=?',(mid,)).fetchone()
            if p.action=='retry' and fingerprint and c.execute("SELECT 1 FROM community_image_rules WHERE digest=?",(fingerprint[0],)).fetchone():raise HTTPException(409,'Esta imagen tiene una decisión global. Usa Aprobar o Rechazar para cambiarla; no es necesario reanalizarla.')
            c.execute("UPDATE community_content_checks SET status=?,reason=?,reviewer=?,updated_at=?,lease='',revision=revision+1,approved_at=CASE WHEN ?='approved' THEN coalesce(approved_at,?) ELSE approved_at END WHERE media_id=?",(status,p.reason.strip(),u['user_id'],int(time.time()),status,int(time.time()),mid))
            c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(u['user_id'],'content_manual_'+p.action,mid,p.reason.strip(),int(time.time())))
            copies=image_memory.remember(c,mid,status,u['user_id'],p.reason.strip(),ctx['media_dir']) if p.action in {'approve','reject'} else 0
        return {'ok':True,'status':status,'matching_files':copies}
    class PublicationDecision(BaseModel):
        model_config=ConfigDict(extra='forbid')
        reason:str=Field(min_length=3,max_length=500)
        media_id:str|None=None
    @app.post('/api/community/admin/posts/{pid}/not-approved')
    def reject_publication(pid:int,p:PublicationDecision,u=Depends(principal)):
        if len(p.reason.strip())<3:raise HTTPException(422,'Escribe un motivo.')
        with db(True) as c:
            row=c.execute('SELECT * FROM community_posts WHERE id=? AND deleted=0',(pid,)).fetchone()
            if not row:raise HTTPException(404)
            ids=carousel.ids(c,pid,row['media_id'])
            if p.media_id and p.media_id not in ids:raise HTTPException(422,'La imagen no pertenece a esta publicación.')
            copies=0
            if p.media_id:
                m=c.execute('SELECT mime FROM community_media WHERE id=?',(p.media_id,)).fetchone()
                if not m or not m[0].startswith('image/'):raise HTTPException(422,'El rechazo global corresponde a imágenes.')
                copies=image_memory.remember(c,p.media_id,'rejected',u['user_id'],p.reason.strip(),ctx['media_dir'])
                if not copies:raise HTTPException(409,'No se pudo identificar el archivo. No se aplicó el rechazo.')
            c.execute('UPDATE community_posts SET hidden=1 WHERE id=?',(pid,))
            c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(u['user_id'],'hide',str(pid),'No aprobada: '+p.reason.strip(),int(time.time())))
            return {'ok':True,'matching_files':copies}
    @app.get('/api/community/admin/content-checks/{mid}/media')
    def review_media(mid:str,u=Depends(principal)):
        with db(True) as c:
            row=c.execute('SELECT m.* FROM community_media m JOIN community_content_checks a ON a.media_id=m.id WHERE m.id=?',(mid,)).fetchone()
            if not row:raise HTTPException(404)
            path=(ctx['media_dir']/row['filename']).resolve()
            if path.parent!=ctx['media_dir'].resolve() or not path.is_file():raise HTTPException(404)
            c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(u['user_id'],'content_review_media',mid,'Revisión administrativa de archivo en cuarentena.',int(time.time())))
            return FileResponse(path,media_type=row['mime'],headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
