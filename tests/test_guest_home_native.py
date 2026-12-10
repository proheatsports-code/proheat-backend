"""Guest discovery with the actual native backend and sessions."""
from test_community import env, post


def test_guest_feed_in_native_app_and_write_routes_remain_authenticated(env):
    old=post(env,'admin',content='Oficial anterior')
    new=post(env,'alice',content='Publicación nueva')
    client=env[0]
    r=client.get('/api/community/public-feed')
    assert r.status_code==200,r.text
    assert [p['id'] for p in r.json()['items']]==[new['id'],old['id']]
    assert r.json()['items'][1]['is_official']
    assert client.get('/api/community/me').status_code==401
    assert client.post('/api/community/posts',json={'content':'Sin sesión','sport':'football'}).status_code==401
    assert client.post('/api/community/posts/'+str(new['id'])+'/comments',json={'content':'Sin sesión'}).status_code==401
    assert 'set-cookie' not in r.headers


def test_guest_feed_remains_disabled_when_community_disabled(env,monkeypatch):
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','false')
    assert env[0].get('/api/community/public-feed').status_code==404
