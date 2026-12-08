"""Channels, test subscriptions and ProHeat campaigns. No payment capture or settlement."""
import json
import os
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit
from fastapi import Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

SCHEMA = '''
CREATE TABLE IF NOT EXISTS community_plans (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, monthly_cents INTEGER NOT NULL,
 commission_bps INTEGER NOT NULL, branding_monthly_cents INTEGER NOT NULL DEFAULT 0, currency TEXT NOT NULL DEFAULT 'MXN', enabled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS community_channel_onboarding(channel_id INTEGER PRIMARY KEY,completed_at INTEGER);
CREATE TABLE IF NOT EXISTS community_channels (
 id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
 description TEXT NOT NULL, monthly_cents INTEGER NOT NULL DEFAULT 0, currency TEXT NOT NULL DEFAULT 'MXN',
 enabled INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS community_subscriptions (
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, kind TEXT NOT NULL,
 channel_id INTEGER, starts_at INTEGER NOT NULL, ends_at INTEGER NOT NULL,
 revoked INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL, reason TEXT NOT NULL,
 actor TEXT NOT NULL, created_at INTEGER NOT NULL, plan_snapshot TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS community_subscriptions_user ON community_subscriptions(user_id,ends_at);
CREATE TABLE IF NOT EXISTS community_post_channels (post_id INTEGER PRIMARY KEY, channel_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS community_picks (
 post_id INTEGER PRIMARY KEY, event TEXT NOT NULL, market TEXT NOT NULL, selection TEXT NOT NULL,
 odds REAL NOT NULL, units REAL NOT NULL, event_at INTEGER NOT NULL, published_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS community_pick_corrections (
 id INTEGER PRIMARY KEY AUTOINCREMENT,post_id INTEGER NOT NULL,note TEXT NOT NULL,actor TEXT NOT NULL,created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS community_campaigns (
 id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, content TEXT NOT NULL, url TEXT NOT NULL,
 sport TEXT NOT NULL, starts_at INTEGER NOT NULL, ends_at INTEGER NOT NULL,
 cap INTEGER NOT NULL, period_hours INTEGER NOT NULL, paused INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS community_ad_deliveries (
 id TEXT PRIMARY KEY,campaign_id INTEGER NOT NULL,user_id TEXT NOT NULL,issued_at INTEGER NOT NULL,
 viewed_at INTEGER,clicked_at INTEGER);
CREATE INDEX IF NOT EXISTS community_ad_frequency ON community_ad_deliveries(campaign_id,user_id,viewed_at);
CREATE TABLE IF NOT EXISTS community_ad_hides (campaign_id INTEGER,user_id TEXT,PRIMARY KEY(campaign_id,user_id));
CREATE TABLE IF NOT EXISTS community_branding (
 id INTEGER PRIMARY KEY AUTOINCREMENT,user_id TEXT NOT NULL,scope TEXT NOT NULL,starts_at INTEGER NOT NULL,
 ends_at INTEGER NOT NULL,revoked INTEGER NOT NULL DEFAULT 0,reason TEXT NOT NULL,actor TEXT NOT NULL);
'''

class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid')
class PlanIn(Strict):
    name:str=Field(min_length=3,max_length=60)
    monthly_cents:int=Field(ge=0,le=100000000)
    commission_bps:Literal[0]=0
    branding_monthly_cents:int=Field(default=0,ge=0,le=100000000)
    enabled:bool=False
class ChannelIn(Strict):
    name:str=Field(min_length=3,max_length=80)
    description:str=Field(default='',max_length=700)
    monthly_cents:int=Field(default=0,ge=0,le=100000000)
class GrantIn(Strict):
    user_id:str=Field(min_length=1,max_length=100)
    kind:str
    channel_id:int|None=None
    starts_at:int=Field(ge=1)
    ends_at:int=Field(ge=1)
    reason:str=Field(min_length=3,max_length=500)
