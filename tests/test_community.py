"""Real native login/session integration; isolated SQLite, no external services."""
import base64
import importlib.util
import io
import os
import sqlite3
import sys
import uuid
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

ROOT=Path(__file__).resolve().parents[1]
# During review, auth helpers live in the original snapshot; installed repo has them beside backend.py.
HELPERS=ROOT.parent/'community-original/proheat-central'
for p in (str(HELPERS),str(ROOT)):
    if p not in sys.path:sys.path.insert(0,p)
PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a2uoAAAAASUVORK5CYII=')

@pytest.fixture
def env(tmp_path,monkeypatch,request):
    for key,leaf in [('PROHEAT_DB_PATH','db.sqlite'),('PROHEAT_DATA_DIR','data'),('PROHEAT_UPLOADS_DIR','proofs'),('PROHEAT_TEMP_UPLOADS_DIR','tmp'),('PROHEAT_VIDEO_UPLOADS_DIR','videos'),('PROHEAT_COMMUNITY_MEDIA_DIR','media')]:monkeypatch.setenv(key,str(tmp_path/leaf))
    monkeypatch.setenv('PROHEAT_STATIC_DIR',str(ROOT/'static'))
    active=getattr(request,'param',True)
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','true' if active else 'false')
    monkeypatch.setenv('DEFAULT_SUPERADMIN_EMAIL','moderator@example.com')
    monkeypatch.setenv('DEFAULT_SUPERADMIN_PASSWORD','Test-local-password-123!')
    spec=importlib.util.spec_from_file_location('native_community_test_'+uuid.uuid4().hex,ROOT/'backend.py')
    module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
    c=module.db_connect()
    for name in ('alice','bob','carol'):
        h,s=module.hash_password('Test-local-password-123!')
        c.execute("INSERT INTO users(user_id,name,email,password_hash,password_salt,role,status,created_at,updated_at) VALUES (?,?,?,?,?,'user','pending',?,?)",(name,name.title(),name+'@example.com',h,s,module.iso_now(),module.iso_now()))
    c.commit();c.close()
    with TestClient(module.app) as client:
        tokens={}
        for uid,email in [('admin','moderator@example.com'),('alice','alice@example.com'),('bob','bob@example.com'),('carol','carol@example.com')]:
            result=client.post('/login',json={'email':email,'password':'Test-local-password-123!'})
            assert result.status_code==200,result.text
            tokens[uid]={'Authorization':'Bearer '+result.json()['token']}
            assert client.get('/api/community/me',headers=tokens[uid]).status_code==(200 if active else 404)
        yield client,tokens,module,tmp_path
    sys.modules.pop(spec.name,None)


def req(env,method,path,user='alice',**kw):return env[0].request(method,'/api/community'+path,headers=env[1][user],**kw)
def post(env,user='alice',**kw):
    r=req(env,'POST','/posts',user,json={'content':'Jornada de prueba','sport':'basketball',**kw});assert r.status_code==200,r.text;return r.json()
def upload(env,user='alice',content=PNG,purpose='post',name='photo.png'):
    return req(env,'POST','/media',user,data={'purpose':purpose},files={'file':(name,content,'application/octet-stream')})


def test_native_session_and_free_account_work(env):
    result=req(env,'GET','/me').json()
    assert result['profile']['display_name']=='Alice' and not result['is_moderator']
    assert 'email' not in result['profile'] and 'password_hash' not in result['profile']
    assert len(result['sports'])==7
    token=env[1]['alice'];assert env[0].post('/auth/logout',headers=token).status_code==200
    assert req(env,'GET','/me').status_code==401

@pytest.mark.parametrize('path',['/me','/posts','/people','/blocks','/admin/reports','/media/unknown'])
def test_auth_required(env,path):assert env[0].get('/api/community'+path).status_code==401


def test_feature_flag_is_closed(env,monkeypatch):
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','false')
    assert env[0].get('/community-config').json()=={'enabled':False}
    assert env[0].get('/comunidad/').status_code==404
    assert req(env,'GET','/posts').status_code==404


