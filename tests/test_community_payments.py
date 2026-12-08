"""No real PayPal calls, bank transfers or charges. Native sessions and isolated DB."""
import copy,json,time,uuid
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from test_community import env,PNG
from community_payments import PaymentService

@pytest.fixture
def payment(env,monkeypatch):
    client,tokens,m,tmp=env
    monkeypatch.setenv('PROHEAT_COMMUNITY_BUSINESS_ENABLED','true')
    monkeypatch.setenv('PROHEAT_COMMUNITY_PAYMENTS_MODE','mock')
    (tmp/'prueba_comunidad.json').write_text(json.dumps({'tipo':'comunidad_proheat_local_v1','repo':str(m.BASE_DIR.resolve())}),encoding='utf-8-sig')
    svc=m._community_payment_service;svc.init()
    with m.db_connect() as c:c.execute('UPDATE community_plans SET enabled=1 WHERE id=1')
    with TestClient(m.app,client=('127.0.0.1',50000)) as local:
        yield local,tokens,m,tmp,svc,monkeypatch

def req(e,method,path,user='alice',**kw):return e[0].request(method,'/api/community/payments'+path,headers=e[1][user],**kw)
def order(e,method='paypal',user='alice',**changes):
    r=req(e,'POST','/orders/'+method,user,json={'request_key':str(uuid.uuid4()),**changes});assert r.status_code==200,r.text;return r.json()
def simulate(e,o,approved=True,user='alice'):
    return req(e,'POST',f"/orders/{o['id']}/simulate",user,json={'approved':approved})
def rows(e,sql,*args):
    with e[2].db_connect() as c:return c.execute(sql,args).fetchall()
def proof(e,o,user='alice',data=PNG):
    return req(e,'POST',f"/orders/{o['id']}/proof",user,files={'file':('receipt.png',data,'application/octet-stream')})

def test_checkout_default_off_and_native_premium_routes_unchanged(env):
    assert env[0].get('/comunidad/canal/pago/').status_code==404
    assert env[0].get('/api/community/payments/checkout',headers=env[1]['alice']).status_code==404
    assert any(getattr(r,'path',None)=='/paypal/create-order' for r in env[2].app.routes)

def test_price_product_commission_and_mode_are_server_controlled(payment):
    r=req(payment,'GET','/checkout');assert r.status_code==200,r.text
    cfg=r.json();assert (cfg['amount_cents'],cfg['currency'],cfg['days'],cfg['commission_bps'])==(11000,'MXN',30,0)
    assert cfg['transfer']['clabe']=='000000000000000000' and cfg['transfer']['test_only']
    for extra in ({'amount_cents':1},{'user_id':'bob'},{'currency':'USD'}):
        assert req(payment,'POST','/orders/paypal',json={'request_key':str(uuid.uuid4()),**extra}).status_code==422
    assert req(payment,'POST','/orders/paypal',json={'request_key':str(uuid.uuid4()),'product':'subscriber'}).status_code==422
    assert payment[0].put('/api/community/business/admin/plan',headers=payment[1]['admin'],json={'name':'Commission','monthly_cents':11000,'commission_bps':1}).status_code==422

def test_simulator_never_contacts_paypal_and_is_idempotent(payment,monkeypatch):
    monkeypatch.setattr('requests.request',lambda *a,**k:pytest.fail('Unexpected provider call'))
    key=str(uuid.uuid4());o=order(payment,request_key=key)
    assert order(payment,request_key=key)['id']==o['id']
    r=simulate(payment,o);assert r.status_code==200,r.text;s=r.json();sid=s['subscription_id']
    again=simulate(payment,o).json();assert again['subscription_id']==sid and again['access']==s['access']
    assert len(rows(payment,'SELECT * FROM community_subscriptions'))==1
    assert rows(payment,'SELECT source FROM community_subscriptions')[0][0]=='paypal_mock'
    assert not rows(payment,'SELECT * FROM paypal_payments')
    me=payment[0].get('/api/community/business/me',headers=payment[1]['alice']).json()['benefits'];assert me['premium_web'] and me['create_quinielas']
    with payment[2].db_connect() as c:assert c.execute("SELECT role,membership_end FROM users WHERE user_id='alice'").fetchone()[0]=='user'

def test_cancellation_no_access_and_wrong_account_no_activation(payment):
    o=order(payment)
    assert simulate(payment,o,user='bob').status_code==404
    r=simulate(payment,o,False);assert r.status_code==200 and r.json()['state']=='cancelled'
    assert simulate(payment,o).status_code==409
    assert not rows(payment,'SELECT * FROM community_subscriptions')
    assert req(payment,'POST',f"/orders/{o['id']}/capture",'bob',json={}).status_code==404

def test_renewal_extends_only_once(payment):
    first=simulate(payment,order(payment)).json();second=simulate(payment,order(payment)).json()
    assert second['access']['starts_at']==first['access']['ends_at']
    assert second['access']['ends_at']-first['access']['ends_at']==30*86400

