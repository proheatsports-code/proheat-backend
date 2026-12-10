"""Anonymous home feed privacy, pagination and existing access gates."""
import inspect
import io
from pathlib import Path
import tempfile
import time
import unittest
from PIL import Image
from test_creator_payments import env, Environment

URL = '/api/community/public-feed'


def post(e, user='owner', **extra):
    r=e[0].post('/api/community/posts',headers={'Authorization':'Bearer '+user},
        json={'content':'Publico '+user,'sport':'football',**extra})
    assert r.status_code==200,r.text
    return r.json()['id']


def image(e, name='fixture.png'):
    out=io.BytesIO();Image.new('RGB',(4,4),'blue').save(out,'PNG')
    r=e[0].post('/api/community/media',headers={'Authorization':'Bearer owner'},
        data={'purpose':'post'},files={'file':(name,out.getvalue(),'image/png')})
    assert r.status_code==200,r.text
    return r.json()['id']


def feed(e, query=''):
    r=e[0].get(URL+query);assert r.status_code==200,r.text
    return r


def test_public_chronological_feed_no_auth_no_priority(env):
    old=post(env,'admin');new=post(env,'owner')
    r=feed(env);items=r.json()['items']
    assert [p['id'] for p in items]==[new,old]
    assert not items[0]['is_official'] and items[1]['is_official']
    assert r.headers['cache-control']=='no-store' and 'set-cookie' not in r.headers
    for p in items:
        assert not {'user_id','email','role','filename','visitor_hash','channel_id'} & p.keys()
        assert p['permalink']=='/comunidad/publicacion/'+str(p['id'])
    assert env[0].get('/api/community/posts').status_code==401
    assert env[0].post('/api/community/posts',json={'content':'anonimo','sport':'football'}).status_code==401


def test_pagination_no_duplicates_and_private_override_ignored(env):
    expected=[]
    with env[1]() as c:
        for n in range(31):
            pid=c.execute('INSERT INTO community_posts(user_id,content,sport,created_at) VALUES (?,?,?,?)',
                ('admin' if n%2 else 'owner',str(n),'football',int(time.time())+n)).lastrowid
            expected.append(pid)
    seen=[];cursor=None
    while True:
        d=feed(env,'?limit=7&include_private=true&channel_id=1'+('&before='+str(cursor) if cursor else '')).json()
        seen.extend(p['id'] for p in d['items']);cursor=d['next']
        if cursor is None:break
    assert seen==expected[::-1] and len(seen)==len(set(seen))
    assert all(p['content']!='contenido privado' for p in feed(env).json()['items'])


def test_hidden_deleted_private_suspended_removed_never_listed(env):
    public=post(env,'admin');hidden=post(env);deleted=post(env)
    with env[1]() as c:
        c.execute('UPDATE community_posts SET hidden=1 WHERE id=?',(hidden,))
        c.execute('UPDATE community_posts SET deleted=1 WHERE id=?',(deleted,))
    assert [p['id'] for p in feed(env).json()['items']]==[public]
    with env[1]() as c:c.execute("INSERT INTO community_user_state VALUES ('admin',1)")
    assert feed(env).json()['items']==[]


def test_approved_media_uses_public_post_gate_and_revocation(env):
    mid=image(env);pid=post(env,media_id=mid)
    p=feed(env).json()['items'][0]
    assert p['images']==[f'/api/community/shared/posts/{pid}/media?index=0']
    assert env[0].get(p['images'][0]).status_code==200
    assert mid not in str(p) and 'fixture.png' not in str(p)
    with env[1]() as c:c.execute('INSERT INTO community_post_channels VALUES (?,1)',(pid,))
    assert feed(env).json()['items']==[]
    assert env[0].get(p['images'][0]).status_code==404


def test_pending_and_rejected_carousel_frames_not_exposed(env):
    first=image(env);second=image(env,'second.png');pid=post(env,media_id=first,media_ids=[first,second])
    with env[1]() as c:
        c.execute("INSERT INTO community_content_checks(media_id,status,created_at,updated_at) VALUES (?,'pending',1,1)",(second,))
    for state in ['pending','processing','review','error','rejected']:
        with env[1]() as c:c.execute('UPDATE community_content_checks SET status=? WHERE media_id=?',(state,second))
        assert feed(env).json()['items']==[]
        assert env[0].get(f'/api/community/shared/posts/{pid}/media?index=0').status_code==404
    with env[1]() as c:c.execute("UPDATE community_content_checks SET status='approved' WHERE media_id=?",(second,))
    assert len(feed(env).json()['items'][0]['images'])==2


def test_scheduled_waits_for_publication_and_privacy_still_applies(env):
    due=int(time.time())+300
    r=env[0].post('/api/community/scheduled-posts',headers={'Authorization':'Bearer admin'},
        json={'post':{'content':'Programado','sport':'football'},'scheduled_at':due})
    assert r.status_code==200,r.text
    assert feed(env).json()['items']==[]
    assert env[2].state.community_scheduler.publish_due(due)==1
    assert feed(env).json()['items'][0]['content']=='Programado'


def test_limits_methods_feature_flag_and_read_only(env,monkeypatch):
    for query in ['?limit=0','?limit=21','?before=0','?before=abc']:
        assert env[0].get(URL+query).status_code==422
    assert env[0].post(URL,json={}).status_code==405
    pid=post(env)
    with env[1]() as c:
        old_activity=c.execute('SELECT count(*) FROM community_activity').fetchone()[0]
    feed(env)
    with env[1]() as c:
        assert c.execute('SELECT count(*) FROM community_activity').fetchone()[0]==old_activity
        assert c.execute('SELECT count(*) FROM community_guest_likes').fetchone()[0]==0
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','false')
    assert env[0].get(URL).status_code==404


def load_tests(loader,tests,pattern):
    suite=unittest.TestSuite()
    for name,fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            def execute(fn=fn):
                patch=Environment()
                try:
                    with tempfile.TemporaryDirectory() as temp:
                        with env(Path(temp),patch) as e:
                            args={'env':e}
                            if 'monkeypatch' in inspect.signature(fn).parameters:args['monkeypatch']=patch
                            fn(**args)
                finally:patch.restore()
            suite.addTest(unittest.FunctionTestCase(execute,description=name))
    return suite


if __name__=='__main__':unittest.main()
