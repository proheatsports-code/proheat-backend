import io,inspect,tempfile,time,unittest
from pathlib import Path
from PIL import Image
from test_creator_payments import env,Environment

def req(e,method,path,user='buyer',**kwargs):return e[0].request(method,'/api/community'+path,headers={'Authorization':'Bearer '+user},**kwargs)
def subscribe(e,user='buyer'):
    now=int(time.time())
    with e[1]() as c:c.execute("INSERT INTO community_subscriptions(user_id,kind,channel_id,starts_at,ends_at,source,reason,actor,created_at) VALUES (?,'subscriber',1,?,?,'test','fixture','admin',?)",(user,now-10,now+86400,now))
def post(e,private=True,media=True,**kwargs):
    mid=None
    if media:
        b=io.BytesIO();Image.new('RGB',(6,8),'red').save(b,'PNG')
        r=req(e,'POST','/media','owner',data={'purpose':'post'},files={'file':('image.png',b.getvalue(),'image/png')});assert r.status_code==200,r.text;mid=r.json()['id']
    r=req(e,'POST','/posts','owner',json={'content':'Publicación protegida','sport':'football','channel_id':1 if private else None,'media_id':mid,**kwargs});assert r.status_code==200,r.text
    return r.json()
def permissions(e,pid,download,share,user='owner'):
    return req(e,'PATCH',f'/posts/{pid}/permissions',user,json={'allow_download':download,'allow_share':share})

def test_private_defaults_deny_subscriber_export_but_allow_inline(env):
    subscribe(env);p=post(env);pid=p['id']
    r=req(env,'GET',f'/posts/{pid}').json();assert not r['allow_download'] and not r['allow_share'] and not r['can_download'] and not r['can_share']
    assert req(env,'GET','/media/'+p['media_id']).status_code==200
    assert req(env,'GET',f'/posts/{pid}/download').status_code==403
    assert req(env,'GET','/media/'+p['media_id']+'?download=true').status_code==403
    assert req(env,'GET',f'/posts/{pid}/share').status_code==403
    assert req(env,'GET',f'/posts/{pid}/download','owner').status_code==200
    assert req(env,'GET',f'/posts/{pid}/share','owner').json()['requires_channel_access']

def test_permissions_independent_enabled_download_attachment(env):
    subscribe(env);p=post(env,allow_download=True,allow_share=False);pid=p['id']
    r=req(env,'GET',f'/posts/{pid}/download');assert r.status_code==200 and 'attachment;' in r.headers['content-disposition'] and r.headers['cache-control']=='no-store'
    assert req(env,'GET',f'/posts/{pid}/share').status_code==403
    assert permissions(env,pid,False,True).status_code==200
    assert req(env,'GET',f'/posts/{pid}/download').status_code==403
    r=req(env,'GET',f'/posts/{pid}/share');assert r.status_code==200 and r.json()['path']==f'/comunidad/?post={pid}' and r.json()['requires_channel_access']
    assert req(env,'GET',f'/posts/{pid}','other').status_code==404

def test_share_never_grants_subscriptions_or_exposes_private_preview(env):
    subscribe(env);p=post(env,allow_download=True,allow_share=True);pid=p['id']
    assert req(env,'GET',f'/posts/{pid}/share').status_code==200
    for suffix in ['/share','/download','']:
        assert env[0].get(f'/api/community/posts/{pid}'+suffix).status_code==401
        assert req(env,'GET',f'/posts/{pid}'+suffix,'other').status_code==404
    for suffix in ['','/media','/preview.jpg']:
        assert env[0].get(f'/api/community/shared/posts/{pid}'+suffix).status_code==404
    with env[1]() as c:c.execute("UPDATE community_subscriptions SET revoked=1 WHERE user_id='buyer'")
    assert req(env,'GET',f'/posts/{pid}/share').status_code==404 and req(env,'GET',f'/posts/{pid}/download').status_code==404

