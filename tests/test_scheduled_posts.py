import io
import inspect
import tempfile
import time
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from PIL import Image
from test_creator_payments import env,Environment

def call(e,method,path='',user='owner',**kwargs):
    return e[0].request(method,'/api/community/scheduled-posts'+path,headers={'Authorization':'Bearer '+user},**kwargs)
def body(**overrides):
    p={'post':{'content':'Texto programado','sport':'football'},'scheduled_at':int(time.time())+120}
    p.update(overrides);return p
def create(e,p=None):
    r=call(e,'POST',json=p or body());assert r.status_code==200,r.text;return r.json()
def worker(e):return e[2].state.community_scheduler
def count(e):
    with e[1]() as c:return c.execute('SELECT count(*) FROM community_posts').fetchone()[0]

def test_public_timing_and_durable_restart(env):
    r=create(env);before=count(env);assert worker(env).publish_due(r['scheduled_at']-1)==0;assert count(env)==before
    assert call(env,'GET',user='buyer').json()['items']==[]
    from community_scheduling import Scheduler
    restarted=Scheduler(worker(env).ctx)
    assert restarted.publish_due(r['scheduled_at'])==1
    assert restarted.publish_due(r['scheduled_at']+100)==0;assert count(env)==before+1
    job=call(env,'GET').json()['items'][0];assert job['status']=='published'
    with env[1]() as c:
        post=c.execute('SELECT * FROM community_posts WHERE id=?',(job['post_id'],)).fetchone()
        assert post['created_at']==r['scheduled_at'] and post['content']=='Texto programado'

def test_edit_cancel_and_ownership(env):
    r=create(env);p=body(post={'content':'Editado','sport':'basketball'},scheduled_at=r['scheduled_at']+100)
    assert call(env,'PUT','/'+str(r['id']),user='buyer',json=p).status_code==404
    assert call(env,'POST',f"/{r['id']}/cancel",user='admin',json={}).status_code==404
    assert call(env,'PUT','/'+str(r['id']),json=p).status_code==200
    assert call(env,'POST',f"/{r['id']}/cancel",json={}).status_code==200
    assert worker(env).publish_due(p['scheduled_at']+1)==0
    assert call(env,'PUT','/'+str(r['id']),json=p).status_code==409
    assert env[0].get('/api/community/scheduled-posts').status_code==401

def test_channel_expires_then_reprogram(env):
    r=create(env,body(post={'content':'Privado programado','sport':'football','channel_id':1}))
    with env[1]() as c:c.execute("UPDATE community_subscriptions SET revoked=1 WHERE user_id='owner'")
    before=count(env);assert worker(env).publish_due(r['scheduled_at'])==0;assert count(env)==before
    item=call(env,'GET').json()['items'][0];assert item['status']=='blocked' and 'tipster' in item['reason']
    with env[1]() as c:c.execute("UPDATE community_subscriptions SET revoked=0 WHERE user_id='owner'")
    assert worker(env).publish_due(r['scheduled_at'])==0 # explicit reschedule required
    p=body(post=r['post']);assert call(env,'PUT',f"/{r['id']}",json=p).status_code==200
    assert worker(env).publish_due(p['scheduled_at'])==1
    with env[1]() as c:pid=c.execute('SELECT post_id FROM community_scheduled_posts WHERE id=?',(r['id'],)).fetchone()[0]
    assert env[0].get('/api/community/posts/'+str(pid),headers={'Authorization':'Bearer buyer'}).status_code==404

def test_suspension_and_feature_flag(env,monkeypatch):
    r=create(env);before=count(env)
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','false');assert worker(env).publish_due(r['scheduled_at'])==0
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','true')
    with env[1]() as c:c.execute("INSERT INTO community_user_state VALUES ('owner',1)")
    assert worker(env).publish_due(r['scheduled_at'])==0;assert count(env)==before
    assert call(env,'GET').status_code==403
    with env[1]() as c:assert c.execute('SELECT reason FROM community_scheduled_posts').fetchone()[0]=='Acceso a Comunidad suspendido.'

def test_pick_schedule_cutoff_and_published_timestamp(env):
    due=int(time.time())+120
    pick={'event':'Partido prueba','market':'Goles','selection':'+1.5','odds':1.5,'units':1,'event_at':due}
    p=body(post={'content':'Pick','sport':'football','pick':pick},scheduled_at=due)
    assert call(env,'POST',json=p).status_code==422
    pick['event_at']=due+300;r=create(env,p)
    assert worker(env).publish_due(due)==1
    with env[1]() as c:assert c.execute('SELECT published_at FROM community_picks').fetchone()[0]==due
    pick['event_at']=due+400;r2=create(env,p)
    assert worker(env).publish_due(due+401)==0
    assert call(env,'GET').json()['items'][0]['status']=='blocked'

