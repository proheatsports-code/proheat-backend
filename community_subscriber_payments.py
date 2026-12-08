"""Direct creator payments. Links are never fetched; payment approval is manual."""
import io
import ipaddress
import json
import re
import secrets
import time
from urllib.parse import urlsplit
from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt
import community_business as business

SCHEMA = '''
CREATE TABLE IF NOT EXISTS community_creator_payment_settings (
 channel_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0,
 external_url TEXT NOT NULL DEFAULT '', transfer_enabled INTEGER NOT NULL DEFAULT 0,
 bank TEXT NOT NULL DEFAULT '', beneficiary TEXT NOT NULL DEFAULT '', clabe TEXT NOT NULL DEFAULT '',
 instructions TEXT NOT NULL DEFAULT '', updated_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS community_creator_payment_requests (
 id TEXT PRIMARY KEY, channel_id INTEGER NOT NULL, user_id TEXT NOT NULL,
 method TEXT NOT NULL, status TEXT NOT NULL, amount_cents INTEGER NOT NULL, days INTEGER NOT NULL,
 currency TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '', instructions_snapshot TEXT NOT NULL,
 proof BLOB, proof_mime TEXT, created_at INTEGER NOT NULL, submitted_at INTEGER,
 reviewed_at INTEGER, reviewer TEXT, reason TEXT NOT NULL DEFAULT '', subscription_id INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS community_creator_payment_open
 ON community_creator_payment_requests(channel_id,user_id) WHERE status IN ('draft','pending');
CREATE INDEX IF NOT EXISTS community_creator_payment_channel
 ON community_creator_payment_requests(channel_id,created_at);
'''

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

class Settings(Strict):
    enabled: bool = False
    external_url: str = Field(default='', max_length=1000)
    transfer_enabled: bool = False
    bank: str = Field(default='', max_length=100)
    beneficiary: str = Field(default='', max_length=180)
    clabe: str = Field(default='', max_length=18)
    instructions: str = Field(default='', max_length=700)
    amount_cents: StrictInt = Field(ge=100, le=100000000)

class Start(Strict):
    method: str

class Submit(Strict):
    reference: str = Field(min_length=3, max_length=200)

class Review(Strict):
    decision: str
    reason: str = Field(min_length=3, max_length=500)

def checked_url(value):
    if not value:return ''
    try:
        p=urlsplit(value)
        if p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443):raise ValueError()
        h=p.hostname.lower().rstrip('.')
        if '.' not in h or h=='localhost' or h.endswith(('.localhost','.local','.internal')):raise ValueError()
        if any(ch.isspace() or ord(ch)<32 for ch in value) or '\\' in value:raise ValueError()
        try:
            addr=ipaddress.ip_address(h)
        except ValueError:addr=None
        if addr and not addr.is_global:raise ValueError()
    except ValueError:raise HTTPException(422,'Usa un enlace HTTPS público, sin usuario ni contraseña.')
    return value

def valid_clabe(value):
    return bool(re.fullmatch(r'\d{18}',value)) and (10-sum(int(n)*[3,7,1][i%3]%10 for i,n in enumerate(value[:17]))%10)%10==int(value[-1])