def test_mock_requires_marked_db_and_local_peer(payment):
    payment[3].joinpath('prueba_comunidad.json').unlink()
    assert req(payment,'GET','/checkout').status_code==503
    payment[3].joinpath('prueba_comunidad.json').write_text(json.dumps({'tipo':'comunidad_proheat_local_v1','repo':str(payment[2].BASE_DIR.resolve())}))
    with TestClient(payment[2].app,client=('203.0.113.7',50000)) as remote:
        assert remote.get('/api/community/payments/checkout',headers=payment[1]['alice']).status_code==403

def test_receipts_private_pending_and_admin_confirmation(payment):
    o=order(payment,'transfer');assert proof(payment,o).status_code==200
    assert not rows(payment,'SELECT * FROM community_subscriptions')
    pid=rows(payment,'SELECT id FROM community_payment_proofs')[0][0]
    assert req(payment,'GET','/proofs/'+pid,'bob').status_code==404
    assert req(payment,'GET','/proofs/'+pid,'alice').status_code==200
    assert req(payment,'GET','/proofs/'+pid,'admin').status_code==200
    url=f"/admin/orders/{o['id']}/approve"
    assert req(payment,'POST',url,'bob',json={'reason':'Fake','funds_received':True}).status_code==403
    assert req(payment,'POST',url,'admin',json={'reason':'Review','funds_received':False}).status_code==422
    r=req(payment,'POST',url,'admin',json={'reason':'Funds checked in test','funds_received':True});assert r.status_code==200,r.text
    assert r.json()['state']=='completed'
    again=req(payment,'POST',url,'admin',json={'reason':'Retry','funds_received':True}).json();assert again['subscription_id']==r.json()['subscription_id']
    assert len(rows(payment,'SELECT * FROM community_subscriptions'))==1

def test_receipt_rejection_limits_format_and_unauthenticated_preparse(payment):
    o=order(payment,'transfer');assert proof(payment,o,data=b'<svg>bad</svg>').status_code==415
    assert proof(payment,o,data=b'%PDF-'+b'x'*90000).status_code==200
    assert req(payment,'POST',f"/admin/orders/{o['id']}/reject",'admin',json={'reason':'Receipt not verified'}).status_code==200
    assert not rows(payment,'SELECT * FROM community_subscriptions')
    assert req(payment,'POST',f"/admin/orders/{o['id']}/approve",'admin',json={'reason':'Retry','funds_received':True}).status_code==409
    r=payment[0].post(f"/api/community/payments/orders/{o['id']}/proof",content=b'not multipart',headers={'content-type':'multipart/form-data; boundary=missing'})
    assert r.status_code==401

def remote_order(o,status='COMPLETED',capstatus='COMPLETED'):
    amount={'currency_code':'MXN','value':f"{o['amount_cents']/100:.2f}"}
    return {'id':o['provider_order_id'],'intent':'CAPTURE','status':status,'purchase_units':[{'reference_id':o['id'],'invoice_id':o['id'],'custom_id':o['id'],'amount':amount,'payments':{'captures':[{'id':'CAPTURE12345678901','status':capstatus,'amount':amount.copy()}]}}]}

@pytest.fixture
def sandbox(payment,monkeypatch):
    monkeypatch.setenv('PROHEAT_COMMUNITY_PAYMENTS_MODE','sandbox');m=payment[2];monkeypatch.setitem(m.__dict__,'PAYPAL_API_BASE','https://api-m.sandbox.paypal.com')
    svc=payment[4];calls=[];state={'remote':None}
    def provider(method,path,payload=None,request_id=None):
        calls.append((method,path,payload,request_id))
        if method=='POST' and path=='/v2/checkout/orders':return {'id':'ORDER123456789012'}
        if method=='GET' and path.startswith('/v2/payments/captures/'):return {'id':'CAPTURE12345678901','status':'REFUNDED'}
        if method=='POST':state['remote']['status']='COMPLETED';return state['remote']
        return state['remote']
    monkeypatch.setattr(svc,'paypal',provider)
    return payment,calls,state

def test_paypal_capture_validates_server_snapshot_and_reconciles(sandbox):
    e,calls,state=sandbox;o=order(e);state['remote']=remote_order(o,'APPROVED')
    r=req(e,'POST',f"/orders/{o['id']}/capture",json={});assert r.status_code==200,r.text
    assert r.json()['state']=='completed' and len(rows(e,'SELECT * FROM community_subscriptions'))==1
    assert calls[0][2]['purchase_units'][0]['amount']['value']=='110.00'
    assert len(calls[0][3])==32 and len(next(x[3] for x in calls if x[1].endswith('/capture')))==32
    before=len(calls);assert req(e,'POST',f"/orders/{o['id']}/capture",json={}).status_code==200;assert len(calls)==before