def test_attachment_reservation_privacy_and_release(env):
    b=io.BytesIO();Image.new('RGB',(4,4),'white').save(b,format='PNG')
    up=env[0].post('/api/community/media',headers={'Authorization':'Bearer owner'},data={'purpose':'post'},files={'file':('x.png',b.getvalue(),'image/png')});assert up.status_code==200,up.text
    mid=up.json()['id'];p=body(post={'content':'Con imagen','sport':'football','media_id':mid})
    r=create(env,p)
    assert call(env,'POST',json=p).status_code==400
    h={'Authorization':'Bearer owner'}
    assert env[0].delete('/api/community/media/'+mid,headers=h).status_code==409
    assert env[0].post('/api/community/posts',headers=h,json=p['post']).status_code==400
    assert env[0].get('/api/community/media/'+mid,headers={'Authorization':'Bearer buyer'}).status_code==404
    assert call(env,'POST',f"/{r['id']}/cancel",json={}).status_code==200
    assert env[0].post('/api/community/posts',headers=h,json=p['post']).status_code==200

def test_video_and_private_destination_validation(env):
    media=worker(env).ctx['media_dir'];(media/'fixture.mp4').write_bytes(b'video fixture')
    with env[1]() as c:c.execute("INSERT INTO community_media VALUES ('video1','owner','post','video/mp4',13,'fixture.mp4',1)")
    p=body(post={'content':'Video privado','sport':'football','media_id':'video1','channel_id':1})
    assert call(env,'POST',user='buyer',json=p).status_code in (400,403)
    r=create(env,p);assert worker(env).publish_due(r['scheduled_at'])==1
    with env[1]() as c:
        pid=c.execute('SELECT post_id FROM community_scheduled_posts').fetchone()[0]
        assert c.execute('SELECT channel_id FROM community_post_channels WHERE post_id=?',(pid,)).fetchone()[0]==1

def test_two_workers_publish_once(env):
    r=create(env);before=count(env)
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:worker(env).publish_due(r['scheduled_at']),range(2)))
    assert sum(results)==1 and count(env)==before+1

def test_failed_publication_rolls_back(env,monkeypatch):
    r=create(env);service=worker(env);original=service.ctx['persist_post'];before=count(env)
    def fail(*args):original(*args);raise RuntimeError('Simulated database interruption')
    service.ctx['persist_post']=fail
    try:
        with unittest.TestCase().assertLogs('community_scheduling',level='ERROR'):assert service.publish_due(r['scheduled_at'])==0
    finally:service.ctx['persist_post']=original
    assert count(env)==before
    assert call(env,'GET').json()['items'][0]['status']=='blocked'

def test_input_dates_and_limits(env):
    for p in [body(scheduled_at=int(time.time())-1),body(scheduled_at=int(time.time())+400*86400),body(post={'content':'','sport':'football'}),body(post={'content':'x','sport':'invalid'}),body(scheduled_at='2099-01-01')]:assert call(env,'POST',json=p).status_code==422
    with env[1]() as c:
        c.executemany("INSERT INTO community_scheduled_posts(user_id,payload,scheduled_at,created_at,updated_at) VALUES ('owner','{}',9999999999,1,1)",[()]*100)
    assert call(env,'POST',json=body()).status_code==409
    r=call(env,'GET').json();assert len(r['items'])==30 and r['next']

def test_background_worker_without_browser_request(env):
    import threading
    r=create(env);done=threading.Event();service=worker(env);original=service.ctx['persist_post']
    def mark(*args):
        pid=original(*args);done.set();return pid
    service.ctx['persist_post']=mark
    try:
        with env[1]() as c:c.execute('UPDATE community_scheduled_posts SET scheduled_at=? WHERE id=?',(int(time.time())-1,r['id']))
        assert done.wait(20),'El trabajador no publicó sin peticiones del navegador.'
        with env[1]() as c:
            c.execute('BEGIN IMMEDIATE')
            assert c.execute('SELECT status FROM community_scheduled_posts WHERE id=?',(r['id'],)).fetchone()[0]=='published'
    finally:service.ctx['persist_post']=original

def load_tests(loader,tests,pattern):
    suite=unittest.TestSuite()
    for name,fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            def run(fn=fn):
                patch=Environment()
                try:
                    with tempfile.TemporaryDirectory() as temp:
                        with env(Path(temp),patch) as e:
                            args={'env':e}
                            if 'monkeypatch' in inspect.signature(fn).parameters:args['monkeypatch']=patch
                            fn(**args)
                finally:patch.restore()
            suite.addTest(unittest.FunctionTestCase(run,description=name))
    return suite
if __name__=='__main__':unittest.main()
