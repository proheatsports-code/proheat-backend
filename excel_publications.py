"""Persistent admin Excel publication queue; active predictions change only on publication."""
import asyncio
from contextlib import closing
from datetime import datetime
import hashlib
import io
import json
import logging
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import sqlite3
import time
import uuid
import zipfile
from zoneinfo import ZoneInfo
from fastapi import Depends, File, Form, HTTPException, UploadFile

ZONE = ZoneInfo('America/Mexico_City')
SCHEMA = '''CREATE TABLE IF NOT EXISTS admin_excel_publications(
id TEXT PRIMARY KEY, owner TEXT NOT NULL, filename TEXT NOT NULL, due INTEGER NOT NULL,
created INTEGER NOT NULL, published INTEGER, status TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
result TEXT NOT NULL, digest TEXT NOT NULL, request_key TEXT UNIQUE NOT NULL);
CREATE INDEX IF NOT EXISTS admin_excel_publications_due ON admin_excel_publications(status,due);'''

class Publications:
    def __init__(self, native):
        self.n = native
        self.data = Path(native['DATA_DIR'])
        self.root = self.data / 'scheduled_excel'
        self.task = None
        self.stop = None

    def db(self):
        c = sqlite3.connect(str(self.n['DB_PATH']), timeout=30)
        c.row_factory = sqlite3.Row
        return c

    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with closing(self.db()) as c:
            c.executescript(SCHEMA)
            c.commit()

    def audit(self, c, owner, action, details):
        c.execute('INSERT INTO admin_logs(admin_user_id,action,details,created_at) VALUES (?,?,?,?)',
                  (owner, action, details, datetime.now(ZONE).isoformat()))

    @staticmethod
    def public(row):
        result = json.loads(row['result'])
        return {k: row[k] for k in ('id','filename','due','created','published','status','reason')} | {
            'timezone':'America/Mexico_City', 'date':result['date'], 'counts':result['counts']}

    def listing(self):
        with closing(self.db()) as c:
            return {'items':[self.public(r) for r in c.execute(
                'SELECT * FROM admin_excel_publications ORDER BY created DESC,id DESC LIMIT 100')],
                'timezone':'America/Mexico_City'}

    async def upload(self, file, admin, mode='now', publish_at='', request_key=''):
        if mode not in ('now','scheduled'):
            raise HTTPException(422, 'Selecciona Publicar ahora o Programar.')
        now = int(time.time())
        if mode == 'scheduled':
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', publish_at):
                raise HTTPException(422, 'Indica fecha y hora de Ciudad de México.')
            try: due = int(datetime.strptime(publish_at,'%Y-%m-%dT%H:%M').replace(tzinfo=ZONE).timestamp())
            except ValueError: raise HTTPException(422, 'La fecha no es válida.')

        else: due = now
        filename = PureWindowsPath(file.filename or '').name
        filename = Path(filename).name
        if not filename or len(filename)>180 or Path(filename).suffix.lower() not in ('.xlsx','.xlsm','.xls'):
            raise HTTPException(422, 'Selecciona un archivo Excel .xlsx, .xlsm o .xls.')
        content = await file.read(20*1024*1024+1)
        if not content or len(content)>20*1024*1024:
            raise HTTPException(413, 'El Excel debe pesar entre 1 byte y 20 MB.')
        if not request_key: request_key = str(uuid.uuid4())
        if not re.fullmatch(r'[A-Za-z0-9_-]{8,100}', request_key):
            raise HTTPException(422, 'Identificador de carga inválido.')
        # For immediate requests the timestamp varies between retries; omit it from the digest.
        digest = hashlib.sha256(content+json.dumps([filename,mode,publish_at if mode=='scheduled' else '']).encode()).hexdigest()
        def existing(c):
            row = c.execute('SELECT * FROM admin_excel_publications WHERE request_key=?',(request_key,)).fetchone()
            if row and (row['owner']!=admin['user_id'] or row['digest']!=digest):
                raise HTTPException(409, 'Esta carga ya se utilizó para otro archivo o programación.')
            return row
        with closing(self.db()) as c:
            row = existing(c)
            if row: return self.response(row)
        if mode=='scheduled' and not now+60 <= due <= now+366*86400:
            raise HTTPException(422, 'Programa al menos un minuto después y hasta un año adelante.')
        job = uuid.uuid4().hex
        folder = self.root/job
        folder.mkdir(mode=0o700)
        source = folder/filename
        try:
            source.write_bytes(content)
            result = await asyncio.to_thread(self.prepare, source, folder/'preview')
            with closing(self.db()) as c:
                c.execute('BEGIN IMMEDIATE')
                row = existing(c)
                if row:
                    shutil.rmtree(folder)
                    return self.response(row)
                if c.execute("SELECT count(*) FROM admin_excel_publications WHERE status='scheduled'").fetchone()[0]>=100:
                    raise HTTPException(409,'Hay 100 cargas pendientes; cancela alguna antes de añadir otra.')
                c.execute('INSERT INTO admin_excel_publications(id,owner,filename,due,created,status,result,digest,request_key) VALUES (?,?,?,?,?,?,?,?,?)',
                          (job,admin['user_id'],filename,due,now,'scheduled',json.dumps(result,ensure_ascii=False),digest,request_key))
                self.audit(c,admin['user_id'],'schedule_excel' if mode=='scheduled' else 'prepare_excel',job+' | '+filename)
                c.commit()
        except HTTPException:
            shutil.rmtree(folder,ignore_errors=True)
            raise
        except Exception:
            shutil.rmtree(folder,ignore_errors=True)
            logging.getLogger(__name__).exception('Excel validation failed')
            raise HTTPException(422,'No se pudo validar el Excel. Revisa sus hojas, formato y nombre (por ejemplo, Fut 111226.xlsx).')
        if mode=='now': await asyncio.to_thread(self.run_due)
        with closing(self.db()) as c:
            return self.response(c.execute('SELECT * FROM admin_excel_publications WHERE id=?',(job,)).fetchone())

    def prepare(self, source, output):
        # Validate real sheets first: the historical reader otherwise swallows sheet errors.
        if source.suffix.lower() in ('.xlsx','.xlsm'):
            with zipfile.ZipFile(source) as z:
                if len(z.infolist())>10000 or sum(i.file_size for i in z.infolist())>200*1024*1024:
                    raise ValueError('Excel demasiado grande al descomprimir')
        import pandas as pd
        from test_excel_reader_daily import SHEETS
        with pd.ExcelFile(source) as workbook:
            known = set(workbook.sheet_names) & set(SHEETS.values())
            if not known: raise ValueError('No hay hojas Hoja1–Hoja9')
            for name in known: workbook.parse(name)
        result = self.n['process_excel_to_json'](source,output)
        if not any(result.get('counts',{}).values()): raise ValueError('El Excel no contiene picks')
        date = result.get('date','')
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',date): raise ValueError('Fecha inválida')
        datetime.strptime(date,'%Y-%m-%d')
        return result

    def response(self, row):
        result = json.loads(row['result'])
        published = row['status']=='published'
        stamp=datetime.fromtimestamp(row['due'],ZONE).strftime('%Y%m%d_%H%M%S')+'_'+row['id'][:8]
        return {'latest_path':str(self.data/'latest.json') if published else None,
                'daily_path':str(self.data/'history'/('predictions_'+result['date']+'.json')) if published else None,
                'history':{'timestamp':stamp,'excel_file':str(self.data/'history/excel_uploads'/(stamp+'_'+row['filename'])),'json_snapshot':str(self.data/'history/json_snapshots'/(stamp+'.json'))} if published else None,
                'status':'ok' if published or row['status']=='scheduled' else 'error',
                'message':'Excel publicado correctamente.' if published else ('Excel guardado y programado.' if row['status']=='scheduled' else row['reason']),
                'source_file':row['filename'],'date':result['date'],'generated_at':result.get('generated_at'),
                'counts':result['counts'],'publication':self.public(row)}

    @staticmethod
    def atomic(path, content):
        path.parent.mkdir(parents=True,exist_ok=True)
        tmp = path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
        try:
            with open(tmp,'xb') as f:
                f.write(content); f.flush(); os.fsync(f.fileno())
            os.replace(tmp,path)
        finally: tmp.unlink(missing_ok=True)

    def publish(self, job, now=None):
        now = int(time.time()) if now is None else now
        with closing(self.db()) as c:
            c.execute('BEGIN IMMEDIATE')
            row = c.execute("SELECT * FROM admin_excel_publications WHERE id=? AND status='scheduled' AND due<=?",(job,now)).fetchone()
            if not row: return False
            first=c.execute("SELECT id FROM admin_excel_publications WHERE status='scheduled' AND due<=? ORDER BY due,created,id LIMIT 1",(now,)).fetchone()
            if first and first[0]!=job:return False
            latest = self.data/'latest.json'
            # If the process restarted between the atomic latest swap and SQL commit,
            # finish bookkeeping without republishing the same payload.
            already = False
            if latest.exists():
                try: already = json.loads(latest.read_text(encoding='utf-8')).get('_excel_publication_id')==job
                except (ValueError,OSError): pass
            owner = c.execute('SELECT role FROM users WHERE user_id=?',(row['owner'],)).fetchone()
            if not already and (not owner or owner['role'] not in ('superadmin','subadmin')):
                c.execute("UPDATE admin_excel_publications SET status='failed',reason=? WHERE id=?",('La cuenta ya no tiene permisos de administrador.',job))
                c.commit(); return False
            result = json.loads(row['result'])
            try:
                if not already:
                    payload = result['payload'] | {'_excel_publication_id':job}
                    data = json.dumps(payload,ensure_ascii=False,indent=2).encode()
                    folder = self.root/job
                    # Originals and snapshots are only copied into public history at publication time.
                    stamp = datetime.fromtimestamp(row['due'],ZONE).strftime('%Y%m%d_%H%M%S')+'_'+job[:8]
                    self.atomic(self.data/'history/excel_uploads'/(stamp+'_'+row['filename']),(folder/row['filename']).read_bytes())
                    self.atomic(self.data/'history/json_snapshots'/(stamp+'.json'),data)
                    self.atomic(self.data/'history'/('predictions_'+result['date']+'.json'),data)
                    self.atomic(latest,data)  # Commit point for readers: never partial JSON.
                c.execute("UPDATE admin_excel_publications SET status='published',published=?,reason='' WHERE id=?",(now,job))
                self.audit(c,row['owner'],'upload_excel',job+' | '+row['filename']+' | '+result['date'])
                c.commit()
                return True
            except Exception:
                logging.getLogger(__name__).exception('Excel publication %s failed',job)
                # Preserve pending state on disk/SQL errors so startup can recover it.
                c.rollback()
                raise

    def run_due(self, now=None):
        now = int(time.time()) if now is None else now
        with closing(self.db()) as c:
            ids=[r[0] for r in c.execute("SELECT id FROM admin_excel_publications WHERE status='scheduled' AND due<=? ORDER BY due,created,id LIMIT 100",(now,))]
        for job in ids:
            try: self.publish(job,now)
            except Exception: break  # Preserve chronology while storage is unavailable.

    def cancel(self, job, admin):
        with closing(self.db()) as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT * FROM admin_excel_publications WHERE id=?',(job,)).fetchone()
            if not row: raise HTTPException(404,'Programación no encontrada.')
            if row['status']!='scheduled': raise HTTPException(409,'Solo se puede cancelar una carga pendiente.')
            c.execute("UPDATE admin_excel_publications SET status='cancelled',reason='Cancelada por administrador' WHERE id=?",(job,))
            self.audit(c,admin['user_id'],'cancel_excel',job)
            c.commit()
        return {'status':'ok'}

    async def loop(self):
        while not self.stop.is_set():
            try: await asyncio.to_thread(self.run_due)
            except Exception: logging.getLogger(__name__).exception('Excel scheduler will retry')
            try: await asyncio.wait_for(self.stop.wait(),timeout=15)
            except asyncio.TimeoutError: pass

    async def start(self):
        self.initialize()
        await asyncio.to_thread(self.run_due)
        self.stop=asyncio.Event()
        self.task=asyncio.create_task(self.loop())

    async def shutdown(self):
        if self.task:
            self.stop.set()
            await self.task
            self.task=None


def install(app,native):
    service=Publications(native)
    app.state.excel_publications=service
    app.router.add_event_handler('startup',service.start)
    app.router.add_event_handler('shutdown',service.shutdown)
    auth=native['require_admin']
    @app.get('/admin/excel-publications')
    def listing(admin=Depends(auth)):
        return service.listing()
    @app.post('/admin/excel-publications')
    async def upload(file:UploadFile=File(...),mode:str=Form('now'),publish_at:str=Form(''),request_key:str=Form(''),admin=Depends(auth)):
        return await service.upload(file,admin,mode,publish_at,request_key)
    @app.post('/admin/excel-publications/{job}/cancel')
    def cancel(job:str,admin=Depends(auth)):
        return service.cancel(job,admin)
