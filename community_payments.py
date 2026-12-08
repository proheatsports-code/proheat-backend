"""PayPal/card checkout and reviewed bank receipts for the ProHeat tipster plan.
No subscriber collections or automatic disbursements to third-party sellers.
"""
import hashlib
import json
import os
import re
import secrets
import time
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit
import requests
from fastapi import Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

SCHEMA='''
CREATE TABLE IF NOT EXISTS community_payment_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS community_payment_orders(
 id TEXT PRIMARY KEY,user_id TEXT NOT NULL,request_key TEXT NOT NULL,product TEXT NOT NULL,
 method TEXT NOT NULL,mode TEXT NOT NULL,amount_cents INTEGER NOT NULL,currency TEXT NOT NULL,
 days INTEGER NOT NULL,provider_order_id TEXT UNIQUE,capture_id TEXT UNIQUE,state TEXT NOT NULL,
 subscription_id INTEGER UNIQUE,created_at INTEGER NOT NULL,updated_at INTEGER NOT NULL,
 snapshot TEXT NOT NULL,review_note TEXT NOT NULL DEFAULT '',review_actor TEXT,
 UNIQUE(user_id,request_key,method,mode));
CREATE TABLE IF NOT EXISTS community_payment_events(
 event_id TEXT PRIMARY KEY,order_id TEXT NOT NULL,event_type TEXT NOT NULL,created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS community_payment_proofs(
 id TEXT PRIMARY KEY,order_id TEXT NOT NULL,user_id TEXT NOT NULL,filename TEXT UNIQUE NOT NULL,
 mime TEXT NOT NULL,size INTEGER NOT NULL,created_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS community_payment_orders_user ON community_payment_orders(user_id,created_at);
'''
class OrderIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    request_key:uuid.UUID
    product:str=Field(default='tipster',max_length=40)
class ReviewIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    reason:str=Field(min_length=3,max_length=500)
    funds_received:bool=False
class DecisionIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    approved:bool
class PaymentService:
    def __init__(self,native,ctx):
        self.native=native;self.ctx=ctx;self.db=ctx['db']
        self.proofs=Path(native['DATA_DIR'])/'community_payment_proofs'
    def mode(self):
        from community_business import enabled
        value=os.getenv('PROHEAT_COMMUNITY_PAYMENTS_MODE','off').lower()
        return value if enabled() and value in {'mock','sandbox','live'} else 'off'
    def marked_test(self):
        db=Path(self.native['DB_PATH']).resolve();marker=db.parent/'prueba_comunidad.json'
        try:data=json.loads(marker.read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):return False
        return data=={'tipo':'comunidad_proheat_local_v1','repo':str(Path(self.native['BASE_DIR']).resolve())}
    def allowed(self,request=None):
        mode=self.mode()
        if mode=='off':raise HTTPException(404,'El cobro del canal todavía no está habilitado.')
        if mode=='mock':
            if not self.marked_test():raise HTTPException(503,'El simulador requiere una base local marcada de prueba.')
            if request is not None and (not request.client or request.client.host not in {'127.0.0.1','::1'}):raise HTTPException(403,'El simulador solo admite conexiones locales.')
        else:
            expected='https://api-m.sandbox.paypal.com' if mode=='sandbox' else 'https://api-m.paypal.com'
            if self.native['PAYPAL_API_BASE'].rstrip('/')!=expected:raise HTTPException(503,'El entorno de PayPal no coincide con el checkout del canal.')
        return mode
    def init(self):
        from community_business import enabled
        if not enabled():return
        with self.db(True) as c:
            c.executescript(SCHEMA)
            if not c.execute("SELECT 1 FROM community_payment_meta WHERE key='tipster_price_110_v1'").fetchone():
                c.execute("INSERT INTO community_plans(id,name,monthly_cents,commission_bps,enabled) VALUES (1,'Canal privado ProHeat',11000,0,1) ON CONFLICT(id) DO UPDATE SET monthly_cents=11000,commission_bps=0")
                c.execute("INSERT INTO community_payment_meta VALUES ('tipster_price_110_v1','applied')")
        for key in ('STATIC_DIR','UPLOADS_DIR','VIDEO_UPLOADS_DIR'):
            folder=self.native.get(key)
            if folder and self.proofs.resolve().is_relative_to(Path(folder).resolve()):raise RuntimeError('Los comprobantes del canal deben estar fuera de directorios públicos.')
        self.proofs.mkdir(parents=True,exist_ok=True)
    def paypal(self,method,path,payload=None,request_id=None):
        mode=self.allowed()
        if mode=='mock':raise HTTPException(400,'El simulador no se conecta a PayPal.')
        if not self.native.get('PAYPAL_CLIENT_ID') or not self.native.get('PAYPAL_CLIENT_SECRET'):raise HTTPException(503,'Falta configurar PayPal para este entorno.')
        try:
            token=self.native['paypal_get_access_token']()
            headers={'Authorization':'Bearer '+token,'Content-Type':'application/json','Prefer':'return=representation'}
            if request_id:headers['PayPal-Request-Id']=request_id
            response=requests.request(method,self.native['PAYPAL_API_BASE'].rstrip('/')+path,headers=headers,json=payload,timeout=20)
        except (requests.RequestException,HTTPException):raise HTTPException(502,'No se pudo confirmar la operación con PayPal. Puedes reintentar la misma orden.')
        if response.status_code not in {200,201}:raise HTTPException(502,'PayPal no confirmó la operación. Revisa el estado antes de reintentar.')
        try:return response.json()
        except ValueError:raise HTTPException(502,'La respuesta de PayPal no es válida.')
    def quote(self,c):
        plan=c.execute('SELECT * FROM community_plans WHERE id=1').fetchone()
        if not plan or plan['monthly_cents']<=0:raise HTTPException(409,'La contratación del canal no está disponible temporalmente.')
        return {'product':'tipster','name':plan['name'],'amount_cents':plan['monthly_cents'],'currency':'MXN','days':30,'commission_bps':0,'auto_renew':False}
    def bank(self):
        if self.mode()!='live':return {'clabe':'000000000000000000','test_only':True}
        value=os.getenv('PROHEAT_WEB_PAYMENT_CLABE','').strip()
        if not value:
            try:html=(Path(self.native['STATIC_DIR'])/'premium.html').read_text(encoding='utf-8-sig')
            except OSError:html=''
            match=re.search(r'const\s+CLABE\s*=\s*[\'"](\d{18})[\'"]',html)
            value=match[1] if match else ''
        if not re.fullmatch(r'\d{18}',value):raise HTTPException(503,'No están configurados los datos de transferencia de la web.')
        return {'clabe':value,'test_only':False}
    def order(self,c,oid,uid=None):
        row=c.execute('SELECT * FROM community_payment_orders WHERE id=?',(oid,)).fetchone()
        if not row or (uid is not None and row['user_id']!=uid):raise HTTPException(404,'Orden no disponible.')
        return dict(row)
    def ensure_channel(self,c,uid):
        user=self.ctx['user_exists'](c,uid)
        self.ctx['ensure_profile'](c,dict(user))
        existing=c.execute('SELECT id FROM community_channels WHERE owner_id=?',(uid,)).fetchone()
        if existing:return existing[0]
        profile=c.execute('SELECT display_name FROM community_profiles WHERE user_id=?',(uid,)).fetchone()
        cid=c.execute('INSERT INTO community_channels(owner_id,name,description,monthly_cents,created_at) VALUES (?,?,?,?,?)',
            (uid,('Canal de '+profile[0])[:80],'',0,int(time.time()))).lastrowid
        c.execute('INSERT OR IGNORE INTO community_channel_onboarding(channel_id) VALUES (?)',(cid,))
        return cid
    def channel_destination(self,c,uid):
        from community_business import active
        row=c.execute('SELECT id,enabled FROM community_channels WHERE owner_id=?',(uid,)).fetchone()
        if not row:return {'channel_id':None,'next_url':None}
        setup=c.execute('SELECT completed_at FROM community_channel_onboarding WHERE channel_id=?',(row['id'],)).fetchone()
        url='/comunidad/?canal='+str(row['id'])
        if setup and setup[0] is None:url+='&configurar=1'
        return {'channel_id':row['id'],'next_url':url if row['enabled'] and active(c,uid,'tipster') else None}
    def public(self,c,row):
        result={k:row[k] for k in ('id','product','method','mode','amount_cents','currency','days','state','subscription_id','created_at','provider_order_id')}
        if row['subscription_id']:
            sub=c.execute('SELECT starts_at,ends_at,revoked FROM community_subscriptions WHERE id=?',(row['subscription_id'],)).fetchone()
            result['access']=dict(sub) if sub else None
        result['proofs']=[{'id':r['id'],'created_at':r['created_at']} for r in c.execute('SELECT id,created_at FROM community_payment_proofs WHERE order_id=? ORDER BY created_at DESC',(row['id'],))]
        result['review_note']=row['review_note']
        result.update(self.channel_destination(c,row['user_id']))
        return result
    def create(self,p,u,method,request):
        mode=self.allowed(request)
        if p.product!='tipster':raise HTTPException(422,'Este checkout cobra únicamente el plan del tipster, no las suscripciones de sus seguidores.')
        with self.db(True) as c:
            channel=c.execute('SELECT enabled FROM community_channels WHERE owner_id=?',(u['user_id'],)).fetchone()
            if channel and not channel[0]:raise HTTPException(403,'Tu canal está restringido. Contacta a ProHeat antes de realizar otro pago.')
            self.ctx['throttle'](c,u,'channel_order',8,3600)
            key=str(p.request_key)
            old=c.execute('SELECT * FROM community_payment_orders WHERE user_id=? AND request_key=? AND method=? AND mode=?',(u['user_id'],key,method,mode)).fetchone()
            if old:row=dict(old)
            else:
                pending=c.execute("SELECT count(*) FROM community_payment_orders WHERE user_id=? AND state IN ('created','pending','review') AND created_at>?",(u['user_id'],int(time.time())-86400)).fetchone()[0]
                if pending>=5:raise HTTPException(429,'Tienes varias órdenes pendientes. Revisa las existentes antes de crear otra.')
                quote=self.quote(c);oid='phch_'+uuid.uuid4().hex;now=int(time.time())
                c.execute('INSERT INTO community_payment_orders(id,user_id,request_key,product,method,mode,amount_cents,currency,days,state,created_at,updated_at,snapshot) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                          (oid,u['user_id'],key,'tipster',method,mode,quote['amount_cents'],'MXN',30,'created',now,now,json.dumps(quote)))
                row=self.order(c,oid)
        if method=='paypal' and not row['provider_order_id']:
            if mode=='mock':provider={'id':'M'+uuid.uuid4().hex[:16].upper()}
            else:
                payload={'intent':'CAPTURE','purchase_units':[{'reference_id':row['id'],'invoice_id':row['id'],'custom_id':row['id'],
                    'description':'Canal privado ProHeat — 30 días','amount':{'currency_code':'MXN','value':format(Decimal(row['amount_cents'])/100,'.2f')}}],
                    'application_context':{'brand_name':'ProHeat Sports','shipping_preference':'NO_SHIPPING','user_action':'PAY_NOW'}}
                provider=self.paypal('POST','/v2/checkout/orders',payload,hashlib.sha256(('create:'+row['id']).encode()).hexdigest()[:32])
            pid=provider.get('id','')
            if not re.fullmatch(r'[A-Z0-9]{8,64}',pid):raise HTTPException(502,'PayPal no devolvió una orden válida.')
            with self.db(True) as c:
                current=self.order(c,row['id'])
                if not current['provider_order_id']:c.execute('UPDATE community_payment_orders SET provider_order_id=?,updated_at=? WHERE id=?',(pid,int(time.time()),row['id']))
                elif current['provider_order_id']!=pid and mode!='mock':raise HTTPException(409,'La orden requiere conciliación.')
                row=self.order(c,row['id'])
        with self.db() as c:return self.public(c,row)
    def verify(self,row,data,completed=False):
        if not isinstance(data,dict):raise HTTPException(502,'La respuesta de PayPal no es válida.')
        units=data.get('purchase_units')
        if not isinstance(units,list) or len(units)!=1 or data.get('id')!=row['provider_order_id'] or data.get('intent')!='CAPTURE':raise HTTPException(409,'La orden de PayPal no corresponde al producto comprado.')
        unit=units[0]
        if not isinstance(unit,dict):raise HTTPException(502,'La respuesta de PayPal no es válida.')
        if any(unit.get(k)!=row['id'] for k in ('reference_id','custom_id','invoice_id')):raise HTTPException(409,'La referencia del pago no coincide.')
        self.amount(row,unit.get('amount',{}))
        if not completed:return None
        captures=unit.get('payments',{}).get('captures',[])
        if data.get('status')!='COMPLETED' or len(captures)!=1 or captures[0].get('status')!='COMPLETED':return None
        cap=captures[0];self.amount(row,cap.get('amount',{}))
        if not re.fullmatch(r'[A-Z0-9]{8,64}',cap.get('id','')):raise HTTPException(409,'La captura no tiene un identificador válido.')
        return cap['id']
    @staticmethod
    def amount(row,data):
        try:amount=Decimal(str(data['value']))
        except (KeyError,InvalidOperation,TypeError):raise HTTPException(409,'El importe del pago no es válido.')
        if not amount.is_finite() or amount*100!=row['amount_cents'] or data.get('currency_code')!=row['currency']:raise HTTPException(409,'El importe o la moneda del pago no coincide.')
    def fulfill(self,oid,capture,actor,reason):
        with self.db(True) as c:
            row=self.order(c,oid)
            if row['subscription_id']:
                sub=c.execute('SELECT revoked FROM community_subscriptions WHERE id=?',(row['subscription_id'],)).fetchone()
                if row['state']=='completed' and sub and not sub[0]:self.ensure_channel(c,row['user_id'])
                return self.public(c,row)
            if row['state'] in {'refunded','reversed','rejected','cancelled'}:raise HTTPException(409,'La orden ya no permite activar acceso.')
            if capture and c.execute('SELECT 1 FROM community_payment_orders WHERE capture_id=? AND id!=?',(capture,oid)).fetchone():raise HTTPException(409,'Esta captura ya se utilizó.')
            now=int(time.time())
            start=now
            # Extend contiguous coverage, including prepaid renewals; a future isolated
            # grant must never prevent today's paying user from getting access now.
            for grant in c.execute("SELECT starts_at,ends_at FROM community_subscriptions WHERE user_id=? AND kind='tipster' AND revoked=0 AND ends_at>? ORDER BY starts_at,ends_at",(row['user_id'],now)):
                if grant['starts_at']>start:break
                start=max(start,grant['ends_at'])
            end=start+row['days']*86400
            source=('bank_' if row['method']=='transfer' else 'paypal_')+row['mode']
            snapshot=json.loads(row['snapshot']);snapshot['payment_order']=oid
            sid=c.execute('INSERT INTO community_subscriptions(user_id,kind,starts_at,ends_at,source,reason,actor,created_at,plan_snapshot) VALUES (?,\'tipster\',?,?,?,?,?,?,?)',
                (row['user_id'],start,end,source,reason,actor,now,json.dumps(snapshot))).lastrowid
            self.ensure_channel(c,row['user_id'])
            c.execute("UPDATE community_payment_orders SET state='completed',capture_id=?,subscription_id=?,updated_at=?,review_note=?,review_actor=? WHERE id=?",(capture,sid,now,reason,actor,oid))
            c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(actor,'channel_payment_activated',oid,reason,now))
            return self.public(c,self.order(c,oid))
    def capture(self,oid,u,request):
        mode=self.allowed(request)
        with self.db() as c:
            row=self.order(c,oid,u['user_id'])
            if row['mode']!=mode or row['method']!='paypal':raise HTTPException(409,'La orden pertenece a otro método o entorno.')
            if row['subscription_id']:return self.public(c,row)
            if row['state'] in {'cancelled','rejected','refunded','reversed'}:raise HTTPException(409,'La orden está cerrada.')
        if mode=='mock':raise HTTPException(400,'Confirma el resultado con los botones del simulador.')
        remote=self.paypal('GET','/v2/checkout/orders/'+row['provider_order_id']);self.verify(row,remote)
        cid=self.verify(row,remote,True)
        if not cid and remote.get('status')=='APPROVED':
            remote=self.paypal('POST','/v2/checkout/orders/'+row['provider_order_id']+'/capture',{},hashlib.sha256(('capture:'+oid).encode()).hexdigest()[:32])
            remote=self.paypal('GET','/v2/checkout/orders/'+row['provider_order_id'])
            cid=self.verify(row,remote,True)
        if cid:return self.fulfill(oid,cid,'paypal','Pago confirmado por PayPal')
        with self.db(True) as c:
            c.execute("UPDATE community_payment_orders SET state='pending',updated_at=? WHERE id=? AND subscription_id IS NULL AND state IN ('created','pending')",(int(time.time()),oid))
            return self.public(c,self.order(c,oid))
    def webhook(self,body):
        if self.mode() not in {'sandbox','live'}:return False
        self.allowed();typ=body.get('event_type','');resource=body.get('resource',{});row=None
        oid=resource.get('supplementary_data',{}).get('related_ids',{}).get('order_id')
        with self.db() as c:
            if oid:row=c.execute('SELECT * FROM community_payment_orders WHERE provider_order_id=?',(oid,)).fetchone()
            if not row and typ in {'PAYMENT.CAPTURE.REFUNDED','PAYMENT.CAPTURE.REVERSED'}:
                cid=resource.get('id') if typ.endswith('REVERSED') else None
                for link in resource.get('links',[]):
                    parsed=urlsplit(link.get('href',''));match=re.fullmatch(r'/v2/payments/captures/([A-Z0-9]{8,64})',parsed.path)
                    if link.get('rel')=='up' and parsed.hostname in {'api.paypal.com','api-m.paypal.com','api.sandbox.paypal.com','api-m.sandbox.paypal.com'} and match:cid=match[1]
                if cid:row=c.execute('SELECT * FROM community_payment_orders WHERE capture_id=?',(cid,)).fetchone()
            if not row:return False
            row=dict(row)
            if row['mode']!=self.mode():raise HTTPException(409,'El webhook corresponde a otro entorno.')
            if c.execute('SELECT 1 FROM community_payment_events WHERE event_id=?',(body.get('id',''),)).fetchone():return True
        if typ=='PAYMENT.CAPTURE.COMPLETED':
            remote=self.paypal('GET','/v2/checkout/orders/'+row['provider_order_id']);cid=self.verify(row,remote,True)
            if cid and resource.get('id')==cid:self.fulfill(row['id'],cid,'paypal_webhook','Pago confirmado por webhook de PayPal')
            else:raise HTTPException(409,'La captura del webhook no está completada o no coincide.')
        elif typ in {'PAYMENT.CAPTURE.REFUNDED','PAYMENT.CAPTURE.REVERSED'}:
            remote=self.paypal('GET','/v2/payments/captures/'+str(row['capture_id']))
            if remote.get('id')!=row['capture_id'] or remote.get('status') not in {'REFUNDED','PARTIALLY_REFUNDED','REVERSED','DECLINED','FAILED'}:raise HTTPException(409,'La devolución o reversión necesita revisión.')
            with self.db(True) as c:
                if row['subscription_id']:c.execute('UPDATE community_subscriptions SET revoked=1 WHERE id=?',(row['subscription_id'],))
                c.execute('UPDATE community_payment_orders SET state=?,updated_at=?,review_note=? WHERE id=?',('refunded' if typ.endswith('REFUNDED') else 'reversed',int(time.time()),'Devolución/reversión: revisar con administración',row['id']))
        else:return True
        with self.db(True) as c:c.execute('INSERT OR IGNORE INTO community_payment_events VALUES (?,?,?,?)',(body.get('id') or hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest(),row['id'],typ,int(time.time())))
        return True


