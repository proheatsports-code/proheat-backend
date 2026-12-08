"""Administrative channel review, no subscription and no changes to ordinary access."""
import time
from test_community import env,post,upload,PNG
from test_community_payments import payment,order,simulate


def request(e,method,path,user='admin',**kwargs):
    return e[0].request(method,'/api/community/admin'+path,headers=e[1][user],**kwargs)


def channel(e,media=False):
    simulate(e,order(e))
    with e[2].db_connect() as c:cid=c.execute("SELECT id FROM community_channels WHERE owner_id='alice'").fetchone()[0]
    mid=upload(e).json()['id'] if media else None
    p=post(e,channel_id=cid,content='Publicación privada',media_id=mid)
    return cid,p['id'],mid


def test_principal_can_enter_without_subscription_and_access_is_audited(payment):
    cid,pid,_=channel(payment)
    before=[]
    with payment[2].db_connect() as c:before=[tuple(r) for r in c.execute('SELECT * FROM community_subscriptions')]
    result=request(payment,'GET',f'/channels/{cid}/review')
    assert result.status_code==200,result.text
    assert result.json()['administrative_review'] and result.json()['items'][0]['id']==pid
    assert result.json()['channel']['owner_id']=='alice'
    with payment[2].db_connect() as c:
        assert [tuple(r) for r in c.execute('SELECT * FROM community_subscriptions')]==before
        assert not c.execute("SELECT 1 FROM community_subscriptions WHERE user_id='admin_default_001'").fetchone()
    audit=request(payment,'GET','/audit').json()['items']
    assert audit[0]['action']=='channel_review' and audit[0]['target']==str(cid)
    assert payment[0].get(f'/api/community/business/channels/{cid}/posts',headers=payment[1]['bob']).status_code==403


def test_review_blocked_suspended_expired_and_restricted_channels(payment):
    cid,pid,mid=channel(payment,True)
    with payment[2].db_connect() as c:
        c.execute("INSERT INTO community_blocks VALUES ('alice','admin_default_001')")
        c.execute("INSERT INTO community_user_state VALUES ('alice',1)")
        c.execute('UPDATE community_channels SET enabled=0 WHERE id=?',(cid,))
        c.execute("UPDATE community_subscriptions SET revoked=1 WHERE user_id='alice'")
        c.execute('UPDATE community_posts SET hidden=1 WHERE id=?',(pid,))
    result=request(payment,'GET',f'/channels/{cid}/review')
    assert result.status_code==200 and result.json()['items'][0]['hidden']==1
    assert not result.json()['channel']['private_active']
    image=request(payment,'GET',f'/channels/{cid}/media/{mid}')
    assert image.status_code==200 and image.content==PNG
    assert image.headers['cache-control']=='no-store'
    assert payment[0].get('/api/community/media/'+mid,headers=payment[1]['bob']).status_code==404


def test_normal_and_subadmin_cannot_use_principal_review(payment):
    cid,pid,mid=channel(payment,True)
    paths=['/channels',f'/channels/{cid}/review',f'/channels/{cid}/posts/{pid}/comments',f'/channels/{cid}/media/{mid}']
    for path in paths:
        assert payment[0].get('/api/community/admin'+path).status_code==401
        assert request(payment,'GET',path,'bob').status_code==403
    with payment[2].db_connect() as c:c.execute("UPDATE users SET role='subadmin' WHERE user_id='bob'")
    for path in paths:assert request(payment,'GET',path,'bob').status_code==403
    assert request(payment,'GET','/channels/999999/review').status_code==404


def test_channel_list_and_media_binding_do_not_leak_other_files(payment):
    cid,pid,mid=channel(payment,True)
    assert request(payment,'GET','/channels?q=Alice').json()['total']==1
    assert request(payment,'GET','/channels?q=unknown').json()['total']==0
    assert request(payment,'GET','/channels?limit=101').status_code==422
    with payment[2].db_connect() as c:
        other=c.execute("INSERT INTO community_channels(owner_id,name,description,created_at) VALUES ('bob','Otro','',1)").lastrowid
    assert request(payment,'GET',f'/channels/{other}/media/{mid}').status_code==404
    assert request(payment,'GET',f'/channels/{other}/posts/{pid}/comments').status_code==404
    with payment[2].db_connect() as c:c.execute('UPDATE community_posts SET deleted=1 WHERE id=?',(pid,))
    assert request(payment,'GET',f'/channels/{cid}/media/{mid}').status_code==404
    assert request(payment,'GET',f'/channels/{cid}/review').json()['items']==[]


def test_comments_are_read_only_paginated_and_show_blocked_owner(payment):
    cid,pid,_=channel(payment)
    with payment[2].db_connect() as c:
        for i in range(51):c.execute("INSERT INTO community_comments(post_id,user_id,content,created_at) VALUES (?,'alice',?,1)",(pid,str(i)))
    first=request(payment,'GET',f'/channels/{cid}/posts/{pid}/comments').json()
    assert len(first['items'])==50 and first['next']
    second=request(payment,'GET',f"/channels/{cid}/posts/{pid}/comments?before={first['next']}").json()
    assert len(second['items'])==1
    assert request(payment,'POST',f'/channels/{cid}/posts/{pid}/comments',json={'content':'No impersonar'}).status_code==405


def test_feature_flags_still_close_review(payment,monkeypatch):
    cid,_,_=channel(payment)
    monkeypatch.setenv('PROHEAT_COMMUNITY_BUSINESS_ENABLED','false')
    assert request(payment,'GET',f'/channels/{cid}/review').status_code==404
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','false')
    assert request(payment,'GET','/channels').status_code==404
