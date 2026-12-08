"""Monetization contracts using real native sessions; no financial operations."""
import time
import pytest
from test_community import env,req,post,upload

@pytest.fixture
def business(env,monkeypatch):
    monkeypatch.setenv('PROHEAT_COMMUNITY_BUSINESS_ENABLED','true')
    monkeypatch.setenv('PROHEAT_INTERNAL_SERVICE_KEY','local-service-test-key')
    return env

def b(e,method,path,user='alice',**kw):return req(e,method,'/business'+path,user,**kw)
def plan(e):
    r=b(e,'PUT','/admin/plan','admin',json={'name':'Plan local configurable','monthly_cents':12345,'commission_bps':0,'enabled':True});assert r.status_code==200,r.text

def grant(e,user='alice',kind='tipster',cid=None,start=None,end=None):
    now=int(time.time());r=b(e,'POST','/admin/subscriptions','admin',json={'user_id':user,'kind':kind,'channel_id':cid,'starts_at':start or now-10,'ends_at':end or now+3600,'reason':'Prueba local sin cargos'})
    assert r.status_code==200,r.text;assert r.json()['money_collected'] is False;return r.json()['id']

def channel(e):
    plan(e);grant(e);r=b(e,'POST','/channel',json={'name':'Canal Alice','monthly_cents':9876});assert r.status_code==200,r.text;return r.json()['id']
def premium(e,user='alice'):return b(e,'GET','/me',user).json()['benefits']

def test_default_off_and_no_self_activation(env):
    assert b(env,'GET','/me').status_code==404

def test_only_superadmin_sets_prices_grants_ads_and_branding(business):
    for path in ('/admin/state','/admin/campaigns/1/metrics'):assert b(business,'GET',path).status_code==403
    assert b(business,'PUT','/admin/plan',json={'name':'Fake','monthly_cents':1,'commission_bps':0}).status_code==403
    assert b(business,'POST','/admin/subscriptions',json={'user_id':'alice','kind':'tipster','starts_at':1,'ends_at':2000000000,'reason':'fake'}).status_code==403

def test_free_channel_no_privileges_and_plan_snapshot(business):
    r=b(business,'POST','/channel',json={'name':'Canal gratuito'});assert r.status_code==200
    assert not r.json()['private_active'] and premium(business)['create_quinielas']
    cid=channel(business);s=grant(business,'bob','subscriber',cid)
    for who in ('alice','bob'):
        p=premium(business,who);assert p['premium_web'] and p['create_quinielas'] and not p['commercial_branding']
        assert business[0].get('/auth/me',headers=business[1][who]).json()['role']=='user'
    state=b(business,'GET','/admin/state','admin').json();assert all(x['source']=='test_manual' for x in state['subscriptions'])
    assert 'subscriber_monthly_cents' in state['subscriptions'][0]['plan_snapshot']
    assert business[0].get('/membership/bob').json()['membership']=='active'
    assert business[0].get('/api/data/general',headers=business[1]['bob']).status_code==200
    assert business[0].get('/api/data/general',headers=business[1]['carol']).status_code==403
    assert business[0].get('/api/data/general').status_code==401

def test_expiry_revocation_future_and_independent_membership_union(business):
    cid=channel(business);sub=grant(business,'bob','subscriber',cid)
    grant(business,'bob',start=int(time.time())+1000,end=int(time.time())+2000)
    assert premium(business,'bob')['create_quinielas']
    assert b(business,'DELETE',f'/admin/subscriptions/{sub}','admin').status_code==200
    assert premium(business,'bob')['create_quinielas']
    assert not premium(business,'bob')['premium_web']
    m=business[2];c=m.db_connect();c.execute('UPDATE users SET membership_end=? WHERE user_id=?',('2099-01-01T00:00:00+00:00','bob'));c.commit();c.close()
    assert premium(business,'bob')['premium_web'] and premium(business,'bob')['create_quinielas']
    grant(business,'bob',end=int(time.time())-1,start=int(time.time())-100)
    assert premium(business,'bob')['create_quinielas']

