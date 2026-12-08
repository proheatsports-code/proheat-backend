"""Integration tests with actual Community routes and an isolated SQLite database."""
import io
import sqlite3
import time
from pathlib import Path
import contextlib
import inspect
import os
import tempfile
import unittest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from PIL import Image
import community
import community_business

@contextlib.contextmanager
def env(tmp_path,monkeypatch):
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','true')
    monkeypatch.setenv('PROHEAT_COMMUNITY_BUSINESS_ENABLED','true')
    monkeypatch.setenv('PROHEAT_COMMUNITY_PAYMENTS_MODE','off')
    def db_connect():
        c=sqlite3.connect(tmp_path/'test.sqlite');c.row_factory=sqlite3.Row;return c
    with db_connect() as c:
        c.executescript('CREATE TABLE users(user_id TEXT PRIMARY KEY,name TEXT,role TEXT,membership_end TEXT,email TEXT);')
        c.executemany('INSERT INTO users VALUES (?,?,?,NULL,?)',[(u,u,role,u+'@example.com') for u,role in [('owner','user'),('buyer','user'),('other','user'),('admin','superadmin'),('mod','subadmin')]])
    def session(token):
        with db_connect() as c:r=c.execute('SELECT * FROM users WHERE user_id=?',(token,)).fetchone()
        if not r:raise HTTPException(401,'Inicia sesión.')
        return dict(r)
    def require(authorization:str=Header('')):return session(authorization.removeprefix('Bearer '))
    native={'db_connect':db_connect,'require_logged_user':require,'DATA_DIR':tmp_path/'data','STATIC_DIR':Path(__file__).resolve().parents[1]/'static',
            'DB_PATH':tmp_path/'test.sqlite','BASE_DIR':tmp_path,'get_session_user_by_token':session,'get_token_from_header':lambda x:x.removeprefix('Bearer '),
            'normalize_membership_status':lambda x:'inactive'}
    app=FastAPI();community.install_community(app,native)
    with TestClient(app) as client:
        with db_connect() as c:
            c.executemany('INSERT INTO community_profiles(user_id,display_name) VALUES (?,?)',[(u,u) for u in ['owner','buyer','other','admin','mod']])
            now=int(time.time())
            c.execute("INSERT INTO community_channels(id,owner_id,name,description,monthly_cents,created_at) VALUES (1,'owner','Canal prueba','',5000,?)",(now,))
            c.execute("INSERT INTO community_subscriptions(user_id,kind,starts_at,ends_at,source,reason,actor,created_at) VALUES ('owner','tipster',?,?,'test','fixture','admin',?)",(now-10,now+86400,now))
            pid=c.execute("INSERT INTO community_posts(user_id,content,sport,created_at) VALUES ('owner','contenido privado','football',?)",(now,)).lastrowid
            c.execute('INSERT INTO community_post_channels VALUES (?,1)',(pid,))
        yield client,db_connect,app

def call(e,method,path,user='buyer',**kwargs):return e[0].request(method,'/api/community/creator-payments'+path,headers={'Authorization':'Bearer '+user},**kwargs)
def config(e,**overrides):
    body={'enabled':True,'external_url':'https://www.paypal.com/pay/example','transfer_enabled':True,'bank':'Banco de prueba','beneficiary':'Persona ficticia','clabe':'032180000118359719','amount_cents':5000,'instructions':'Datos de prueba.'}
    body.update(overrides);return call(e,'PUT','/channels/1/settings','owner',json=body)
def start(e,method='external',user='buyer'):
    assert config(e).status_code==200
    r=call(e,'POST','/channels/1/requests',user,json={'method':method});assert r.status_code==200,r.text;return r.json()
def submit(e,rid):return call(e,'POST',f'/requests/{rid}/submit',json={'reference':'FOLIO-123'})
def decide(e,rid,user='owner',decision='approve'):return call(e,'POST',f'/requests/{rid}/review',user,json={'decision':decision,'reason':'Fondos verificados' if decision=='approve' else 'No se recibieron fondos'})
def upload(e,rid,user='buyer'):
    b=io.BytesIO();Image.new('RGB',(8,8),'white').save(b,format='PNG')
    return call(e,'PUT',f'/requests/{rid}/proof',user,content=b.getvalue())

def test_external_pending_does_not_unlock_and_approval_once(env):
    r=start(env);rid=r['id'];assert r['status']=='draft' and r['payment_url'].startswith('https:')
    assert submit(env,rid).status_code==200
    assert env[0].get('/api/community/business/channels/1/posts',headers={'Authorization':'Bearer buyer'}).status_code==403
    assert decide(env,rid,'other').status_code==403
    assert decide(env,rid,'mod').status_code==403
    assert decide(env,rid).status_code==200
    assert env[0].get('/api/community/business/channels/1/posts',headers={'Authorization':'Bearer buyer'}).status_code==200
    assert decide(env,rid).status_code==409
    with env[1]() as c:
        assert c.execute("SELECT count(*) FROM community_subscriptions WHERE source='creator_manual'").fetchone()[0]==1
        s=c.execute("SELECT * FROM community_subscriptions WHERE source='creator_manual'").fetchone();assert s['ends_at']-s['starts_at']==30*86400