class BrandingIn(Strict):
    user_id:str=Field(min_length=1,max_length=100)
    scope:str=Field(default='all',max_length=100)
    starts_at:int=Field(ge=1)
    ends_at:int=Field(ge=1)
    reason:str=Field(min_length=3,max_length=500)
class CampaignIn(Strict):
    title:str=Field(min_length=3,max_length=80)
    content:str=Field(min_length=3,max_length=1500)
    url:str=Field(max_length=500)
    sport:str=''
    starts_at:int=Field(ge=1)
    ends_at:int=Field(ge=1)
    cap:int=Field(default=1,ge=1,le=10)
    period_hours:int=Field(default=24,ge=1,le=720)
    paused:bool=True
class EventIn(Strict):
    delivery_id:str=Field(min_length=1,max_length=100)
class CorrectionIn(Strict):
    note:str=Field(min_length=3,max_length=1000)
class LookupIn(Strict):
    user_id:str=Field(min_length=1,max_length=100)
    scope:str=Field(default='all',max_length=100)


def enabled():return os.getenv('PROHEAT_COMMUNITY_BUSINESS_ENABLED','false').lower()=='true' and os.getenv('PROHEAT_COMMUNITY_ENABLED','false').lower()=='true'

def tables_ready(c):return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='community_subscriptions'").fetchone())

def active(c,uid,kind,cid=None):
    now=int(time.time())
    sql='SELECT 1 FROM community_subscriptions WHERE user_id=? AND kind=? AND starts_at<=? AND ends_at>? AND revoked=0'
    args=[uid,kind,now,now]
    if cid is not None:sql+=' AND channel_id=?';args.append(cid)
    return bool(c.execute(sql,args).fetchone())

def channel_access(c,uid,cid):
    r=c.execute('SELECT * FROM community_channels WHERE id=?',(cid,)).fetchone()
    if not r or not r['enabled']:return False
    if uid==r['owner_id']:return True  # owner retains records after plan expires
    return active(c,r['owner_id'],'tipster') and active(c,uid,'subscriber',cid)

def can_read_post(c,uid,pid,moderator=False):
    if not tables_ready(c):return True
    r=c.execute('SELECT channel_id FROM community_post_channels WHERE post_id=?',(pid,)).fetchone()
    if not r:return True
    return enabled() and (moderator or channel_access(c,uid,r[0]))

def benefits(c,uid,native,scope='all'):
    user=c.execute('SELECT * FROM users WHERE user_id=?',(uid,)).fetchone()
    if not user:raise HTTPException(404,'Usuario no encontrado.')
    independent=native['normalize_membership_status'](user['membership_end'])=='active'
    sources=[];now=int(time.time());branding=False
    if enabled() and tables_ready(c):
        for r in c.execute('SELECT * FROM community_subscriptions WHERE user_id=? AND revoked=0 AND starts_at<=? AND ends_at>?',(uid,now,now)).fetchall():
            valid=r['kind']=='tipster'
            if r['kind']=='subscriber':
                ch=c.execute('SELECT owner_id,enabled FROM community_channels WHERE id=?',(r['channel_id'],)).fetchone()
                valid=bool(ch and ch['enabled'] and active(c,ch['owner_id'],'tipster'))
            if valid:sources.append({'id':r['id'],'kind':r['kind'],'ends_at':r['ends_at'],'source':r['source']})
        branding=bool(c.execute('SELECT 1 FROM community_branding WHERE user_id=? AND revoked=0 AND starts_at<=? AND ends_at>? AND (scope=? OR scope=?)',(uid,now,now,'all',scope)).fetchone())
    # Free organization is independent of all paid entitlements.
    profile=c.execute('SELECT 1 FROM community_profiles WHERE user_id=?',(uid,)).fetchone()
    from community_user_moderation import state as connect_state
    may_create=bool(profile) and connect_state(c,uid)=='approved'
    return {'premium_web':independent or bool(sources),'create_quinielas':may_create,'quinielas_free':True,'commercial_branding':branding,
            'advertising_owner':'ProHeat Sports','independent_premium':independent,'sources':sources,
            'payment_mode':'test_manual','checked_at':now}