def test_profile_edit_does_not_change_central_identity(env):
    r=req(env,'PATCH','/me',json={'display_name':'Public Alice','bio':'Aficionada','sports':['football','basketball'],'account_type':'creator'})
    assert r.status_code==200,r.text
    assert r.json()['account_type']=='creator'
    assert env[0].get('/auth/me',headers=env[1]['alice']).json()['name']=='Alice'
    for value in ('superadmin','verified'):
        assert req(env,'PATCH','/me',json={'display_name':'Alice','account_type':value}).status_code==422


def test_posts_scoped_filters_and_cursor(env):
    a=post(env,sport='football');b=post(env,'bob',sport='hockey')
    assert req(env,'GET','/posts?sport=football').json()['items'][0]['id']==a['id']
    assert req(env,'GET',f"/posts?before={b['id']}").json()['items'][0]['id']==a['id']
    assert req(env,'GET','/posts?mode=following').json()['items']==[]
    req(env,'PUT','/profiles/bob/follow',json={'active':True})
    assert req(env,'GET','/posts?mode=following').json()['items'][0]['id']==b['id']
    assert req(env,'GET','/posts?author=bob').json()['items'][0]['id']==b['id']
    assert req(env,'GET','/posts?mode=bad').status_code==422


def test_reactions_and_saves_are_idempotent(env):
    p=post(env,'bob')
    for _ in range(2):assert req(env,'PUT',f"/posts/{p['id']}/like",json={'active':True}).status_code==200
    assert req(env,'GET',f"/posts/{p['id']}").json()['reactions']==1
    req(env,'PUT',f"/posts/{p['id']}/save",json={'active':True})
    assert req(env,'GET','/posts?mode=saved').json()['items'][0]['id']==p['id']
    assert req(env,'GET','/posts?mode=saved','carol').json()['items']==[]


def test_comments_and_replies_validate_parent_and_ownership(env):
    p=post(env);other=post(env,'bob')
    c=req(env,'POST',f"/posts/{p['id']}/comments",json={'content':'Buen partido'}).json()
    assert req(env,'POST',f"/posts/{other['id']}/comments",json={'content':'Reply','parent_id':c['id']}).status_code==400
    assert req(env,'POST',f"/posts/{p['id']}/comments",'bob',json={'content':'Coincido','parent_id':c['id']}).status_code==200
    assert req(env,'DELETE',f"/comments/{c['id']}",'bob').status_code==403
    assert req(env,'DELETE',f"/comments/{c['id']}").status_code==200
    assert all(x['id']!=c['id'] for x in req(env,'GET',f"/posts/{p['id']}/comments").json()['items'])


def test_private_media_ownership_type_and_hidden_access(env):
    m=upload(env).json();assert m['mime']=='image/png'
    assert req(env,'GET','/media/'+m['id'],'bob').status_code==404
    assert post(env,media_id=m['id'])['media_type']=='image/png'
    p=req(env,'GET','/posts').json()['items'][0]
    assert req(env,'GET','/media/'+m['id'],'bob').status_code==200
    assert req(env,'GET','/media/'+m['id'],'bob').headers['cache-control']=='no-store'
    assert env[0].get('/api/community/media/'+m['id']).status_code==401
    assert req(env,'POST','/posts','bob',json={'content':'Steal','media_id':m['id']}).status_code==400
    assert req(env,'POST','/posts',json={'content':'Reuse','media_id':m['id']}).status_code==400
    assert req(env,'DELETE','/media/'+m['id']).status_code==409
    assert req(env,'PUT',f"/admin/posts/{p['id']}/hidden",'admin',json={'active':True,'reason':'Revisión de seguridad'}).status_code==200
    assert req(env,'GET','/media/'+m['id']).status_code==404
    assert req(env,'GET',f"/posts/{p['id']}").status_code==404
    assert req(env,'GET','/posts').json()['items']==[]

@pytest.mark.parametrize('content',[b'<svg onload="alert(1)"></svg>',b'<html>bad</html>',b'not an image'])
def test_upload_rejects_executable_formats(env,content):assert upload(env,content=content).status_code==415