def test_multiple_sources_do_not_cancel_each_other(business):
    cid=channel(business);sub=grant(business,'bob','subscriber',cid);own=grant(business,'bob')
    b(business,'DELETE',f'/admin/subscriptions/{sub}','admin')
    assert premium(business,'bob')['create_quinielas']
    b(business,'DELETE',f'/admin/subscriptions/{own}','admin');assert premium(business,'bob')['create_quinielas']
    assert not premium(business,'bob')['premium_web']

def test_private_content_cannot_leak_via_feed_direct_comments_or_media(business):
    cid=channel(business);grant(business,'bob','subscriber',cid);media=upload(business).json()['id']
    p=post(business,channel_id=cid,media_id=media);pid=p['id']
    for who in ('alice','bob','carol'):
        assert all(x['id']!=pid for x in req(business,'GET','/posts',who).json()['items'])
    assert b(business,'GET',f'/channels/{cid}/posts','bob').json()['items'][0]['id']==pid
    for path in (f'/posts/{pid}',f'/posts/{pid}/comments','/media/'+media):assert req(business,'GET',path,'carol').status_code==404
    assert req(business,'PUT',f'/posts/{pid}/save','carol',json={'active':True}).status_code==404
    assert req(business,'POST','/posts','bob',json={'content':'injection','channel_id':cid}).status_code==403
    assert b(business,'GET',f'/channels/{cid}/members','bob').status_code==403
    assert req(business,'GET','/media/'+media,'bob').status_code==200
    state=b(business,'GET','/admin/state','admin').json();sub=next(s for s in state['subscriptions'] if s['user_id']=='bob');b(business,'DELETE',f"/admin/subscriptions/{sub['id']}",'admin')
    assert req(business,'GET','/media/'+media,'bob').status_code==404
    assert b(business,'GET',f'/channels/{cid}/posts','bob').status_code==403
    assert req(business,'GET',f'/posts/{pid}').status_code==200

def test_branding_is_separate_scoped_and_revocable(business):
    channel(business);now=int(time.time())
    r=b(business,'POST','/admin/branding','admin',json={'user_id':'alice','scope':'quiniela:7','starts_at':now-1,'ends_at':now+100,'reason':'Extra de prueba'});assert r.status_code==200
    for scope,yes in [('all',False),('quiniela:7',True),('quiniela:8',False)]:
        r=business[0].post('/auth/internal/community-benefits',headers={'X-Proheat-Service-Key':'local-service-test-key'},json={'user_id':'alice','scope':scope});assert r.status_code==200;assert r.json()['commercial_branding']==yes
    assert business[0].post('/auth/internal/community-benefits',json={'user_id':'alice'}).status_code==403
    b(business,'DELETE',f"/admin/branding/{b(business,'GET','/admin/state','admin').json()['branding'][0]['id']}",'admin')
    assert not premium(business)['commercial_branding']

def test_pick_original_immutable_with_public_corrections(business):
    p=post(business,pick={'event':'Local vs Away','market':'Ganador','selection':'Local','odds':1.9,'units':2,'event_at':int(time.time())+10000})
    assert req(business,'DELETE',f"/posts/{p['id']}").status_code==409
    r=b(business,'POST',f"/picks/{p['id']}/corrections",json={'note':'Aclaración pública'});assert r.status_code==200
    updated=req(business,'GET',f"/posts/{p['id']}").json();assert updated['pick']==p['pick'];assert updated['corrections'][0]['note']=='Aclaración pública'
    assert b(business,'POST',f"/picks/{p['id']}/corrections",'bob',json={'note':'Forged'}).status_code==403

def campaign(e,**kw):
    now=int(time.time());p={'title':'Campaña ProHeat','content':'Invitación patrocinada','url':'https://www.proheatsports.com/','sport':'','starts_at':now-10,'ends_at':now+1000,'cap':1,'period_hours':24,'paused':False,**kw}
    r=b(e,'POST','/admin/campaigns','admin',json=p);assert r.status_code==200,r.text;return r.json()['id'],p

