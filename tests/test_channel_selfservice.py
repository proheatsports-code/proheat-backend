"""Pay, provision and enter: no manual catalog enablement or account-role changes."""
import pytest
from test_community_payments import env,payment,sandbox,req,order,simulate,rows,remote_order,proof


def test_catalog_enabled_flag_never_blocks_customer_checkout(payment):
    with payment[2].db_connect() as c:c.execute('UPDATE community_plans SET enabled=0 WHERE id=1')
    quote=req(payment,'GET','/checkout');assert quote.status_code==200,quote.text
    assert quote.json()['amount_cents']==11000
    assert order(payment)['amount_cents']==11000
    assert not rows(payment,'SELECT * FROM community_channels')


def test_confirmed_payment_atomically_creates_private_channel_and_profile(payment):
    with payment[2].db_connect() as c:c.execute("DELETE FROM community_profiles WHERE user_id='alice'")
    o=order(payment);assert o['channel_id'] is None
    r=simulate(payment,o);assert r.status_code==200,r.text;data=r.json()
    channel=rows(payment,"SELECT * FROM community_channels WHERE owner_id='alice'")[0]
    assert data['channel_id']==channel['id']
    assert data['next_url']==f"/comunidad/?canal={channel['id']}&configurar=1"
    assert channel['name']=='Canal de Alice' and channel['monthly_cents']==0
    info=payment[0].get(f"/api/community/business/channels/{channel['id']}",headers=payment[1]['alice']).json()
    assert info['private_active'] and info['can_enter'] and info['needs_setup']
    again=simulate(payment,o).json();assert again['channel_id']==data['channel_id']
    assert len(rows(payment,'SELECT * FROM community_channels'))==1
    assert len(rows(payment,'SELECT * FROM community_subscriptions'))==1
    assert rows(payment,"SELECT role,membership_end FROM users WHERE user_id='alice'")[0][0]=='user'
    assert req(payment,'GET','/checkout').json()['private_active'] is True


def test_existing_channel_name_description_and_price_are_preserved(payment):
    with payment[2].db_connect() as c:
        c.execute("INSERT INTO community_channels(owner_id,name,description,monthly_cents,created_at) VALUES ('alice','Proheta','Mi comunidad',14900,1)")
    result=simulate(payment,order(payment)).json()
    ch=rows(payment,"SELECT * FROM community_channels WHERE owner_id='alice'")[0]
    assert (ch['name'],ch['description'],ch['monthly_cents'])==('Proheta','Mi comunidad',14900)
    assert result['next_url']==f"/comunidad/?canal={ch['id']}"
    assert len(rows(payment,'SELECT * FROM community_channels'))==1


def test_personalization_finishes_onboarding_and_post_targets_are_private(payment):
    data=simulate(payment,order(payment)).json();cid=data['channel_id']
    r=payment[0].post('/api/community/business/channel',headers=payment[1]['alice'],json={'name':'Canal personalizado','description':'Deportes','monthly_cents':12000})
    assert r.status_code==200,r.text;assert not r.json()['needs_setup']
    assert req(payment,'GET','/checkout').json()['next_url']==f'/comunidad/?canal={cid}'
    p=payment[0].post('/api/community/posts',headers=payment[1]['alice'],json={'content':'Solo miembros','channel_id':cid});assert p.status_code==200,p.text
    assert payment[0].get('/api/community/posts/'+str(p.json()['id']),headers=payment[1]['bob']).status_code==404
    assert payment[0].get(f'/api/community/business/channels/{cid}/posts',headers=payment[1]['bob']).status_code==403


def test_cancelled_and_unconfirmed_transfer_never_create_a_private_channel(payment):
    assert simulate(payment,order(payment),False).json()['state']=='cancelled'
    o=order(payment,'transfer');assert proof(payment,o).status_code==200
    assert not rows(payment,'SELECT * FROM community_channels')
    assert not rows(payment,'SELECT * FROM community_subscriptions')
    r=req(payment,'POST',f"/admin/orders/{o['id']}/approve",'admin',json={'reason':'Funds confirmed in test','funds_received':True})
    assert r.status_code==200 and r.json()['channel_id']


def test_failed_channel_provision_rolls_back_payment_and_license(payment,monkeypatch):
    o=order(payment)
    def fail(c,uid):raise RuntimeError('Test failure during provision')
    monkeypatch.setattr(payment[4],'ensure_channel',fail)
    with pytest.raises(RuntimeError):simulate(payment,o)
    assert not rows(payment,'SELECT * FROM community_subscriptions')
    assert rows(payment,'SELECT state FROM community_payment_orders')[0][0]=='created'
    assert not rows(payment,'SELECT * FROM community_channels')


def test_existing_paid_user_with_no_channel_is_repaired_without_another_charge(payment):
    data=simulate(payment,order(payment)).json();cid=data['channel_id']
    with payment[2].db_connect() as c:
        c.execute('DELETE FROM community_channel_onboarding WHERE channel_id=?',(cid,))
        c.execute('DELETE FROM community_channels WHERE id=?',(cid,))
    quote=req(payment,'GET','/checkout').json()
    assert quote['private_active'] and quote['channel_id']
    assert len(rows(payment,'SELECT * FROM community_payment_orders'))==1
    assert len(rows(payment,'SELECT * FROM community_subscriptions'))==1


def test_moderation_restriction_is_never_removed_by_renewal(payment):
    data=simulate(payment,order(payment)).json()
    with payment[2].db_connect() as c:c.execute('UPDATE community_channels SET enabled=0 WHERE id=?',(data['channel_id'],))
    assert req(payment,'GET','/checkout').status_code==403
    assert req(payment,'POST','/orders/paypal',json={'request_key':'00000000-0000-0000-0000-000000000005'}).status_code==403
    assert rows(payment,'SELECT enabled FROM community_channels')[0][0]==0
