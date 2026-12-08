import io,inspect,tempfile,time,unittest
from pathlib import Path
from PIL import Image
from test_creator_payments import env,Environment

def publish(e,user='admin',content='Aviso oficial',**more):
    r=e[0].post('/api/community/posts',headers={'Authorization':'Bearer '+user},json={'content':content,'sport':'football',**more});assert r.status_code==200,r.text;return r.json()['id']
def history(e,user,count):
    # Seed older published history without violating the real composer rate limit.
    rows=[]
    with e[1]() as c:
        for i in range(count):
            rows.append(c.execute('INSERT INTO community_posts(user_id,content,sport,created_at) VALUES (?,?,?,?)',(user,f'Historial {i}','football',int(time.time())-500+i)).lastrowid)
    return rows
def official(e,user='buyer',query=''):
    return e[0].get('/api/community/official-posts'+query,headers={'Authorization':'Bearer '+user})
def feed(e,user='buyer',query=''):
    return e[0].get('/api/community/posts'+query,headers={'Authorization':'Bearer '+user})
def ids(r):assert r.status_code==200,r.text;return [p['id'] for p in r.json()['items']]

def test_admin_visible_without_follow_to_all_accounts_and_filters(env):
    admin=publish(env);ordinary=publish(env,'owner','Texto de aficionado');moderator=publish(env,'mod','Texto del moderador')
    for viewer in ['buyer','other','owner','admin','mod']:
        assert ids(official(env,viewer))==[admin]
        assert not feed(env,viewer,'?mode=following').json()['items']
        p=official(env,viewer).json()['items'][0];assert p['is_official'] and not p['channel_id']
    # Sport and following filters on the ordinary wall cannot filter the independent official board.
    assert ids(feed(env,query='?sport=basketball&exclude_official=true'))==[]
    assert ids(official(env))==[admin]
    assert set(ids(feed(env,query='?exclude_official=true')))=={ordinary,moderator}
    # Normal API clients retain backwards compatible wall results unless they opt out.
    assert admin in ids(feed(env))

def test_official_pagination_does_not_duplicate_or_skip(env):
    expected=history(env,'admin',8)[::-1]
    seen=[];before=None
    while True:
        r=official(env,query='?limit=3'+('&before='+str(before) if before else ''));seen+=ids(r);before=r.json()['next']
        if before is None:break
    assert seen==expected and len(seen)==len(set(seen))
    assert official(env,query='?limit=0').status_code==422;assert official(env,query='?limit=13').status_code==422
    assert official(env,query='?before=0').status_code==422

def test_private_moderated_deleted_suspended_and_blocks_remain_protected(env):
    public=publish(env);private=publish(env,content='SECRETO PRIVADO');hidden=publish(env);deleted=publish(env)
    with env[1]() as c:
        c.execute('INSERT INTO community_post_channels VALUES (?,1)',(private,));c.execute('UPDATE community_posts SET hidden=1 WHERE id=?',(hidden,));c.execute('UPDATE community_posts SET deleted=1 WHERE id=?',(deleted,))
    r=official(env);assert ids(r)==[public];assert 'SECRETO PRIVADO' not in r.text
    with env[1]() as c:c.execute("INSERT INTO community_user_state VALUES ('admin',1)")
    assert ids(official(env))==[]
    with env[1]() as c:c.execute("DELETE FROM community_user_state WHERE user_id='admin'");c.execute("INSERT INTO community_blocks VALUES ('buyer','admin')")
    assert ids(official(env))==[];assert ids(official(env,'other'))==[public]

def test_scheduled_admin_not_visible_until_published(env):
    due=int(time.time())+300
    r=env[0].post('/api/community/scheduled-posts',headers={'Authorization':'Bearer admin'},json={'post':{'content':'Aviso programado','sport':'football'},'scheduled_at':due});assert r.status_code==200,r.text
    assert ids(official(env))==[]
    assert env[2].state.community_scheduler.publish_due(due)==1
    items=official(env).json()['items'];assert len(items)==1 and items[0]['content']=='Aviso programado' and items[0]['is_official']

def test_ordinary_users_cannot_claim_official_status_and_role_changes(env):
    ordinary=publish(env,'owner',is_official=True,role='superadmin');moderator=publish(env,'mod')
    assert ids(official(env))==[]
    p=env[0].get(f'/api/community/posts/{ordinary}',headers={'Authorization':'Bearer buyer'}).json();assert p['is_official'] is False
    admin=publish(env)
    with env[1]() as c:c.execute("UPDATE users SET role='user' WHERE user_id='admin'")
    assert ids(official(env))==[]
    with env[1]() as c:c.execute("UPDATE users SET role='superadmin' WHERE user_id='owner'")
    assert ids(official(env))==[ordinary]

def test_likes_comments_save_images_and_deletion(env):
    image=io.BytesIO();Image.new('RGB',(4,4),'red').save(image,'PNG')
    r=env[0].post('/api/community/media',headers={'Authorization':'Bearer admin'},data={'purpose':'post'},files={'file':('image.png',image.getvalue(),'image/png')});assert r.status_code==200,r.text
    pid=publish(env,media_id=r.json()['id'])
    for action in ['like','save']:
        assert env[0].put(f'/api/community/posts/{pid}/{action}',headers={'Authorization':'Bearer buyer'},json={'active':True}).status_code==200
    assert env[0].post(f'/api/community/posts/{pid}/comments',headers={'Authorization':'Bearer buyer'},json={'content':'Comentario'}).status_code==200
    p=official(env).json()['items'][0];assert p['liked'] and p['saved'] and p['comments']==1 and p['media_type']=='image/png'
    assert env[0].get(f"/api/community/media/{p['media_id']}",headers={'Authorization':'Bearer buyer'}).status_code==200
    assert env[0].delete(f'/api/community/posts/{pid}',headers={'Authorization':'Bearer admin'}).status_code==200
    assert ids(official(env))==[]

def test_profile_saved_and_normal_pagination_remain_correct(env):
    admin=publish(env);rows=history(env,'owner',5)[::-1]
    first=feed(env,query='?exclude_official=true&limit=2');second=feed(env,query='?exclude_official=true&limit=2&before='+str(first.json()['next']))
    assert ids(first)+ids(second)==rows[:4]
    assert ids(feed(env,query='?author=admin&exclude_official=true'))==[admin]
    assert env[0].put(f'/api/community/posts/{admin}/save',headers={'Authorization':'Bearer buyer'},json={'active':True}).status_code==200
    assert ids(feed(env,query='?mode=saved'))==[admin]

def test_auth_feature_flag_and_suspend_viewer(env,monkeypatch):
    publish(env)
    assert env[0].get('/api/community/official-posts').status_code==401
    with env[1]() as c:c.execute("INSERT INTO community_user_state VALUES ('buyer',1)")
    assert official(env).status_code==403
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','false');assert official(env,'other').status_code==404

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