def test_size_limits_and_global_quota(env,monkeypatch):
    assert upload(env,content=PNG+b'x'*(4*1024*1024)).status_code==413
    monkeypatch.setenv('PROHEAT_COMMUNITY_MAX_BYTES','10')
    assert upload(env).status_code==413
    assert not list((env[3]/'media').iterdir())


def test_avatar_must_be_own_image_and_referenced(env):
    avatar=upload(env,purpose='avatar').json()
    assert req(env,'PATCH','/me','bob',json={'display_name':'Bob','avatar_id':avatar['id']}).status_code==400
    assert req(env,'PATCH','/me',json={'display_name':'Alice','avatar_id':avatar['id']}).status_code==200
    assert req(env,'GET','/media/'+avatar['id'],'bob').status_code==200
    assert req(env,'POST','/posts',json={'media_id':avatar['id']}).status_code==400


def test_block_is_mutual_for_content_follow_comments_and_media(env):
    media=upload(env,'bob').json();p=post(env,'bob',media_id=media['id'])
    req(env,'PUT','/profiles/bob/follow',json={'active':True})
    req(env,'PUT','/profiles/alice/follow','bob',json={'active':True})
    assert req(env,'PUT','/profiles/bob/block',json={'active':True}).status_code==200
    for path in ['/profiles/bob',f"/posts/{p['id']}",'/media/'+media['id']]:assert req(env,'GET',path).status_code==404
    assert req(env,'GET','/profiles/alice','bob').status_code==404
    assert req(env,'PUT','/profiles/alice/follow','bob',json={'active':True}).status_code==404
    assert req(env,'POST',f"/posts/{p['id']}/comments",json={'content':'blocked'}).status_code==404
    assert req(env,'GET','/posts').json()['items']==[]
    assert req(env,'GET','/blocks').json()[0]['target_id']=='bob'
    req(env,'PUT','/profiles/bob/block',json={'active':False})
    assert req(env,'GET','/profiles/bob').json()['followers']==0
    assert req(env,'GET',f"/posts/{p['id']}").status_code==200


def test_reports_moderation_suspension_and_audit(env):
    p=post(env,'bob')
    for _ in range(2):assert req(env,'POST','/reports',json={'kind':'post','target_id':str(p['id']),'reason':'Contenido ofensivo'}).status_code==200
    assert req(env,'GET','/admin/reports').status_code==403
    rows=req(env,'GET','/admin/reports','admin').json();assert len(rows)==1 and rows[0]['target']['content']=='Jornada de prueba'
    assert req(env,'PUT','/admin/reports/'+str(rows[0]['id']),'admin',json={'state':'resolved'}).status_code==200
    assert req(env,'PUT','/admin/users/bob/suspended','admin',json={'active':True,'reason':'Abuso reiterado'}).status_code==200
    assert req(env,'GET','/me','bob').status_code==403
    assert req(env,'GET',f"/posts/{p['id']}").status_code==404
    assert req(env,'PUT','/admin/users/bob/suspended','admin',json={'active':False,'reason':'Revisión completa'}).status_code==200
    assert req(env,'GET','/me','bob').status_code==200
    assert req(env,'PUT','/admin/users/admin_default_001/suspended','admin',json={'active':True,'reason':'Invalid target'}).status_code==400
    c=env[2].db_connect();assert c.execute('SELECT count(*) FROM community_audit').fetchone()[0]>=3;c.close()


def test_post_ownership_link_validation_and_deletion(env):
    p=post(env)
    assert req(env,'DELETE',f"/posts/{p['id']}",'bob').status_code==403
    for link in ['javascript:alert(1)','https://evil.example/quinielas/x','https://www.proheatsports.com.evil.example/quinielas/x','https://www.proheatsports.com:444/quinielas/x']:
        assert req(env,'POST','/posts',json={'content':'Link','link':link}).status_code==422
    assert req(env,'POST','/posts',json={'content':'Invitación','link':'https://www.proheatsports.com/quinielas/q/test'}).status_code==200
    assert req(env,'DELETE',f"/posts/{p['id']}").status_code==200
    assert req(env,'GET',f"/posts/{p['id']}").status_code==404


