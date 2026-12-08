import io,inspect,tempfile,time,unittest
from pathlib import Path
from PIL import Image
from test_creator_payments import env,Environment,start,config

def change(e,action,uid='buyer',user='admin',reason='Revisión de prueba',**extra):
    return e[0].put(f'/api/community/admin/users/{uid}/access',headers={'Authorization':'Bearer '+user},json={'action':action,'reason':reason,**extra})
def read(e,path='/me',user='buyer'):
    return e[0].get('/api/community'+path,headers={'Authorization':'Bearer '+user})
def publish(e,user='owner',**kwargs):
    return e[0].post('/api/community/posts',headers={'Authorization':'Bearer '+user},json={'content':'Texto de prueba','sport':'football',**kwargs})
def schedule(e,user='buyer'):
    return e[0].post('/api/community/scheduled-posts',headers={'Authorization':'Bearer '+user},json={'post':{'content':'Texto futuro','sport':'football'},'scheduled_at':int(time.time())+300})
def proof_image():
    image=io.BytesIO();Image.new('RGB',(4,4),'green').save(image,'PNG');return image.getvalue()

def test_four_actions_restore_and_durable_access_same_token(env):
    for action,value in [('mute','muted'),('suspend','suspended'),('remove','removed'),('approve','approved')]:
        r=change(env,action,confirmation='buyer' if action=='remove' else '');assert r.status_code==200,r.text;assert r.json()['access_state']==value
        r=read(env)
        assert r.status_code==(200 if value in {'approved','muted'} else 403),r.text
        row=read(env,'/admin/users?q=buyer','admin').json()['items'][0];assert row['access_state']==value
    assert publish(env,'buyer').status_code==200
    audit=read(env,'/admin/audit','admin').json()['items'];assert [x['action'] for x in audit[:4]]==['user_approved','user_removed','suspend','user_muted']

def test_mute_blocks_content_but_allows_read_react_save_and_cancel(env):
    post=publish(env).json()['id'];job=schedule(env).json()['id'];assert change(env,'mute').status_code==200
    assert read(env).json()['access_state']=='muted'
    assert read(env,'/posts').status_code==200;assert read(env,'/posts').json()['access_state']=='muted'
    assert publish(env,'buyer').status_code==403
    r=env[0].post(f'/api/community/posts/{post}/comments',headers={'Authorization':'Bearer buyer'},json={'content':'Intento'});assert r.status_code==403
    assert schedule(env).status_code==403
    r=env[0].post('/api/community/media',headers={'Authorization':'Bearer buyer'},data={'purpose':'post'},files={'file':('pic.png',proof_image(),'image/png')});assert r.status_code==403
    for action in ['like','save']:
        assert env[0].put(f'/api/community/posts/{post}/{action}',headers={'Authorization':'Bearer buyer'},json={'active':True}).status_code==200
    assert env[0].post(f'/api/community/scheduled-posts/{job}/cancel',headers={'Authorization':'Bearer buyer'}).status_code==200

def test_scheduled_jobs_paused_and_approval_does_not_auto_publish(env):
    job=schedule(env).json();assert change(env,'mute').status_code==200
    assert env[2].state.community_scheduler.publish_due(job['scheduled_at'])==0
    with env[1]() as c:assert c.execute('SELECT status FROM community_scheduled_posts WHERE id=?',(job['id'],)).fetchone()[0]=='blocked'
    assert change(env,'approve').status_code==200
    assert env[2].state.community_scheduler.publish_due(job['scheduled_at']+1)==0
    assert read(env,'/scheduled-posts').json()['items'][0]['status']=='blocked'

def test_remove_hides_profile_posts_shared_media_and_preserves_native_identity(env):
    r=env[0].post('/api/community/media',headers={'Authorization':'Bearer buyer'},data={'purpose':'post'},files={'file':('pic.png',proof_image(),'image/png')});mid=r.json()['id'];pid=publish(env,'buyer',media_id=mid).json()['id']
    with env[1]() as c:before=[tuple(r) for r in c.execute('SELECT * FROM users ORDER BY user_id')]
    assert change(env,'remove',confirmation='buyer').status_code==200
    assert read(env).status_code==403;assert read(env,'/profiles/buyer','other').status_code==404
    assert 'buyer' not in [r['user_id'] for r in read(env,'/people','other').json()]
    assert pid not in [r['id'] for r in read(env,'/posts','other').json()['items']]
    for path in [f'/api/community/shared/posts/{pid}',f'/api/community/shared/posts/{pid}/media',f'/api/community/shared/posts/{pid}/preview.jpg']:
        assert env[0].get(path).status_code==404
    assert read(env,'/media/'+mid).status_code==403
    with env[1]() as c:
        assert [tuple(r) for r in c.execute('SELECT * FROM users ORDER BY user_id')]==before
        assert c.execute('SELECT deleted FROM community_posts WHERE id=?',(pid,)).fetchone()[0]==0
    assert change(env,'approve').status_code==200
    assert read(env,'/profiles/buyer','other').status_code==200
    assert env[0].get(f'/api/community/shared/posts/{pid}/media').status_code==200