@pytest.mark.parametrize('change',['amount','currency','reference','product','captures'])
def test_paypal_mismatches_do_not_grant_access(sandbox,change):
    e,calls,state=sandbox;o=order(e);data=remote_order(o)
    if change=='amount':data['purchase_units'][0]['amount']['value']='1.00'
    if change=='currency':data['purchase_units'][0]['amount']['currency_code']='USD'
    if change=='reference':data['purchase_units'][0]['invoice_id']='other'
    if change=='product':data['intent']='AUTHORIZE'
    if change=='captures':data['purchase_units'][0]['payments']['captures'][0]['amount']['value']='1.00'
    state['remote']=data
    assert req(e,'POST',f"/orders/{o['id']}/capture",json={}).status_code==409
    assert not rows(e,'SELECT * FROM community_subscriptions')

def test_paypal_pending_does_not_activate(sandbox):
    e,calls,state=sandbox;o=order(e);state['remote']=remote_order(o,'COMPLETED','PENDING')
    r=req(e,'POST',f"/orders/{o['id']}/capture",json={});assert r.status_code==200 and r.json()['state']=='pending'
    assert not rows(e,'SELECT * FROM community_subscriptions')

def test_shared_verified_webhook_grants_once_and_refund_revokes_only_its_grant(sandbox,monkeypatch):
    e,calls,state=sandbox;m=e[2];o=order(e);state['remote']=remote_order(o)
    monkeypatch.setitem(m.__dict__,'PAYPAL_WEBHOOK_ID','test-webhook');monkeypatch.setitem(m.__dict__,'verify_paypal_webhook',lambda headers,body:True)
    body={'id':'EVENT1','event_type':'PAYMENT.CAPTURE.COMPLETED','resource':{'id':'CAPTURE12345678901','supplementary_data':{'related_ids':{'order_id':o['provider_order_id']}}}}
    for _ in range(2):assert e[0].post('/paypal/webhook',json=body).status_code==200
    assert len(rows(e,'SELECT * FROM community_subscriptions'))==1
    refund={'id':'EVENT2','event_type':'PAYMENT.CAPTURE.REFUNDED','resource':{'id':'REFUND1234567890','links':[{'rel':'up','href':'https://api-m.sandbox.paypal.com/v2/payments/captures/CAPTURE12345678901'}]}}
    assert e[0].post('/paypal/webhook',json=refund).status_code==200
    assert rows(e,'SELECT revoked FROM community_subscriptions')[0][0]==1
    assert rows(e,'SELECT state FROM community_payment_orders')[0][0]=='refunded'
    assert e[0].post('/paypal/webhook',json={**body,'id':'EVENT3'}).status_code==200
    assert len(rows(e,'SELECT * FROM community_subscriptions'))==1 and rows(e,'SELECT revoked FROM community_subscriptions')[0][0]==1
    monkeypatch.setitem(m.__dict__,'verify_paypal_webhook',lambda headers,body:False)
    assert e[0].post('/paypal/webhook',json=body).status_code==400

def test_paypal_environment_mismatch_and_simulator_disabled_in_sandbox(payment,monkeypatch):
    o=order(payment);monkeypatch.setenv('PROHEAT_COMMUNITY_PAYMENTS_MODE','sandbox')
    assert req(payment,'GET','/checkout').status_code==503
    monkeypatch.setitem(payment[2].__dict__,'PAYPAL_API_BASE','https://api-m.sandbox.paypal.com')
    assert simulate(payment,o).status_code==404

def test_native_capture_cannot_consume_channel_or_foreign_order(payment,monkeypatch):
    o=order(payment);m=payment[2]
    monkeypatch.setitem(m.__dict__,'paypal_get_access_token',lambda:pytest.fail('Must reject before provider call'))
    assert payment[0].post('/paypal/capture-order/'+o['provider_order_id'],headers=payment[1]['alice']).status_code==404
    m.save_paypal_payment(user_id='alice',order_id='NATIVEORDER1234567',amount='110.00',currency='MXN',status='created',raw_payload={})
    assert payment[0].post('/paypal/capture-order/NATIVEORDER1234567',headers=payment[1]['bob']).status_code==403
    assert not rows(payment,'SELECT * FROM community_subscriptions')

def test_three_prepaid_renewals_extend_contiguous_coverage(payment):
    results=[simulate(payment,order(payment)).json() for _ in range(3)]
    assert results[2]['access']['ends_at']-results[0]['access']['starts_at']==90*86400

def test_isolated_future_grant_does_not_delay_paid_access_today(payment):
    now=int(time.time())
    with payment[2].db_connect() as c:
        c.execute("INSERT INTO community_subscriptions(user_id,kind,starts_at,ends_at,source,reason,actor,created_at) VALUES ('alice','tipster',?,?, 'test_manual','Future grant','admin',?)",(now+100*86400,now+130*86400,now))
    result=simulate(payment,order(payment)).json()
    assert result['access']['starts_at']<=int(time.time())
    assert payment[0].get('/api/community/business/me',headers=payment[1]['alice']).json()['benefits']['create_quinielas']