def test_only_author_can_update_and_public_flags_remain_public(env):
    subscribe(env);p=post(env)
    for user in ['buyer','other','admin']:
        assert permissions(env,p['id'],True,True,user).status_code in {403,404}
    r=post(env,private=False,allow_download=False,allow_share=False);assert r['allow_download'] and r['allow_share']
    assert permissions(env,r['id'],False,False).status_code==409
    assert req(env,'GET',f"/posts/{r['id']}/share").json()['path']==f"/comunidad/publicacion/{r['id']}"

def test_revocation_effective_on_next_request_and_legacy_posts_secure(env):
    subscribe(env);p=post(env,allow_download=True,allow_share=True);pid=p['id']
    assert req(env,'GET',f'/posts/{pid}/download').status_code==200
    assert permissions(env,pid,False,False).status_code==200
    assert req(env,'GET',f'/posts/{pid}/download').status_code==403
    assert req(env,'GET',f'/posts/{pid}/share').status_code==403
    with env[1]() as c:c.execute('DELETE FROM community_content_permissions WHERE post_id=?',(pid,))
    r=req(env,'GET',f'/posts/{pid}').json();assert not r['allow_download'] and not r['allow_share']
    audit=req(env,'GET','/admin/audit','admin') # Permissions are recorded in the complete audit table; admin's moderation list stays scoped.
    with env[1]() as c:assert c.execute("SELECT count(*) FROM community_audit WHERE action='content_permissions'").fetchone()[0]==1

def test_scheduled_permissions_persist_and_can_edit_before_publication(env):
    due=int(time.time())+300
    body={'post':{'content':'Futuro privado','sport':'football','channel_id':1,'allow_download':True,'allow_share':False},'scheduled_at':due}
    r=req(env,'POST','/scheduled-posts','owner',json=body);assert r.status_code==200,r.text;sid=r.json()['id']
    body['post']['allow_download']=False;body['post']['allow_share']=True
    assert req(env,'PUT',f'/scheduled-posts/{sid}','owner',json=body).status_code==200
    assert env[2].state.community_scheduler.publish_due(due)==1
    subscribe(env)
    with env[1]() as c:pid=c.execute('SELECT post_id FROM community_scheduled_posts WHERE id=?',(sid,)).fetchone()[0]
    p=req(env,'GET',f'/posts/{pid}').json();assert not p['allow_download'] and p['allow_share'] and p['can_share']
    assert permissions(env,pid,True,False).status_code==200

def test_hidden_deleted_suspended_and_blocked_still_deny(env):
    subscribe(env);p=post(env,allow_download=True,allow_share=True);pid=p['id']
    for column in ['hidden','deleted']:
        with env[1]() as c:c.execute(f'UPDATE community_posts SET {column}=1 WHERE id=?',(pid,))
        assert req(env,'GET',f'/posts/{pid}/share').status_code==404;assert req(env,'GET',f'/posts/{pid}/download').status_code==404
        with env[1]() as c:c.execute(f'UPDATE community_posts SET {column}=0 WHERE id=?',(pid,))
    with env[1]() as c:c.execute("INSERT INTO community_blocks VALUES ('buyer','owner')")
    assert req(env,'GET',f'/posts/{pid}/download').status_code==404
    with env[1]() as c:c.execute('DELETE FROM community_blocks');c.execute("INSERT INTO community_user_state VALUES ('buyer',1)")
    assert req(env,'GET',f'/posts/{pid}/download').status_code==403

def test_validation_no_media_and_feature_flag(env,monkeypatch):
    subscribe(env);p=post(env,media=False,allow_download=True,allow_share=True)
    assert req(env,'GET',f"/posts/{p['id']}/download").status_code==404
    assert req(env,'PATCH',f"/posts/{p['id']}/permissions",'owner',json={'allow_download':'yes','allow_share':True}).status_code==422
    assert req(env,'PATCH',f"/posts/{p['id']}/permissions",'owner',json={'allow_download':True,'allow_share':True,'extra':True}).status_code==422
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','false');assert req(env,'GET',f"/posts/{p['id']}/share").status_code==404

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