def test_only_principal_can_use_new_actions_and_staff_protected(env):
    for user in ['buyer','owner','mod']:
        assert change(env,'suspend',user=user,uid='other').status_code==403
    assert env[0].put('/api/community/admin/users/buyer/access',json={'action':'approve','reason':'test'}).status_code==401
    for uid in ['admin','mod']:
        assert change(env,'remove',uid=uid,confirmation=uid).status_code==400
    assert change(env,'mute',uid='nonexistent').status_code==404

def test_validation_and_confirmation_do_not_mutate(env):
    assert change(env,'remove').status_code==422
    assert change(env,'remove',confirmation='wrong').status_code==422
    for action in ['bad','erase-account']:
        assert change(env,action).status_code==422
    for reason in ['  ','ab','x'*501]:assert change(env,'mute',reason=reason).status_code==422
    assert change(env,'mute',unexpected='bad').status_code==422
    assert read(env).json()['access_state']=='approved'
    assert read(env,'/admin/audit','admin').json()['total']==0

def test_existing_suspend_route_cannot_bypass_removed_or_muted(env):
    assert change(env,'remove',confirmation='buyer').status_code==200
    path='/api/community/admin/users/buyer/suspended'
    for user in ['admin','mod']:
        assert env[0].put(path,headers={'Authorization':'Bearer '+user},json={'active':False,'reason':'Intento legado'}).status_code==409
    assert read(env).status_code==403
    assert change(env,'approve').status_code==200
    for active,expected in [(True,'suspended'),(False,'approved')]:
        assert env[0].put(path,headers={'Authorization':'Bearer mod'},json={'active':active,'reason':'Moderación existente'}).status_code==200
        assert read(env,'/admin/users?q=buyer','admin').json()['items'][0]['access_state']==expected
    assert change(env,'mute').status_code==200
    assert env[0].put(path,headers={'Authorization':'Bearer admin'},json={'active':False,'reason':'Intento legado'}).status_code==409

def test_payment_records_and_entitlements_unchanged_by_remove_approve(env):
    assert config(env).status_code==200;r=start(env);rid=r['id']
    with env[1]() as c:
        requests=[tuple(r) for r in c.execute('SELECT * FROM community_creator_payment_requests')]
        subs=[tuple(r) for r in c.execute('SELECT * FROM community_subscriptions')]
    assert change(env,'remove',confirmation='buyer').status_code==200
    assert change(env,'approve').status_code==200
    with env[1]() as c:
        assert [tuple(r) for r in c.execute('SELECT * FROM community_creator_payment_requests')]==requests
        assert [tuple(r) for r in c.execute('SELECT * FROM community_subscriptions')]==subs
    assert read(env,'/business/channels/1/posts').status_code==403

def test_user_listing_filters_includes_registered_without_profile_and_email_privacy(env):
    with env[1]() as c:c.execute("INSERT INTO users VALUES ('new','Nueva cuenta','user',NULL,'new@example.com')")
    r=read(env,'/admin/users?q=new@example.com','admin');assert r.status_code==200,r.text;assert r.json()['items'][0]['user_id']=='new'
    assert change(env,'approve',uid='new').status_code==200
    assert read(env,'/admin/users?q=new@example.com','mod').json()['total']==0
    assert all('email' not in r for r in read(env,'/admin/users','mod').json()['items'])
    assert change(env,'mute',uid='buyer').status_code==200;assert change(env,'suspend',uid='other').status_code==200
    assert read(env,'/admin/users?state=muted','admin').json()['items'][0]['user_id']=='buyer'
    assert read(env,'/admin/users?state=suspended','admin').json()['items'][0]['user_id']=='other'
    assert read(env,'/admin/users?state=bad','admin').status_code==422
    assert read(env,"/admin/users?q=%27%20OR%201=1--",'admin').json()['total']==0

def test_feature_flag_and_other_users_unaffected(env,monkeypatch):
    assert change(env,'suspend').status_code==200
    assert read(env,user='other').status_code==200;assert publish(env,'other').status_code==200
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','false');assert change(env,'approve').status_code==404

def load_tests(loader,tests,pattern):
    suite=unittest.TestSuite()
    for name,fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            def run(fn=fn):
                patcher=Environment()
                try:
                    with tempfile.TemporaryDirectory() as temp:
                        with env(Path(temp),patcher) as e:
                            args={'env':e}
                            if 'monkeypatch' in inspect.signature(fn).parameters:args['monkeypatch']=patcher
                            fn(**args)
                finally:patcher.restore()
            suite.addTest(unittest.FunctionTestCase(run,description=name))
    return suite
if __name__=='__main__':unittest.main()