def install(app,native,ctx):
    service=PaymentService(native,ctx);native['_community_payment_service']=service
    app.router.add_event_handler('startup',service.init)
    actor=ctx['actor'];db=ctx['db']
    def buyer(request:Request,u=Depends(actor)):
        service.allowed(request);return u
    def payment_admin(u=Depends(actor)):
        from community_business import enabled
        if not enabled():raise HTTPException(404,'Cobros del canal no habilitados.')
        if u.get('role')!='superadmin':raise HTTPException(403,'Solo el administrador principal revisa estos cobros.')
        return u
    @app.get('/comunidad/canal/pago/',include_in_schema=False)
    def checkout_page():
        if service.mode()=='off':raise HTTPException(404,'Checkout del canal no habilitado.')
        return FileResponse(Path(native['STATIC_DIR'])/'comunidad/checkout.html',headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'self'; script-src 'self' https://www.paypal.com https://www.paypalobjects.com; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://*.paypal.com https://*.paypalobjects.com; frame-src https://*.paypal.com; connect-src 'self' https://*.paypal.com; object-src 'none'; base-uri 'self'; frame-ancestors 'self'"})
    @app.get('/api/community/payments/checkout')
    def config(request:Request,u=Depends(buyer)):
        mode=service.allowed(request)
        with db(True) as c:
            channel=c.execute('SELECT enabled FROM community_channels WHERE owner_id=?',(u['user_id'],)).fetchone()
            if channel and not channel[0]:raise HTTPException(403,'Tu canal está restringido. Contacta a ProHeat antes de realizar otro pago.')
            quote=service.quote(c)
            from community_business import active
            private_active=active(c,u['user_id'],'tipster')
            if private_active:service.ensure_channel(c,u['user_id'])
            destination=service.channel_destination(c,u['user_id'])
        return {**quote,**destination,'private_active':private_active,'mode':mode,'client_id':native['PAYPAL_CLIENT_ID'] if mode!='mock' else '',
                'paypal_configured':bool(native['PAYPAL_CLIENT_ID'] and native['PAYPAL_CLIENT_SECRET']) if mode!='mock' else True,
                'transfer':service.bank(),'name':u['name'],'recipient':'ProHeat Sports'}
    @app.post('/api/community/payments/orders/{method}')
    def create(method:str,p:OrderIn,request:Request,u=Depends(buyer)):
        if method not in {'paypal','transfer'}:raise HTTPException(404)
        return service.create(p,u,method,request)
    @app.get('/api/community/payments/orders')
    def mine(u=Depends(buyer)):
        with db() as c:return [service.public(c,dict(r)) for r in c.execute('SELECT * FROM community_payment_orders WHERE user_id=? ORDER BY created_at DESC LIMIT 50',(u['user_id'],))]
    @app.post('/api/community/payments/orders/{oid}/capture')
    def capture(oid:str,request:Request,u=Depends(buyer)):return service.capture(oid,u,request)
    @app.post('/api/community/payments/orders/{oid}/simulate')
    def simulate(oid:str,p:DecisionIn,request:Request,u=Depends(buyer)):
        if service.allowed(request)!='mock':raise HTTPException(404)
        with db() as c:
            row=service.order(c,oid,u['user_id'])
            if row['mode']!='mock' or row['method']!='paypal':raise HTTPException(409)
        if p.approved:return service.fulfill(oid,'T'+hashlib.sha256(oid.encode()).hexdigest()[:16].upper(),u['user_id'],'Simulación local: no se cobró dinero')
        with db(True) as c:
            c.execute("UPDATE community_payment_orders SET state='cancelled' WHERE id=? AND subscription_id IS NULL",(oid,))
            return service.public(c,service.order(c,oid))
    @app.post('/api/community/payments/orders/{oid}/proof')
    async def upload(oid:str,request:Request,file:UploadFile=File(...),u=Depends(buyer)):
        with db() as c:
            row=service.order(c,oid,u['user_id'])
            if row['method']!='transfer' or row['mode']!=service.mode() or row['state'] not in {'created','review'}:raise HTTPException(409,'La orden no admite comprobantes.')
        data=await file.read(5*1024*1024+1);await file.close()
        if len(data)>5*1024*1024:raise HTTPException(413,'El comprobante supera 5 MB.')
        if data.startswith(b'%PDF-'):mime,ext='application/pdf','.pdf'
        elif data.startswith(b'\x89PNG\r\n\x1a\n'):mime,ext='image/png','.png'
        elif data.startswith(b'\xff\xd8\xff'):mime,ext='image/jpeg','.jpg'
        else:raise HTTPException(415,'Sube un comprobante PDF, PNG o JPG.')
        proof=uuid.uuid4().hex;filename=proof+ext;target=service.proofs/filename
        try:
            with db(True) as c:
                ctx['throttle'](c,u,'channel_proof',5,3600)
                row=service.order(c,oid,u['user_id'])
                if row['state'] not in {'created','review'}:raise HTTPException(409,'La orden ya fue revisada.')
                count=c.execute('SELECT count(*) FROM community_payment_proofs WHERE order_id=?',(oid,)).fetchone()[0]
                if count>=3:raise HTTPException(429,'Máximo tres comprobantes por orden.')
                used=c.execute('SELECT coalesce(sum(size),0) FROM community_payment_proofs WHERE user_id=?',(u['user_id'],)).fetchone()[0]
                total=c.execute('SELECT coalesce(sum(size),0) FROM community_payment_proofs').fetchone()[0]
                if used+len(data)>100*1024*1024 or total+len(data)>500*1024*1024:raise HTTPException(413,'El almacenamiento de comprobantes requiere revisión administrativa.')
                with target.open('xb') as output:output.write(data)
                c.execute('INSERT INTO community_payment_proofs VALUES (?,?,?,?,?,?,?)',(proof,oid,u['user_id'],filename,mime,len(data),int(time.time())))
                c.execute("UPDATE community_payment_orders SET state='review',updated_at=? WHERE id=?",(int(time.time()),oid))
                return service.public(c,service.order(c,oid))
        except BaseException:target.unlink(missing_ok=True);raise
    @app.get('/api/community/payments/proofs/{pid}')
    def proof(pid:str,u=Depends(actor)):
        from community_business import enabled
        if not enabled():raise HTTPException(404)
        with db() as c:row=c.execute('SELECT * FROM community_payment_proofs WHERE id=?',(pid,)).fetchone()
        if not row or (row['user_id']!=u['user_id'] and u.get('role')!='superadmin'):raise HTTPException(404)
        return FileResponse(service.proofs/row['filename'],media_type=row['mime'],filename='comprobante-'+pid+Path(row['filename']).suffix,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
    @app.get('/api/community/payments/admin/orders')
    def admin_orders(u=Depends(payment_admin)):
        with db() as c:return [dict(service.public(c,dict(r)),user_id=r['user_id']) for r in c.execute('SELECT * FROM community_payment_orders ORDER BY created_at DESC LIMIT 100')]
    @app.post('/api/community/payments/admin/orders/{oid}/{action}')
    def review(oid:str,action:str,p:ReviewIn,u=Depends(payment_admin)):
        if action not in {'approve','reject'}:raise HTTPException(404)
        with db() as c:
            row=service.order(c,oid)
            if row['method']!='transfer' or row['state'] not in {'review','completed'}:raise HTTPException(409,'Solo se revisan transferencias con comprobante.')
        if action=='approve':
            if not p.funds_received:raise HTTPException(422,'Confirma la recepción de los fondos; subir un comprobante no prueba el pago.')
            return service.fulfill(oid,None,u['user_id'],p.reason)
        with db(True) as c:
            c.execute("UPDATE community_payment_orders SET state='rejected',review_note=?,review_actor=?,updated_at=? WHERE id=? AND subscription_id IS NULL",(p.reason,u['user_id'],int(time.time()),oid))
            return service.public(c,service.order(c,oid))
    return service