def install(app,native,ctx):
    db=ctx['db'];actor=ctx['actor']
    def init():
        if ctx['enabled']():
            with db() as c:c.executescript(SCHEMA)
    app.router.add_event_handler('startup',init)

    def user(u=Depends(actor)):
        if not business.enabled():raise HTTPException(404,'Canales no habilitados.')
        return u

    def audit(c,u,action,target,reason):
        c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',
                  (u['user_id'],action,str(target),reason,int(time.time())))

    def channel(c,cid,u,manage=False,available=False):
        ch=c.execute('SELECT * FROM community_channels WHERE id=?',(cid,)).fetchone()
        if not ch:raise HTTPException(404,'Canal no disponible.')
        principal=u.get('role')=='superadmin'
        if manage:
            if ch['owner_id']!=u['user_id'] and not principal:raise HTTPException(403,'Solo el propietario o administrador principal.')
        elif ctx['blocked'](c,u['user_id'],ch['owner_id']):raise HTTPException(404,'Canal no disponible.')
        suspended=c.execute('SELECT suspended FROM community_user_state WHERE user_id=?',(ch['owner_id'],)).fetchone()
        live=bool(ch['enabled'] and business.active(c,ch['owner_id'],'tipster') and not(suspended and suspended[0]))
        if available and not live:raise HTTPException(409,'El canal no tiene acceso privado vigente.')
        return ch

    def setting(c,cid):
        r=c.execute('SELECT * FROM community_creator_payment_settings WHERE channel_id=?',(cid,)).fetchone()
        return dict(r) if r else {'channel_id':cid,'enabled':False,'external_url':'','transfer_enabled':False,'bank':'','beneficiary':'','clabe':'','instructions':''}

    def payment(c,rid,u,manage=False):
        r=c.execute('SELECT * FROM community_creator_payment_requests WHERE id=?',(rid,)).fetchone()
        if not r:raise HTTPException(404,'Solicitud no encontrada.')
        ch=channel(c,r['channel_id'],u,manage=manage)
        if not manage and r['user_id']!=u['user_id'] and ch['owner_id']!=u['user_id'] and u.get('role')!='superadmin':raise HTTPException(404,'Solicitud no encontrada.')
        return r,ch

    def result(r):
        d={k:r[k] for k in ('id','channel_id','user_id','method','status','amount_cents','days','currency','reference','created_at','submitted_at','reviewed_at','reason','subscription_id')}
        d['has_proof']=bool(r['proof']);return d

    @app.get('/comunidad/suscripciones/',include_in_schema=False)
    def page():
        if not ctx['enabled']():raise HTTPException(404)
        return FileResponse(native['STATIC_DIR']/'comunidad/subscriber-payments.html',headers={'Cache-Control':'no-store','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'self'"})

    @app.get('/api/community/creator-payments/channels/{cid}/settings')
    def get_settings(cid:int,u=Depends(user)):
        with db() as c:
            ch=channel(c,cid,u,manage=True);return {**setting(c,cid),'amount_cents':ch['monthly_cents'],'days':30,'currency':'MXN'}

    @app.put('/api/community/creator-payments/channels/{cid}/settings')
    def save_settings(cid:int,p:Settings,u=Depends(user)):
        p.external_url=checked_url(p.external_url)
        if p.transfer_enabled and (not p.bank or not p.beneficiary or not valid_clabe(p.clabe)):
            raise HTTPException(422,'Escribe banco, beneficiario y una CLABE de 18 dígitos válida.')
        if p.enabled and not(p.external_url or p.transfer_enabled):raise HTTPException(422,'Configura al menos un método de pago.')
        with db(True) as c:
            channel(c,cid,u,manage=True,available=p.enabled);ctx['throttle'](c,u,'creator_settings',15)
            c.execute('''INSERT INTO community_creator_payment_settings VALUES (?,?,?,?,?,?,?,?,?)
              ON CONFLICT(channel_id) DO UPDATE SET enabled=excluded.enabled,external_url=excluded.external_url,
              transfer_enabled=excluded.transfer_enabled,bank=excluded.bank,beneficiary=excluded.beneficiary,
              clabe=excluded.clabe,instructions=excluded.instructions,updated_at=excluded.updated_at''',
              (cid,int(p.enabled),p.external_url,int(p.transfer_enabled),p.bank,p.beneficiary,p.clabe,p.instructions,int(time.time())))
            c.execute('UPDATE community_channels SET monthly_cents=? WHERE id=?',(p.amount_cents,cid))
            audit(c,u,'creator_payment_settings',cid,'Métodos de cobro actualizados; datos bancarios omitidos del historial.')
        return {'ok':True}

    @app.get('/api/community/creator-payments/channels/{cid}/offer')
    def offer(cid:int,u=Depends(user)):
        with db() as c:
            ch=channel(c,cid,u,available=True);s=setting(c,cid)
            if not s['enabled']:raise HTTPException(409,'El propietario todavía no habilita sus cobros.')
            return {'channel_id':cid,'name':ch['name'],'amount_cents':ch['monthly_cents'],'currency':'MXN','days':30,
                    'external':bool(s['external_url']),'external_host':urlsplit(s['external_url']).hostname if s['external_url'] else None,
                    'transfer':bool(s['transfer_enabled']),'manual_approval':True}

    @app.post('/api/community/creator-payments/channels/{cid}/requests')
    def start(cid:int,p:Start,u=Depends(user)):
        if p.method not in ('external','transfer'):raise HTTPException(422,'Método inválido.')
        with db(True) as c:
            ch=channel(c,cid,u,available=True);s=setting(c,cid)
            if ch['owner_id']==u['user_id']:raise HTTPException(422,'El propietario no se suscribe a su propio canal.')
            if not s['enabled'] or not s['external_url' if p.method=='external' else 'transfer_enabled']:raise HTTPException(409,'Método no disponible.')
            if ch['monthly_cents']<100:raise HTTPException(409,'El propietario debe configurar un precio válido.')
            ctx['throttle'](c,u,'creator_start',20)
            r=c.execute("SELECT * FROM community_creator_payment_requests WHERE channel_id=? AND user_id=? AND status IN ('draft','pending')",(cid,u['user_id'])).fetchone()
            if r and r['method']!=p.method:raise HTTPException(409,'Cancela la solicitud abierta antes de cambiar el método.')
            if not r:
                snap={k:s[k] for k in ('external_url','bank','beneficiary','clabe','instructions')}
                rid='sub_'+secrets.token_hex(16)
                c.execute('''INSERT INTO community_creator_payment_requests
                (id,channel_id,user_id,method,status,amount_cents,days,currency,instructions_snapshot,created_at)
                VALUES (?,?,?,?,'draft',?,30,'MXN',?,?)''',(rid,cid,u['user_id'],p.method,ch['monthly_cents'],json.dumps(snap),int(time.time())))
                audit(c,u,'creator_request_created',rid,'Solicitud sin confirmar pago.')
                r=c.execute('SELECT * FROM community_creator_payment_requests WHERE id=?',(rid,)).fetchone()
            snap=json.loads(r['instructions_snapshot']);d=result(r)
            d['payment_url']=snap['external_url'] if r['method']=='external' else None
            if r['method']=='transfer':d['bank_details']={k:snap[k] for k in ('bank','beneficiary','clabe','instructions')}
            return d

    @app.get('/api/community/creator-payments/requests')
    def requests(cid:int|None=None,offset:int=Query(0,ge=0),limit:int=Query(30,ge=1,le=100),u=Depends(user)):
        with db() as c:
            if cid is not None:channel(c,cid,u,manage=True);where='r.channel_id=?';args=[cid]
            else:where='r.user_id=?';args=[u['user_id']]
            rows=c.execute('SELECT r.*,p.display_name FROM community_creator_payment_requests r LEFT JOIN community_profiles p ON p.user_id=r.user_id WHERE '+where+' ORDER BY r.created_at DESC,r.id DESC LIMIT ? OFFSET ?',args+[limit,offset]).fetchall()
            return {'items':[{**result(r),'display_name':r['display_name'] or r['user_id']} for r in rows], 'next':offset+limit if len(rows)==limit else None}

    @app.put('/api/community/creator-payments/requests/{rid}/proof')
    async def proof(rid:str,request:Request,u=Depends(user)):
        # Authenticate/authorize before consuming or decoding an upload.
        with db() as c:
            r,_=payment(c,rid,u)
            if r['user_id']!=u['user_id'] or r['status']!='draft':raise HTTPException(409,'Solo puedes adjuntar a tu solicitud sin enviar.')
        raw=await request.body()
        if not raw or len(raw)>5*1024*1024:raise HTTPException(413,'Comprobante máximo 5 MB.')
        from PIL import Image, ImageOps
        try:
            with Image.open(io.BytesIO(raw)) as image:
                if image.format not in ('PNG','JPEG') or image.width*image.height>20000000:raise ValueError()
                image.load();image=ImageOps.exif_transpose(image).convert('RGB');buf=io.BytesIO();image.save(buf,format='JPEG',quality=90)
                clean=buf.getvalue()
                if len(clean)>5*1024*1024:raise ValueError()
        except Exception:raise HTTPException(422,'Adjunta una imagen PNG o JPG válida de hasta 20 megapíxeles.')
        with db(True) as c:
            r,_=payment(c,rid,u)
            if r['user_id']!=u['user_id'] or r['status']!='draft':raise HTTPException(409,'Solicitud ya enviada.')
            ctx['throttle'](c,u,'creator_proof',10)
            c.execute('UPDATE community_creator_payment_requests SET proof=?,proof_mime=? WHERE id=?',(clean,'image/jpeg',rid))
        return {'ok':True}

    @app.get('/api/community/creator-payments/requests/{rid}/proof')
    def read_proof(rid:str,u=Depends(user)):
        with db() as c:
            r,_=payment(c,rid,u)
            if not r['proof']:raise HTTPException(404)
            return Response(bytes(r['proof']),media_type=r['proof_mime'],headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Content-Disposition':'inline; filename=comprobante.jpg'})

    @app.post('/api/community/creator-payments/requests/{rid}/submit')
    def submit(rid:str,p:Submit,u=Depends(user)):
        with db(True) as c:
            r,_=payment(c,rid,u)
            if r['user_id']!=u['user_id']:raise HTTPException(403)
            if r['status']!='draft':raise HTTPException(409,'La solicitud ya fue enviada o cerrada.')
            channel(c,r['channel_id'],u,available=True)
            if r['method']=='transfer' and not r['proof']:raise HTTPException(422,'Adjunta el comprobante de transferencia.')
            c.execute("UPDATE community_creator_payment_requests SET status='pending',reference=?,submitted_at=? WHERE id=?",(p.reference,int(time.time()),rid))
            audit(c,u,'creator_payment_submitted',rid,'Pendiente de verificar los fondos; sin activar acceso.')
        return {'ok':True,'status':'pending','access_activated':False}

    @app.post('/api/community/creator-payments/requests/{rid}/cancel')
    def cancel(rid:str,u=Depends(user)):
        with db(True) as c:
            r,_=payment(c,rid,u)
            if r['user_id']!=u['user_id']:raise HTTPException(403)
            if r['status'] not in ('draft','pending'):raise HTTPException(409,'Solicitud cerrada.')
            c.execute("UPDATE community_creator_payment_requests SET status='cancelled',proof=NULL,proof_mime=NULL WHERE id=?",(rid,))
            audit(c,u,'creator_request_cancelled',rid,'Cancelación sin activar acceso.')
        return {'ok':True}

    @app.post('/api/community/creator-payments/requests/{rid}/review')
    def review(rid:str,p:Review,u=Depends(user)):
        if p.decision not in ('approve','reject'):raise HTTPException(422,'Decisión inválida.')
        with db(True) as c:
            r,ch=payment(c,rid,u,manage=True)
            if r['user_id']==u['user_id']:raise HTTPException(403,'No puedes aprobar tu propio pago.')
            if r['status']!='pending':raise HTTPException(409,'Solicitud ya resuelta o sin enviar.')
            now=int(time.time());sid=None
            if p.decision=='approve':
                channel(c,ch['id'],u,manage=True,available=True)
                target=ctx['user_exists'](c,r['user_id'])
                sus=c.execute('SELECT suspended FROM community_user_state WHERE user_id=?',(r['user_id'],)).fetchone()
                if (sus and sus[0]) or ctx['blocked'](c,r['user_id'],ch['owner_id']):raise HTTPException(409,'El suscriptor no tiene acceso disponible.')
                prior=c.execute("SELECT MAX(ends_at) FROM community_subscriptions WHERE kind='subscriber' AND channel_id=? AND user_id=? AND revoked=0",(ch['id'],r['user_id'])).fetchone()[0]
                start=max(now,prior or now);end=start+r['days']*86400
                snapshot=json.dumps({'creator_payment_request':rid,'amount_cents':r['amount_cents'],'currency':r['currency'],'days':r['days'],'method':r['method']})
                sid=c.execute('''INSERT INTO community_subscriptions(user_id,kind,channel_id,starts_at,ends_at,source,reason,actor,created_at,plan_snapshot)
                VALUES (?,'subscriber',?,?,?,'creator_manual',?,?,?,?)''',(r['user_id'],ch['id'],start,end,p.reason,u['user_id'],now,snapshot)).lastrowid
            status='approved' if p.decision=='approve' else 'rejected'
            c.execute('UPDATE community_creator_payment_requests SET status=?,reviewed_at=?,reviewer=?,reason=?,subscription_id=? WHERE id=?',(status,now,u['user_id'],p.reason,sid,rid))
            audit(c,u,'creator_payment_'+status,rid,p.reason)
            return {'ok':True,'status':status,'subscription_id':sid}
