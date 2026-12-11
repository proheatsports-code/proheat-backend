import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import io
import json
from pathlib import Path
import sqlite3
import time
import pandas as pd
import pytest
from fastapi import FastAPI, Header, HTTPException, UploadFile
from fastapi.testclient import TestClient
from excel_publications import Publications, ZONE, install
from test_excel_reader_daily import process_excel_to_json, SHEETS

@pytest.fixture
def env(tmp_path):
    data=tmp_path/'data';data.mkdir();db=tmp_path/'app.db'
    with sqlite3.connect(db) as c:
        c.executescript("CREATE TABLE users(user_id TEXT PRIMARY KEY,role TEXT); INSERT INTO users VALUES('admin','superadmin'); CREATE TABLE admin_logs(admin_user_id TEXT,action TEXT,details TEXT,created_at TEXT);")
    def auth(authorization:str=Header('')):
        if authorization=='Bearer admin':return {'user_id':'admin'}
        raise HTTPException(403 if authorization else 401,'Sin acceso')
    native={'DATA_DIR':data,'DB_PATH':db,'require_admin':auth,'process_excel_to_json':process_excel_to_json}
    app=FastAPI();install(app,native)
    with TestClient(app) as client:yield client,app.state.excel_publications,native

def excel():
    b=io.BytesIO()
    with pd.ExcelWriter(b,engine='openpyxl') as writer:
        for name in SHEETS.values():pd.DataFrame([{'Hora':'12:00','Partido':'Equipo A–Equipo B','Pick':'DC 1X'}]).to_excel(writer,sheet_name=name,index=False)
    return b.getvalue()

def upload(env,mode='scheduled',key='fixture_key_123',content=None):
    due=int(time.time())+300
    local=datetime.fromtimestamp(due,ZONE).strftime('%Y-%m-%dT%H:%M')
    response=env[0].post('/admin/excel-publications',headers={'Authorization':'Bearer admin'},data={'mode':mode,'publish_at':local,'request_key':key},files={'file':('Fut 111226.xlsx',excel() if content is None else content)})
    return response

def test_schedule_validates_without_publication_then_recovers_on_restart(env):
    client,service,native=env
    latest=service.data/'latest.json';latest.write_text('{"old":true}')
    r=upload(env);assert r.status_code==200,r.text;p=r.json()['publication'];assert p['status']=='scheduled'
    assert latest.read_text()=='{"old":true}'
    assert not (service.data/'history').exists()
    restarted=Publications(native);restarted.initialize();restarted.run_due(p['due']-1)
    assert latest.read_text()=='{"old":true}'
    restarted.run_due(p['due'])
    payload=json.loads(latest.read_text());assert payload['_excel_publication_id']==p['id'];assert payload['public'][0]['partido']=='Equipo A–Equipo B'
    assert len(list((service.data/'history/excel_uploads').glob('*')))==1
    assert restarted.listing()['items'][0]['status']=='published'

def test_immediate_and_idempotency(env):
    r=upload(env,'now');assert r.status_code==200,r.text;assert r.json()['publication']['status']=='published'
    payload=(env[1].data/'latest.json').read_bytes()
    # Use the same bytes because XLSX generation timestamps may differ.
    job=r.json()['publication'];content=(env[1].root/job['id']/job['filename']).read_bytes()
    retry=upload(env,'now',content=content);assert retry.status_code==200;assert retry.json()['publication']['id']==job['id']
    assert (env[1].data/'latest.json').read_bytes()==payload
    conflict=upload(env,'now',content=b'different');assert conflict.status_code==409

def test_cancel_and_role_revocation(env):
    job=upload(env).json()['publication']
    r=env[0].post('/admin/excel-publications/'+job['id']+'/cancel',headers={'Authorization':'Bearer admin'});assert r.status_code==200
    env[1].run_due(job['due']);assert not (env[1].data/'latest.json').exists()
    job=upload(env,key='next_job_key_456').json()['publication']
    with sqlite3.connect(env[2]['DB_PATH']) as c:c.execute("UPDATE users SET role='user'")
    env[1].run_due(job['due']);assert not (env[1].data/'latest.json').exists()
    assert env[1].listing()['items'][0]['status'] in ('failed','cancelled')
    assert any(p['id']==job['id'] and p['status']=='failed' for p in env[1].listing()['items'])

def test_authorization_validation_and_private_queue(env):
    client,service,_=env
    for headers,code in [({},401),({'Authorization':'Bearer user'},403)]:
        assert client.get('/admin/excel-publications',headers=headers).status_code==code
        assert client.post('/admin/excel-publications',headers=headers,files={'file':('x.xlsx',b'x')}).status_code==code
        assert client.post('/admin/excel-publications/missing/cancel',headers=headers).status_code==code
    assert upload(env,content=b'not an excel').status_code==422
    assert not (service.data/'latest.json').exists()
    assert not list(service.root.iterdir())
    for value in ['2020-01-01T12:00','bad','2035-01-01T12:00']:
        r=client.post('/admin/excel-publications',headers={'Authorization':'Bearer admin'},data={'mode':'scheduled','publish_at':value},files={'file':('Fut 111226.xlsx',excel())});assert r.status_code==422
    assert client.get('/scheduled_excel').status_code==404

def test_concurrent_workers_do_not_duplicate_publication(env):
    job=upload(env).json()['publication']
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _:env[1].run_due(job['due']),range(2)))
    with sqlite3.connect(env[2]['DB_PATH']) as c:assert c.execute("SELECT count(*) FROM admin_logs WHERE action='upload_excel'").fetchone()[0]==1

def test_recover_after_latest_swapped_before_commit(env,monkeypatch):
    job=upload(env).json()['publication'];service=env[1];audit=service.audit
    def fail(*args):raise OSError('Simulated interruption after atomic publication')
    monkeypatch.setattr(service,'audit',fail)
    with pytest.raises(OSError):service.publish(job['id'],job['due'])
    assert json.loads((service.data/'latest.json').read_text())['_excel_publication_id']==job['id']
    assert service.listing()['items'][0]['status']=='scheduled'
    snapshot=(service.data/'latest.json').read_bytes()
    monkeypatch.setattr(service,'audit',audit)
    service.run_due(job['due']+1)
    assert service.listing()['items'][0]['status']=='published'
    assert (service.data/'latest.json').read_bytes()==snapshot
    assert len(list((service.data/'history/json_snapshots').glob('*')))==1

def test_dates_use_mexico_city_not_server_timezone(env):
    job=upload(env).json()['publication']
    assert job['timezone']=='America/Mexico_City'
    assert datetime.fromtimestamp(job['due'],ZONE).utcoffset().total_seconds()==-21600
    assert datetime.fromtimestamp(job['due'],ZONE).strftime('%Y-%m-%dT%H:%M')==datetime.fromtimestamp(int(time.time())+300,ZONE).strftime('%Y-%m-%dT%H:%M')