def install(app,native,ctx):
    db=ctx['db'];actor=ctx['actor'];moderator=ctx['moderator'];admin=ctx['admin']
    def business_actor(u=Depends(actor)):
        if not enabled():raise HTTPException(404,'Canales todavía no habilitados.')
        return u
    def owner_admin(u=Depends(business_actor)):
        if u.get('role')!='superadmin':raise HTTPException(403,'Solo el administrador principal gestiona planes y publicidad.')
        return u
    def audit(c,u,action,target,reason):
        c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(u['user_id'],action,str(target),reason,int(time.time())))
    def interval(start,end):
        if end<=start:raise HTTPException(422,'La fecha final debe ser posterior al inicio.')
    def channel(c,cid,u):
        r=c.execute('SELECT * FROM community_channels WHERE id=?',(cid,)).fetchone()
        if not r or ctx['blocked'](c,u['user_id'],r['owner_id']):raise HTTPException(404,'Canal no disponible.')
        suspended=c.execute('SELECT suspended FROM community_user_state WHERE user_id=?',(r['owner_id'],)).fetchone()
        if suspended and suspended[0] and not admin(u):raise HTTPException(404,'Canal no disponible.')
        d=dict(r);d['private_active']=bool(r['enabled'] and active(c,r['owner_id'],'tipster'))
        d['can_enter']=channel_access(c,u['user_id'],cid) or admin(u)
        d['owner']=ctx['profile'](c,r['owner_id'],u)
        setup=c.execute('SELECT completed_at FROM community_channel_onboarding WHERE channel_id=?',(cid,)).fetchone()
        d['needs_setup']=bool(setup and setup[0] is None)
        return d

    @app.get('/api/community/business/me')
    def my_business(u=Depends(business_actor)):
        with db(True) as c:
            service=native.get('_community_payment_service')
            if service and active(c,u['user_id'],'tipster'):service.ensure_channel(c,u['user_id'])
            return {'benefits':benefits(c,u['user_id'],native),'subscriptions':[dict(r) for r in c.execute('SELECT id,kind,channel_id,starts_at,ends_at,revoked,source,reason FROM community_subscriptions WHERE user_id=? ORDER BY id DESC LIMIT 100',(u['user_id'],))],
                    'plans':[dict(r) for r in c.execute('SELECT * FROM community_plans WHERE enabled=1')],
                    'payment_mode':os.getenv('PROHEAT_COMMUNITY_PAYMENTS_MODE','off'),'channels':[channel(c,r[0],u) for r in c.execute('SELECT id FROM community_channels WHERE owner_id=?',(u['user_id'],))]}

    @app.get('/api/community/business/channels')
    def channels(u=Depends(business_actor)):
        with db() as c:
            result=[]
            for r in c.execute('SELECT id FROM community_channels WHERE enabled=1 ORDER BY id DESC LIMIT 100'):
                try:result.append(channel(c,r[0],u))
                except HTTPException:continue
            return result

    @app.post('/api/community/business/channel')
    def save_channel(p:ChannelIn,u=Depends(business_actor)):
        if not p.name.strip():raise HTTPException(422,'Escribe el nombre del canal.')
        with db(True) as c:
            ctx['throttle'](c,u,'channel',10);ctx['ensure_profile'](c,u)
            if p.monthly_cents and not active(c,u['user_id'],'tipster'):raise HTTPException(403,'Activa el plan de tipster antes de ofrecer el canal privado.')
            c.execute('INSERT INTO community_channels(owner_id,name,description,monthly_cents,created_at) VALUES (?,?,?,?,?) ON CONFLICT(owner_id) DO UPDATE SET name=excluded.name,description=excluded.description,monthly_cents=excluded.monthly_cents',
                      (u['user_id'],p.name.strip(),p.description.strip(),p.monthly_cents,int(time.time())))
            cid=c.execute('SELECT id FROM community_channels WHERE owner_id=?',(u['user_id'],)).fetchone()[0]
            c.execute('UPDATE community_channel_onboarding SET completed_at=? WHERE channel_id=?',(int(time.time()),cid))
            return channel(c,cid,u)

    @app.get('/api/community/business/channels/{cid}')
    def channel_info(cid:int,u=Depends(business_actor)):
        with db() as c:return channel(c,cid,u)

    @app.get('/api/community/business/channels/{cid}/posts')
    def channel_posts(cid:int,before:int=Query(2147483647,ge=1),u=Depends(business_actor)):
        with db() as c:
            ch=channel(c,cid,u)
            if not ch['can_enter']:raise HTTPException(403,'Este canal requiere una suscripción vigente.')
            rows=c.execute('SELECT p.id FROM community_posts p JOIN community_post_channels x ON x.post_id=p.id WHERE x.channel_id=? AND p.id<? ORDER BY p.id DESC LIMIT 12',(cid,before)).fetchall()
            result=[]
            for r in rows:
                try:result.append(ctx['post_row'](c,ctx['get_post'](c,r[0],u,review=admin(u)),u))
                except HTTPException:continue
            return {'items':result,'next':rows[-1][0] if len(rows)==12 else None}

    @app.get('/api/community/business/channels/{cid}/members')
    def members(cid:int,u=Depends(business_actor)):
        with db() as c:
            ch=channel(c,cid,u)
            if ch['owner_id']!=u['user_id'] and not admin(u):raise HTTPException(403)
            return [dict(r) for r in c.execute('SELECT s.id,s.user_id,p.display_name,s.starts_at,s.ends_at,s.revoked,s.source FROM community_subscriptions s LEFT JOIN community_profiles p ON p.user_id=s.user_id WHERE channel_id=? ORDER BY s.id DESC LIMIT 200',(cid,))]

    @app.post('/api/community/business/picks/{pid}/corrections')
    def correct(pid:int,p:CorrectionIn,u=Depends(business_actor)):
        with db(True) as c:
            r=ctx['get_post'](c,pid,u)
            if r['user_id']!=u['user_id'] and not admin(u):raise HTTPException(403)
            if not c.execute('SELECT 1 FROM community_picks WHERE post_id=?',(pid,)).fetchone():raise HTTPException(404)
            ctx['throttle'](c,u,'correction',10)
            c.execute('INSERT INTO community_pick_corrections(post_id,note,actor,created_at) VALUES (?,?,?,?)',(pid,p.note,u['user_id'],int(time.time())))
            audit(c,u,'pick_correction',pid,p.note)
        return {'ok':True}

    @app.get('/api/community/business/admin/state')
    def state(u=Depends(owner_admin)):
        with db() as c:
            return {'plans':[dict(r) for r in c.execute('SELECT * FROM community_plans')],
                    'users':[dict(r) for r in c.execute('SELECT user_id,display_name FROM community_profiles ORDER BY display_name LIMIT 500')],
                    'subscriptions':[dict(r) for r in c.execute('SELECT * FROM community_subscriptions ORDER BY id DESC LIMIT 100')],
                    'branding':[dict(r) for r in c.execute('SELECT * FROM community_branding ORDER BY id DESC LIMIT 100')],
                    'campaigns':[dict(r) for r in c.execute('SELECT * FROM community_campaigns ORDER BY id DESC LIMIT 100')]}

    @app.put('/api/community/business/admin/plan')
    def plan(p:PlanIn,u=Depends(owner_admin)):
        with db(True) as c:
            c.execute('INSERT INTO community_plans(id,name,monthly_cents,commission_bps,branding_monthly_cents,enabled) VALUES (1,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,monthly_cents=excluded.monthly_cents,commission_bps=excluded.commission_bps,branding_monthly_cents=excluded.branding_monthly_cents,enabled=excluded.enabled',(p.name,p.monthly_cents,p.commission_bps,p.branding_monthly_cents,int(p.enabled)))
            audit(c,u,'plan',1,json.dumps(p.model_dump()))
        return {'ok':True,'billing':'Sin cobros automáticos. Tarifas configuradas para pruebas.'}

    @app.post('/api/community/business/admin/subscriptions')
    def grant(p:GrantIn,u=Depends(owner_admin)):
        interval(p.starts_at,p.ends_at)
        if p.kind not in {'tipster','subscriber'}:raise HTTPException(422,'Tipo de acceso inválido.')
        with db(True) as c:
            ctx['user_exists'](c,p.user_id)
            plan=c.execute('SELECT * FROM community_plans WHERE id=1 AND enabled=1').fetchone()
            if not plan:raise HTTPException(409,'Configura y habilita el plan de prueba.')
            if p.kind=='subscriber':
                ch=channel(c,p.channel_id,u)
                if ch['owner_id']==p.user_id:raise HTTPException(422,'El propietario usa su plan de tipster.')
                if not ch['private_active']:raise HTTPException(409,'El tipster no tiene su plan vigente.')
            elif p.channel_id is not None:raise HTTPException(422,'El plan de tipster no lleva un canal.')
            snapshot=dict(plan)
            if p.kind=='subscriber':snapshot['subscriber_monthly_cents']=ch['monthly_cents']
            cur=c.execute('INSERT INTO community_subscriptions(user_id,kind,channel_id,starts_at,ends_at,source,reason,actor,created_at,plan_snapshot) VALUES (?,?,?,?,?,?,?,?,?,?)',
                (p.user_id,p.kind,p.channel_id,p.starts_at,p.ends_at,'test_manual',p.reason,u['user_id'],int(time.time()),json.dumps(snapshot)))
            audit(c,u,'test_subscription',cur.lastrowid,p.reason)
            return {'id':cur.lastrowid,'source':'test_manual','money_collected':False}

    @app.delete('/api/community/business/admin/subscriptions/{sid}')
    def revoke(sid:int,u=Depends(owner_admin)):
        with db(True) as c:
            if not c.execute('SELECT 1 FROM community_subscriptions WHERE id=?',(sid,)).fetchone():raise HTTPException(404)
            c.execute('UPDATE community_subscriptions SET revoked=1 WHERE id=?',(sid,));audit(c,u,'revoke_subscription',sid,'Revocación manual')
        return {'ok':True}

    @app.post('/api/community/business/admin/branding')
    def branding(p:BrandingIn,u=Depends(owner_admin)):
        interval(p.starts_at,p.ends_at)
        if p.scope!='all' and not __import__('re').fullmatch(r'quiniela:[1-9][0-9]*',p.scope):raise HTTPException(422,'Usa all o quiniela:ID.')
        with db(True) as c:
            ctx['user_exists'](c,p.user_id)
            cur=c.execute('INSERT INTO community_branding(user_id,scope,starts_at,ends_at,reason,actor) VALUES (?,?,?,?,?,?)',(p.user_id,p.scope,p.starts_at,p.ends_at,p.reason,u['user_id']))
            audit(c,u,'test_branding',cur.lastrowid,p.reason)
            return {'id':cur.lastrowid,'source':'test_manual','money_collected':False}

    @app.delete('/api/community/business/admin/branding/{bid}')
    def revoke_brand(bid:int,u=Depends(owner_admin)):
        with db(True) as c:
            c.execute('UPDATE community_branding SET revoked=1 WHERE id=?',(bid,));audit(c,u,'revoke_branding',bid,'Revocación manual')
        return {'ok':True}

    @app.post('/auth/internal/community-benefits')
    def internal(p:LookupIn,x_proheat_service_key:str|None=Header(None)):
        from central_identity import validate_service_key
        validate_service_key(x_proheat_service_key)
        with db() as c:return benefits(c,p.user_id,native,p.scope)

    @app.post('/api/community/business/admin/campaigns')
    @app.put('/api/community/business/admin/campaigns/{cid}')
    def campaign(p:CampaignIn,cid:int|None=None,u=Depends(owner_admin)):
        interval(p.starts_at,p.ends_at);url=urlsplit(p.url)
        if url.scheme!='https' or not url.hostname or url.username or url.password:raise HTTPException(422,'Usa un enlace HTTPS válido.')
        if p.sport and p.sport not in ctx['SPORTS']:raise HTTPException(422,'Deporte inválido.')
        values=(p.title,p.content,p.url,p.sport,p.starts_at,p.ends_at,p.cap,p.period_hours,int(p.paused))
        with db(True) as c:
            if cid:
                if not c.execute('SELECT 1 FROM community_campaigns WHERE id=?',(cid,)).fetchone():raise HTTPException(404)
                c.execute('UPDATE community_campaigns SET title=?,content=?,url=?,sport=?,starts_at=?,ends_at=?,cap=?,period_hours=?,paused=? WHERE id=?',values+(cid,))
            else:cid=c.execute('INSERT INTO community_campaigns(title,content,url,sport,starts_at,ends_at,cap,period_hours,paused) VALUES (?,?,?,?,?,?,?,?,?)',values).lastrowid
            audit(c,u,'campaign',cid,p.title)
        return {'id':cid}

    @app.get('/api/community/business/advertisement')
    def advertisement(sport:str='',u=Depends(business_actor)):
        now=int(time.time())
        with db(True) as c:
            ctx['throttle'](c,u,'ad_delivery',30)
            rows=c.execute('SELECT * FROM community_campaigns WHERE paused=0 AND starts_at<=? AND ends_at>? AND (sport=? OR sport=?) ORDER BY id',(now,now,'',sport)).fetchall()
            for r in rows:
                cid=r['id']
                if c.execute('SELECT 1 FROM community_ad_hides WHERE campaign_id=? AND user_id=?',(cid,u['user_id'])).fetchone():continue
                # Reserve a frequency slot for five minutes, so parallel tabs cannot overdeliver.
                n=c.execute('SELECT count(*) FROM community_ad_deliveries WHERE campaign_id=? AND user_id=? AND ((viewed_at IS NOT NULL AND viewed_at>?) OR (viewed_at IS NULL AND issued_at>?))',(cid,u['user_id'],now-r['period_hours']*3600,now-300)).fetchone()[0]
                if n>=r['cap']:continue
                did=secrets.token_urlsafe(24)
                c.execute('INSERT INTO community_ad_deliveries(id,campaign_id,user_id,issued_at) VALUES (?,?,?,?)',(did,cid,u['user_id'],now))
                return {'id':cid,'title':r['title'],'content':r['content'],'url':r['url'],'delivery_id':did,'label':'Publicidad · ProHeat Sports'}
        return None

    @app.post('/api/community/business/advertisement/{event}')
    def ad_event(event:str,p:EventIn,u=Depends(business_actor)):
        if event not in {'view','click','hide','report'}:raise HTTPException(404)
        now=int(time.time())
        with db(True) as c:
            r=c.execute('SELECT d.*,a.cap,a.period_hours,a.starts_at,a.ends_at,a.paused FROM community_ad_deliveries d JOIN community_campaigns a ON a.id=d.campaign_id WHERE d.id=? AND d.user_id=?',(p.delivery_id,u['user_id'])).fetchone()
            if not r or r['issued_at']<now-300:raise HTTPException(410,'La presentación del anuncio venció.')
            if event in {'hide','report'}:
                c.execute('INSERT OR IGNORE INTO community_ad_hides VALUES (?,?)',(r['campaign_id'],u['user_id']))
                if event=='report':
                    ctx['throttle'](c,u,'report',10,3600)
                    c.execute("INSERT OR IGNORE INTO community_reports(user_id,kind,target_id,reason,created_at) VALUES (?,'campaign',?,'Reporte de publicidad',?)",(u['user_id'],str(r['campaign_id']),now))
            else:
                if r['paused'] or not r['starts_at']<=now<r['ends_at']:raise HTTPException(409,'Campaña inactiva.')
                if event=='view' and r['viewed_at'] is None:
                    seen=c.execute('SELECT count(*) FROM community_ad_deliveries WHERE campaign_id=? AND user_id=? AND viewed_at>?',(r['campaign_id'],u['user_id'],now-r['period_hours']*3600)).fetchone()[0]
                    if seen>=r['cap']:raise HTTPException(409,'Frecuencia cubierta.')
                    c.execute('UPDATE community_ad_deliveries SET viewed_at=? WHERE id=?',(now,p.delivery_id))
                if event=='click':
                    c.execute('UPDATE community_ad_deliveries SET clicked_at=coalesce(clicked_at,?) WHERE id=?',(now,p.delivery_id))
        return {'ok':True}

    @app.get('/api/community/business/admin/campaigns/{cid}/metrics')
    def metrics(cid:int,u=Depends(owner_admin)):
        with db() as c:
            r=c.execute('SELECT count(DISTINCT CASE WHEN viewed_at IS NOT NULL THEN user_id END) AS reach,count(viewed_at) AS impressions,count(clicked_at) AS clicks FROM community_ad_deliveries WHERE campaign_id=?',(cid,)).fetchone()
            return {**dict(r),'measurement':'Eventos del navegador; sin garantía de entrega ni facturación.'}

    class PremiumGate:
        def __init__(self,app):self.app=app
        async def __call__(self,scope,receive,send):
            protected={'general','ultra','stakes','combinadas','goles','top','alta-confianza','inferno','videopicks'}
            path=scope.get('path','');needs=False;video=False;headers=dict(scope.get('headers',[]))
            if scope['type']=='http' and enabled():
                needs=(path.startswith('/api/data/') and path.split('/')[-1] in protected) or path=='/api/history' or path.startswith('/api/history/')
                if path.startswith('/videos/'):
                    from pathlib import Path
                    # Free promotional clips keep their existing public access.
                    with db() as c:video=bool(c.execute('SELECT 1 FROM video_picks WHERE video_filename=?',(Path(path).name,)).fetchone())
                    needs=needs or video
            if not needs:return await self.app(scope,receive,send)
            from fastapi.responses import JSONResponse
            from http.cookies import SimpleCookie
            try:
                auth=headers.get(b'authorization',b'').decode('latin1')
                if video and not auth:
                    cookie=SimpleCookie();cookie.load(headers.get(b'cookie',b'').decode('latin1'))
                    if 'ph_premium_video' in cookie:auth='Bearer '+cookie['ph_premium_video'].value
                token=native['get_token_from_header'](auth)
                user=native['get_session_user_by_token'](token)
                with db() as c:
                    if user.get('role') not in {'superadmin','subadmin'} and not benefits(c,user['user_id'],native)['premium_web']:raise HTTPException(403,'Tu acceso Premium no está vigente.')
            except HTTPException as error:
                return await JSONResponse({'detail':error.detail},status_code=error.status_code,headers={'Cache-Control':'no-store'})(scope,receive,send)
            async def private_send(message):
                if message['type']=='http.response.start':
                    message['headers']=[(k,v) for k,v in message.get('headers',[]) if k.lower()!=b'cache-control']+[(b'cache-control',b'no-store')]
                    if path=='/api/data/videopicks' and message['status']==200:
                        cookie=SimpleCookie();cookie['ph_premium_video']=token;cookie['ph_premium_video']['path']='/videos/';cookie['ph_premium_video']['httponly']=True;cookie['ph_premium_video']['samesite']='Strict'
                        if scope.get('scheme')=='https':cookie['ph_premium_video']['secure']=True
                        message['headers'].append((b'set-cookie',cookie.output(header='').strip().encode('latin1')))
                await send(message)
            return await self.app(scope,receive,private_send)
    app.add_middleware(PremiumGate)

    from community_payments import install as install_channel_payments
    install_channel_payments(app,native,ctx)
