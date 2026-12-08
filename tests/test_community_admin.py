"""Native admin roles, durable activity and moderation without exposure of private content."""
import time
from test_community import env, req, post


def test_dashboard_requires_admin_and_survives_feature_flag(env,monkeypatch):
    for path in ['/admin/overview','/admin/users','/admin/publications','/admin/audit']:
        assert env[0].get('/api/community'+path).status_code==401
        assert req(env,'GET',path).status_code==403
        assert req(env,'GET',path,'admin').status_code==200
    assert env[0].get('/admin/comunidad').status_code==200
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','false')
    assert env[0].get('/admin/comunidad').status_code==404
    assert req(env,'GET','/admin/users','admin').status_code==404


def test_native_admin_page_preserves_file_and_links_to_community(env,tmp_path):
    from community_admin import admin_entry
    file=tmp_path/'admin.html';original='<!doctype html><body class="admin"><h1>Original</h1><script src="/old.js"></script></body>'
    file.write_text(original)
    response=admin_entry(file)
    assert file.read_text()==original
    assert b'/admin/comunidad' in response.body and b'/old.js' in response.body
    assert response.headers['cache-control']=='no-store'
    assert b'/admin/comunidad' in env[0].get('/admin').content


def test_activity_is_real_not_backfilled_and_admin_reads_do_not_refresh(env):
    with env[2].db_connect() as c:
        c.execute("DELETE FROM community_activity WHERE user_id='carol'")
        c.execute("UPDATE community_activity SET first_seen=10,last_seen=20 WHERE user_id='alice'")
    rows=req(env,'GET','/admin/users','admin').json()['items']
    carol=next(r for r in rows if r['user_id']=='carol')
    assert carol['first_seen'] is None and carol['last_seen'] is None
    assert next(r for r in rows if r['user_id']=='alice')['last_seen']==20
    assert req(env,'GET','/people').status_code==200
    with env[2].db_connect() as c:
        first,last=c.execute("SELECT first_seen,last_seen FROM community_activity WHERE user_id='alice'").fetchone()
        assert first==10 and last>20
        before=last
    assert req(env,'GET','/people').status_code==200
    with env[2].db_connect() as c:assert c.execute("SELECT last_seen FROM community_activity WHERE user_id='alice'").fetchone()[0]==before
    assert req(env,'GET','/me','carol').status_code==200
    assert req(env,'GET','/admin/users?state=untracked','admin').json()['total']==0


def test_users_email_role_filters_and_injection(env):
    post(env)
    r=req(env,'GET','/admin/users?q=alice@example.com','admin').json()
    assert r['total']==1
    row=r['items'][0]
    assert row['email']=='alice@example.com' and row['posts']==1
    assert 'password_hash' not in row and 'password_salt' not in row
    with env[2].db_connect() as c:c.execute("UPDATE users SET role='subadmin' WHERE user_id='bob'")
    sub=req(env,'GET','/admin/users','bob').json()
    assert all('email' not in x for x in sub['items'])
    assert req(env,'GET','/admin/users?q=alice@example.com','bob').json()['total']==0
    assert req(env,'GET',"/admin/users?q=%27%20OR%201=1--",'admin').json()['total']==0
    assert req(env,'GET','/admin/users?limit=1&offset=1','admin').json()['limit']==1
    for query in ['limit=1000','offset=-1','state=oops']:
        assert req(env,'GET','/admin/users?'+query,'admin').status_code==422


def test_suspend_restore_audit_and_native_access_preserved(env):
    assert req(env,'PUT','/admin/users/alice/suspended','admin',json={'active':True,'reason':'Revisión de conducta'}).status_code==200
    assert req(env,'GET','/me').status_code==403
    assert env[0].get('/auth/me',headers=env[1]['alice']).status_code==200
    data=req(env,'GET','/admin/users?state=suspended','admin').json()
    assert data['total']==1 and data['items'][0]['user_id']=='alice'
    assert req(env,'PUT','/admin/users/admin_default_001/suspended','admin',json={'active':True,'reason':'Revisión'}).status_code==400
    assert req(env,'PUT','/admin/users/alice/suspended','admin',json={'active':False,'reason':'Acceso restablecido'}).status_code==200
    assert req(env,'GET','/me').status_code==200
    audit=req(env,'GET','/admin/audit','admin').json()['items']
    assert audit[0]['action']=='unsuspend' and audit[1]['action']=='suspend'


def test_publication_review_excludes_private_posts_and_logs_moderation(env):
    public=post(env,content='Texto público')
    private=post(env,content='Texto confidencial')
    with env[2].db_connect() as c:c.execute('INSERT INTO community_post_channels VALUES (?,99)',(private['id'],))
    rows=req(env,'GET','/admin/publications','admin').json()
    assert rows['total']==1 and rows['items'][0]['id']==public['id']
    overview=req(env,'GET','/admin/overview','admin').json();assert overview['public_posts']==1
    assert req(env,'PUT',f"/admin/posts/{public['id']}/hidden",'admin',json={'active':True,'reason':'Revisión'}).status_code==200
    assert req(env,'GET','/admin/publications?state=visible','admin').json()['total']==0
    assert req(env,'GET','/admin/publications?state=hidden','admin').json()['total']==1
    assert req(env,'GET','/admin/audit','admin').json()['items'][0]['action']=='hide'
    assert req(env,'GET','/admin/publications?state=deleted','admin').status_code==422

from test_community_payments import payment,order,simulate

def test_user_channel_status_matches_paid_entitlement(payment):
    simulate(payment,order(payment))
    result=payment[0].get('/api/community/admin/users?q=alice',headers=payment[1]['admin'])
    assert result.status_code==200,result.text
    user=result.json()['items'][0]
    assert user['channel']['private_active'] is True
    with payment[2].db_connect() as c:c.execute("UPDATE community_subscriptions SET revoked=1 WHERE user_id='alice'")
    result=payment[0].get('/api/community/admin/users?q=alice',headers=payment[1]['admin']).json()
    assert result['items'][0]['channel']['private_active'] is False


def test_moderation_history_excludes_commercial_admin_notes(env):
    with env[2].db_connect() as c:
        c.execute("INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES ('admin','plan','1','Private billing note',1)")
    data=req(env,'GET','/admin/audit','admin').json()
    assert data['total']==0 and not data['items']