def test_campaign_reservations_targeting_idempotence_metrics_hide_and_report(business):
    cid,p=campaign(business,sport='basketball')
    assert b(business,'GET','/advertisement?sport=football').json() is None
    ad=b(business,'GET','/advertisement?sport=basketball').json();assert ad['label'].startswith('Publicidad')
    assert b(business,'GET','/advertisement?sport=basketball').json() is None
    receipt={'delivery_id':ad['delivery_id']}
    assert b(business,'POST','/advertisement/view','bob',json=receipt).status_code==410
    for _ in range(2):assert b(business,'POST','/advertisement/view',json=receipt).status_code==200
    for _ in range(2):assert b(business,'POST','/advertisement/click',json=receipt).status_code==200
    m=b(business,'GET',f'/admin/campaigns/{cid}/metrics','admin').json();assert (m['reach'],m['impressions'],m['clicks'])==(1,1,1)
    assert b(business,'POST','/advertisement/report',json=receipt).status_code==200
    reports=req(business,'GET','/admin/reports','admin').json();assert reports[0]['kind']=='campaign' and reports[0]['target']['content']==p['content']
    assert b(business,'GET','/advertisement?sport=basketball').json() is None

def test_campaign_pause_dates_link_and_auth(business):
    cid,p=campaign(business);p['paused']=True
    assert b(business,'PUT',f'/admin/campaigns/{cid}','admin',json=p).status_code==200
    assert b(business,'GET','/advertisement').json() is None
    p['url']='javascript:alert(1)';assert b(business,'PUT',f'/admin/campaigns/{cid}','admin',json=p).status_code==422
    business[0].post('/auth/logout',headers=business[1]['alice']);assert b(business,'GET','/me').status_code==401

def test_premium_video_native_cookie_rechecks_entitlement_and_logout(business):
    plan(business);sid=grant(business)
    m=business[2];(m.VIDEO_UPLOADS_DIR/'paid.mp4').write_bytes(b'test-media-only')
    with m.db_connect() as c:
        c.execute('INSERT INTO video_picks(video_id,title,description,video_filename,video_url,created_at,updated_at) VALUES (?,?,?,?,?,?,?)',('paid','Paid','Test','paid.mp4','/videos/paid.mp4',m.iso_now(),m.iso_now()))
    assert business[0].get('/videos/paid.mp4').status_code==401
    r=business[0].get('/api/data/videopicks',headers=business[1]['alice']);assert r.status_code==200
    assert 'HttpOnly' in r.headers['set-cookie'] and 'Path=/videos/' in r.headers['set-cookie']
    assert business[0].get('/videos/paid.mp4').status_code==200
    b(business,'DELETE',f'/admin/subscriptions/{sid}','admin')
    assert business[0].get('/videos/paid.mp4').status_code==403
    grant(business);assert business[0].get('/videos/paid.mp4').status_code==200
    business[0].post('/auth/logout',headers=business[1]['alice']);assert business[0].get('/videos/paid.mp4').status_code==401

def test_personal_and_channel_grants_do_not_touch_native_membership_dates(business):
    m=business[2]
    with m.db_connect() as c:before=tuple(c.execute('SELECT role,membership_start,membership_end FROM users WHERE user_id=?',('alice',)).fetchone())
    channel(business)
    with m.db_connect() as c:after=tuple(c.execute('SELECT role,membership_start,membership_end FROM users WHERE user_id=?',('alice',)).fetchone())
    assert before==after

def test_linked_auth_survives_expiry_without_granting_premium_or_admin(business):
    token=business[1]['alice']['Authorization'][7:]
    h={'X-Proheat-Service-Key':'local-service-test-key'}
    r=business[0].post('/auth/internal/validate-session',headers=h,json={'token':token});assert r.status_code==200
    assert premium(business)['create_quinielas'] and not premium(business)['premium_web']
    with business[2].db_connect() as c:c.execute("UPDATE users SET status='suspended' WHERE user_id='alice'")
    assert business[0].post('/auth/internal/validate-session',headers=h,json={'token':token}).status_code==403