def test_transfer_proof_privacy_and_rejection(env):
    r=start(env,'transfer');rid=r['id'];assert r['bank_details']['clabe']=='032180000118359719'
    offer=call(env,'GET','/channels/1/offer').json();assert 'clabe' not in str(offer) and 'beneficiary' not in str(offer)
    assert call(env,'GET','/channels/1/settings').status_code==403
    assert submit(env,rid).status_code==422
    assert upload(env,rid,'other').status_code in (404,409)
    assert upload(env,rid).status_code==200
    assert call(env,'GET',f'/requests/{rid}/proof','other').status_code==404
    assert call(env,'GET',f'/requests/{rid}/proof','mod').status_code==404
    proof=call(env,'GET',f'/requests/{rid}/proof','owner');assert proof.status_code==200 and proof.headers['cache-control']=='no-store'
    assert call(env,'GET',f'/requests/{rid}/proof','admin').status_code==200
    assert submit(env,rid).status_code==200
    assert decide(env,rid,decision='reject').status_code==200
    with env[1]() as c:assert not c.execute("SELECT 1 FROM community_subscriptions WHERE user_id='buyer'").fetchone()

def test_renewal_snapshot_duplicate_and_cancel(env):
    r=start(env);rid=r['id'];assert call(env,'POST','/channels/1/requests',json={'method':'external'}).json()['id']==rid
    assert call(env,'POST','/channels/1/requests',json={'method':'transfer'}).status_code==409
    assert config(env,amount_cents=7000).status_code==200
    assert submit(env,rid).status_code==200;assert decide(env,rid).status_code==200
    with env[1]() as c:
        old=c.execute("SELECT ends_at FROM community_subscriptions WHERE user_id='buyer'").fetchone()[0]
        assert c.execute('SELECT amount_cents FROM community_creator_payment_requests WHERE id=?',(rid,)).fetchone()[0]==5000
    r2=start(env);assert submit(env,r2['id']).status_code==200;assert decide(env,r2['id']).status_code==200
    with env[1]() as c:assert c.execute("SELECT MAX(ends_at) FROM community_subscriptions WHERE user_id='buyer'").fetchone()[0]==old+30*86400
    r3=start(env);assert call(env,'POST',f"/requests/{r3['id']}/cancel",json={}).status_code==200
    assert decide(env,r3['id']).status_code==409

def test_unsafe_links(env,url):assert config(env,external_url=url).status_code==422

def test_flags_suspension_and_expired_channel(env,monkeypatch):
    r=start(env);assert submit(env,r['id']).status_code==200
    with env[1]() as c:c.execute("UPDATE community_subscriptions SET revoked=1 WHERE user_id='owner'")
    assert decide(env,r['id']).status_code==409
    assert call(env,'POST','/channels/1/requests',json={'method':'external'}).status_code==409
    monkeypatch.setenv('PROHEAT_COMMUNITY_BUSINESS_ENABLED','false');assert call(env,'GET','/requests').status_code==404

def test_bad_proof_clabe_anonymous_and_list_isolation(env):
    assert env[0].get('/api/community/creator-payments/requests').status_code==401
    assert config(env,clabe='123456789012345678').status_code==422
    r=start(env,'transfer');rid=r['id']
    assert call(env,'PUT',f'/requests/{rid}/proof',content=b'<html>bad</html>').status_code==422
    assert call(env,'PUT',f'/requests/{rid}/proof',content=b'x'*(6*1024*1024+1)).status_code==413
    assert call(env,'GET','/requests','other').json()['items']==[]
    assert call(env,'GET','/requests?cid=1','other').status_code==403
    with env[1]() as c:
        c.execute("INSERT INTO community_user_state VALUES ('buyer',1)")
    assert upload(env,rid).status_code==403

def test_admin_can_review_and_audit_without_bank_data(env):
    r=start(env);assert submit(env,r['id']).status_code==200;assert decide(env,r['id'],'admin').status_code==200
    with env[1]() as c:
        audits=[dict(r) for r in c.execute('SELECT * FROM community_audit')]
        assert any(r['action']=='creator_payment_approved' for r in audits)
        assert '032180000118359719' not in str(audits)

def test_concurrent_approval_and_expiry(env):
    from concurrent.futures import ThreadPoolExecutor
    r=start(env);assert submit(env,r['id']).status_code==200
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=list(pool.map(lambda _:decide(env,r['id']).status_code,range(2)))
    assert sorted(codes)==[200,409]
    with env[1]() as c:
        assert c.execute("SELECT count(*) FROM community_subscriptions WHERE user_id='buyer'").fetchone()[0]==1
        c.execute("UPDATE community_subscriptions SET starts_at=1,ends_at=2 WHERE user_id='buyer'")
    assert env[0].get('/api/community/business/channels/1/posts',headers={'Authorization':'Bearer buyer'}).status_code==403

class Environment:
    def __init__(self):self.before={}
    def setenv(self,key,value):
        if key not in self.before:self.before[key]=os.environ.get(key)
        os.environ[key]=value
    def restore(self):
        for key,value in self.before.items():
            if value is None:os.environ.pop(key,None)
            else:os.environ[key]=value

def load_tests(loader,tests,pattern):
    suite=unittest.TestSuite()
    for name,fn in list(globals().items()):
        if not name.startswith('test_') or not callable(fn):continue
        urls=['javascript:alert(1)','http://paypal.com/pay','https://u:p@example.com/x','https://127.0.0.1/x','https://localhost/x','https://example.com:8443/x','https://evil.local/x'] if name=='test_unsafe_links' else [None]
        for url in urls:
            def execute(fn=fn,url=url):
                patch=Environment()
                try:
                    with tempfile.TemporaryDirectory() as tmp:
                        with env(Path(tmp),patch) as e:
                            args={'env':e}
                            if 'monkeypatch' in inspect.signature(fn).parameters:args['monkeypatch']=patch
                            if url is not None:args['url']=url
                            fn(**args)
                finally:patch.restore()
            suite.addTest(unittest.FunctionTestCase(execute,description=name+(' '+url if url else '')))
    return suite

if __name__=='__main__':unittest.main()
