import io
import inspect
import tempfile
import unittest
from pathlib import Path
from PIL import Image
from test_creator_payments import env,Environment

def post(e,content='Publicación para compartir',**kwargs):
    p=e[0].post('/api/community/posts',headers={'Authorization':'Bearer owner'},json={'content':content,'sport':'football',**kwargs})
    assert p.status_code==200,p.text;return p.json()['id']
def url(pid):return '/api/community/shared/posts/'+str(pid)
def like(e,pid,active=True,**kwargs):
    return e[0].put(url(pid)+'/like',headers={'X-ProHeat-Action':'like',**kwargs.pop('headers',{})},json={'active':active},**kwargs)

def test_guest_view_like_unlike_and_main_count(env):
    pid=post(env);r=env[0].get(url(pid));assert r.status_code==200
    d=r.json();assert d['content']=='Publicación para compartir' and not d['authenticated'] and d['likes']==0
    assert 'user_id' not in d and 'visitor_hash' not in str(d) and 'email' not in str(d)
    cookie=r.headers['set-cookie'];assert 'HttpOnly' in cookie and 'SameSite=lax' in cookie
    assert like(env,pid).json()['likes']==1;assert like(env,pid).json()['likes']==1
    assert env[0].get(url(pid)).json()['liked']
    inside=env[0].get('/api/community/posts/'+str(pid),headers={'Authorization':'Bearer owner'}).json();assert inside['reactions']==1
    assert like(env,pid,False).json()['likes']==0

def test_private_post_and_media_never_public(env):
    b=io.BytesIO();Image.new('RGB',(4,4),'blue').save(b,format='PNG')
    u=env[0].post('/api/community/media',headers={'Authorization':'Bearer owner'},data={'purpose':'post'},files={'file':('pic.png',b.getvalue(),'image/png')});mid=u.json()['id']
    pid=post(env,'CONTENIDO PRIVADO SECRETO',channel_id=1,media_id=mid)
    for path in [url(pid),url(pid)+'/media']:assert env[0].get(path).status_code==404
    page=env[0].get('/comunidad/publicacion/'+str(pid));assert page.status_code==200 and 'CONTENIDO PRIVADO SECRETO' not in page.text
    assert page.headers['x-robots-tag']=='noindex'
    assert like(env,pid).status_code==404

def test_media_bound_to_public_post_and_revocation(env):
    b=io.BytesIO();Image.new('RGB',(4,4),'red').save(b,format='PNG')
    up=env[0].post('/api/community/media',headers={'Authorization':'Bearer owner'},data={'purpose':'post'},files={'file':('pic.png',b.getvalue(),'image/png')});pid=post(env,media_id=up.json()['id'])
    r=env[0].get(url(pid)+'/media');assert r.status_code==200 and r.headers['content-type']=='image/png' and r.headers['cache-control']=='no-store'
    with env[1]() as c:c.execute('INSERT INTO community_post_channels VALUES (?,1)',(pid,))
    assert env[0].get(url(pid)+'/media').status_code==404
    assert env[0].get(url(pid)).status_code==404

def test_comment_requires_native_login_and_content_preserved(env):
    pid=post(env);env[0].get(url(pid));path='/api/community/posts/'+str(pid)+'/comments'
    assert env[0].post(path,json={'content':'sin sesión'}).status_code==401
    assert env[0].get(path).status_code==401
    assert env[0].post(path,headers={'Authorization':'Bearer buyer'},json={'content':'Mi comentario'}).status_code==200
    rows=env[0].get(path,headers={'Authorization':'Bearer buyer'}).json()['items'];assert rows[0]['content']=='Mi comentario'
    assert env[0].post(url(pid)+'/comments',json={'content':'bypass'}).status_code in (404,405)

def test_like_migrates_on_signin_without_double_counting(env):
    pid=post(env);env[0].get(url(pid));like(env,pid)
    r=env[0].get(url(pid),headers={'Authorization':'Bearer buyer'}).json();assert r['authenticated'] and r['liked'] and r['likes']==1
    with env[1]() as c:
        assert c.execute('SELECT count(*) FROM community_guest_likes WHERE post_id=?',(pid,)).fetchone()[0]==0
        assert c.execute("SELECT count(*) FROM community_reactions WHERE post_id=? AND user_id='buyer'",(pid,)).fetchone()[0]==1
    assert like(env,pid,False,headers={'Authorization':'Bearer buyer'}).json()['likes']==0

def test_normal_connect_like_removes_guest_duplicate(env):
    pid=post(env);env[0].get(url(pid));like(env,pid)
    r=env[0].put('/api/community/posts/'+str(pid)+'/like',headers={'Authorization':'Bearer buyer'},json={'active':True});assert r.status_code==200
    with env[1]() as c:assert c.execute('SELECT count(*) FROM community_guest_likes WHERE post_id=?',(pid,)).fetchone()[0]==0
    assert env[0].get(url(pid)).json()['likes']==1

def test_moderation_deletion_suspension_disable(env,monkeypatch):
    pid=post(env);env[0].get(url(pid))
    with env[1]() as c:c.execute('UPDATE community_posts SET hidden=1 WHERE id=?',(pid,))
    assert env[0].get(url(pid)).status_code==404;assert like(env,pid).status_code==404
    with env[1]() as c:c.execute('UPDATE community_posts SET hidden=0 WHERE id=?',(pid,));c.execute("INSERT INTO community_user_state VALUES ('owner',1)")
    assert env[0].get(url(pid)).status_code==404
    with env[1]() as c:c.execute("DELETE FROM community_user_state WHERE user_id='owner'");c.execute('UPDATE community_posts SET deleted=1 WHERE id=?',(pid,))
    assert env[0].get(url(pid)).status_code==404
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','false');assert env[0].get('/comunidad/publicacion/'+str(pid)).status_code==404

def test_signed_blocked_and_suspended_viewer(env):
    pid=post(env)
    with env[1]() as c:c.execute("INSERT INTO community_blocks VALUES ('owner','buyer')")
    assert env[0].get(url(pid),headers={'Authorization':'Bearer buyer'}).status_code==404
    assert env[0].get(url(pid)).status_code==200 # Public by design; no identity needed.
    with env[1]() as c:c.execute('DELETE FROM community_blocks');c.execute("INSERT INTO community_user_state VALUES ('buyer',1)")
    assert like(env,pid,headers={'Authorization':'Bearer buyer'}).status_code==403

def test_cookie_forgery_csrf_and_rate_limit(env):
    pid=post(env);assert like(env,pid).status_code==428
    env[0].get(url(pid));assert env[0].put(url(pid)+'/like',json={'active':True}).status_code==403
    assert like(env,pid,headers={'Origin':'https://attacker.example'}).status_code==403
    env[0].cookies.set('ph_connect_guest','0'*48+'.'+'a'*64,path='/api/community/')
    assert like(env,pid).status_code==428
    env[0].cookies.clear();env[0].get(url(pid))
    results=[like(env,pid).status_code for _ in range(65)];assert 429 in results

def test_html_metadata_escape_and_shared_link_assets(env):
    pid=post(env,'"><script>alert(1)</script>');page=env[0].get('/comunidad/publicacion/'+str(pid))
    assert page.status_code==200 and 'content="&quot;&gt;&lt;script&gt;' in page.text
    assert '<script>alert(1)</script>' not in page.text
    assert '/static/comunidad/shared-post.js' in page.text
    assert page.headers['cache-control']=='no-store'
    assert env[0].get(url(pid)).json()['content']=='"><script>alert(1)</script>'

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