def test_rate_limit_is_persistent(env):
    for _ in range(4):post(env)
    assert req(env,'POST','/posts',json={'content':'Extra'}).status_code==429


def test_page_and_private_headers(env):
    r=env[0].get('/comunidad/');assert r.status_code==200 and 'frame-ancestors' in r.headers['content-security-policy']
    assert req(env,'GET','/me').headers['cache-control']=='no-store'
    assert 'password_hash' not in req(env,'GET','/people').text


def test_schema_is_additive_and_repeatable(env):
    c=env[2].db_connect();n=c.execute('SELECT count(*) FROM users').fetchone()[0];c.close()
    for handler in env[2].app.router.on_startup:handler()
    c=env[2].db_connect();assert c.execute('SELECT count(*) FROM users').fetchone()[0]==n;c.close()


def test_deleting_post_removes_private_media_and_releases_quota(env):
    m=upload(env).json();p=post(env,media_id=m['id'])
    assert req(env,'DELETE',f"/posts/{p['id']}").status_code==200
    assert req(env,'GET','/media/'+m['id']).status_code==404
    assert not list((env[3]/'media').iterdir())


def test_actor_cannot_be_forged_by_payload(env):
    p=post(env,user_id='bob',role='superadmin')
    assert p['user_id']=='alice'
    assert req(env,'PUT',f"/admin/posts/{p['id']}/hidden",json={'active':True,'reason':'Forged'}).status_code==403


def test_video_magic_and_avatar_restriction(env):
    mp4=b'\x00\x00\x00\x18ftypisom'+b'\0'*30
    r=upload(env,content=mp4,name='clip.mp4');assert r.status_code==200 and r.json()['mime']=='video/mp4'
    assert upload(env,content=mp4,name='clip.mp4',purpose='avatar').status_code==415


def test_native_expired_token_is_rejected(env):
    c=env[2].db_connect();c.execute("UPDATE sessions SET expires_at='2000-01-01T00:00:00+00:00' WHERE user_id='alice'");c.commit();c.close()
    assert req(env,'GET','/posts').status_code==401


def test_public_directory_storage_is_rejected(env,monkeypatch):
    from community import install_community
    from fastapi import FastAPI
    monkeypatch.setenv('PROHEAT_COMMUNITY_MEDIA_DIR',str(env[2].STATIC_DIR/'unsafe'))
    app=FastAPI();install_community(app,vars(env[2]))
    with pytest.raises(RuntimeError,match='fuera'):
        with TestClient(app):pass


def test_request_body_limit_precedes_parsing(env):
    assert env[0].post('/api/community/posts',headers={**env[1]['alice'],'Content-Length':'70000'},content=b'{}').status_code==413
    assert env[0].post('/api/community/media',headers={**env[1]['alice'],'Content-Length':str(28*1024*1024)},content=b'').status_code==413


def test_empty_and_invalid_payloads_do_not_create_content(env):
    for payload in ({'content':'   '},{'content':'Hi','sport':'unknown'}):assert req(env,'POST','/posts',json=payload).status_code==422
    assert req(env,'POST','/reports',json={'kind':'user','target_id':'bob','reason':'   '}).status_code==422
    assert req(env,'GET','/posts').json()['items']==[]


@pytest.mark.parametrize('env',[False],indirect=True)
def test_disabled_first_start_keeps_native_login_without_community_tables(env):
    assert env[0].get('/auth/me',headers=env[1]['alice']).status_code==200
    c=env[2].db_connect()
    assert c.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name LIKE 'community_%'").fetchone()[0]==0
    c.close()
    assert env[0].get('/community-config').json()['enabled'] is False


def test_unauthenticated_upload_is_rejected_before_multipart_parsing(env):
    r=env[0].post('/api/community/media',headers={'Content-Type':'multipart/form-data; boundary=broken'},content=b'not multipart')
    assert r.status_code==401
    assert not list((env[3]/'media').iterdir())
