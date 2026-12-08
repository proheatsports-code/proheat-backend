"""Administration of Community, using native roles and the same database."""
import re
import time
import community_business as business
import community_user_moderation as access_control
from fastapi import Depends, Query, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

SCHEMA='''
CREATE TABLE IF NOT EXISTS community_activity (
 user_id TEXT PRIMARY KEY, first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS community_activity_seen ON community_activity(last_seen);
'''


def admin_entry(path):
    # Keep the original admin file intact, including any locally added controls.
    link='<nav aria-label="Administración de Comunidad"><p><a href="/admin/comunidad">Comunidad: usuarios, publicaciones y moderación →</a></p></nav>'
    if path.exists():
        html=path.read_text(encoding='utf-8-sig')
        match=re.search(r'<body\b[^>]*>',html,re.I)
        html=html[:match.end()]+link+html[match.end():] if match else link+html
    else:
        html='<!doctype html><html lang="es"><meta charset="utf-8"><title>Administración ProHeat</title><body>'+link+'<p>El archivo del panel principal no está incluido en esta copia local.</p></body></html>'
    return HTMLResponse(html,headers={'Cache-Control':'no-store'})


def install(app,native,ctx):
    db=ctx['db'];moderator=ctx['moderator'];enabled=ctx['enabled']
    def init():
        if enabled():
            with db() as c:c.executescript(SCHEMA)
    app.router.add_event_handler('startup',init)

    @app.get('/admin/comunidad',include_in_schema=False)
    def page():
        if not enabled():raise HTTPException(404)
        return FileResponse(native['STATIC_DIR']/'comunidad/admin.html',headers={
            'Cache-Control':'no-store',
            'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob:; media-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'"})

    @app.get('/api/community/admin/overview')
    def overview(u=Depends(moderator)):
        now=int(time.time())
        with db() as c:
            scalar=lambda sql,args=():c.execute(sql,args).fetchone()[0]
            return {'role':u['role'],'business_enabled':business.enabled(),
                'profiles':scalar('SELECT count(*) FROM community_profiles p JOIN users u ON u.user_id=p.user_id'),
                'entered':scalar('SELECT count(*) FROM community_activity a JOIN users u ON u.user_id=a.user_id'),
                'active_7d':scalar('SELECT count(*) FROM community_activity a JOIN users u ON u.user_id=a.user_id WHERE a.last_seen>=?',(now-7*86400,)),
                'suspended':scalar('SELECT count(*) FROM community_user_state s JOIN users u ON u.user_id=s.user_id WHERE s.suspended=1'),
                'public_posts':scalar('SELECT count(*) FROM community_posts p WHERE deleted=0 AND NOT EXISTS (SELECT 1 FROM community_post_channels pc WHERE pc.post_id=p.id)'),
                'open_reports':scalar("SELECT count(*) FROM community_reports WHERE state='open'")}

    @app.get('/api/community/admin/users')
    def users(q:str=Query('',max_length=100),state:str='all',limit:int=Query(25,ge=1,le=100),offset:int=Query(0,ge=0),u=Depends(moderator)):
        if state not in {'all','active','muted','suspended','removed','untracked'}:raise HTTPException(422,'Estado no válido.')
        principal=u['role']=='superadmin'
        where=['1=1'];args=[]
        if q.strip():
            where.append('(instr(lower(coalesce(p.display_name,u.name)),lower(?))>0 OR instr(lower(u.user_id),lower(?))>0'+(' OR instr(lower(u.email),lower(?))>0)' if principal else ')'))
            args.extend([q.strip()]*(3 if principal else 2))
        if state in {'active','muted','suspended','removed'}:where.append(access_control.STATE_SQL+'=?');args.append('approved' if state=='active' else state)
        elif state=='untracked':where.append('a.first_seen IS NULL')
        source=' FROM users u LEFT JOIN community_profiles p ON p.user_id=u.user_id LEFT JOIN community_activity a ON a.user_id=u.user_id LEFT JOIN community_user_state s ON s.user_id=u.user_id LEFT JOIN community_access_state m ON m.user_id=u.user_id WHERE '+' AND '.join(where)
        with db() as c:
            total=c.execute('SELECT count(*)'+source,args).fetchone()[0]
            fields='u.user_id,coalesce(p.display_name,u.name) AS display_name,coalesce(p.account_type,"member") AS account_type,u.role,coalesce(s.suspended,0) AS suspended,a.first_seen,a.last_seen,'+access_control.STATE_SQL+' AS access_state'+(',u.email' if principal else '')
            rows=[dict(r) for r in c.execute('SELECT '+fields+source+' ORDER BY coalesce(a.last_seen,0) DESC,u.user_id LIMIT ? OFFSET ?',args+[limit,offset])]
            for row in rows:
                row['posts']=c.execute('SELECT count(*) FROM community_posts WHERE user_id=? AND deleted=0',(row['user_id'],)).fetchone()[0]
                row['followers']=c.execute('SELECT count(*) FROM community_follows WHERE target_id=?',(row['user_id'],)).fetchone()[0]
                row['channel']=None
                if business.enabled():
                    ch=c.execute('SELECT id,name,enabled FROM community_channels WHERE owner_id=?',(row['user_id'],)).fetchone()
                    if ch:
                        row['channel']=dict(ch)
                        row['channel']['private_active']=bool(ch['enabled'] and business.active(c,row['user_id'],'tipster'))
            return {'items':rows,'total':total,'limit':limit,'offset':offset}

    @app.get('/api/community/admin/publications')
    def publications(q:str=Query('',max_length=100),state:str='all',limit:int=Query(25,ge=1,le=100),offset:int=Query(0,ge=0),u=Depends(moderator)):
        if state not in {'all','visible','hidden'}:raise HTTPException(422)
        where=['p.deleted=0','NOT EXISTS (SELECT 1 FROM community_post_channels pc WHERE pc.post_id=p.id)'];args=[]
        if state!='all':where.append('p.hidden=?');args.append(int(state=='hidden'))
        if q.strip():where.append('(instr(lower(p.content),lower(?))>0 OR instr(lower(pr.display_name),lower(?))>0)');args.extend([q.strip()]*2)
        source=' FROM community_posts p JOIN community_profiles pr ON pr.user_id=p.user_id JOIN users u ON u.user_id=p.user_id WHERE '+' AND '.join(where)
        with db() as c:
            total=c.execute('SELECT count(*)'+source,args).fetchone()[0]
            rows=[dict(r) for r in c.execute('SELECT p.id,p.user_id,pr.display_name,p.content,p.sport,p.created_at,p.hidden,p.media_id'+source+' ORDER BY p.id DESC LIMIT ? OFFSET ?',args+[limit,offset])]
        return {'items':rows,'total':total,'limit':limit,'offset':offset}

    @app.get('/api/community/admin/audit')
    def audit(limit:int=Query(25,ge=1,le=100),offset:int=Query(0,ge=0),u=Depends(moderator)):
        with db() as c:
            where=" WHERE action IN ('hide','restore','suspend','unsuspend','report_resolved','report_dismissed','channel_review','user_muted','user_removed','user_approved')"
            total=c.execute('SELECT count(*) FROM community_audit'+where).fetchone()[0]
            rows=[dict(r) for r in c.execute('SELECT id,actor,action,target,reason,created_at FROM community_audit'+where+' ORDER BY id DESC LIMIT ? OFFSET ?',(limit,offset))]
        return {'items':rows,'total':total,'limit':limit,'offset':offset}

    def channel_admin(u=Depends(moderator)):
        if u.get('role')!='superadmin':raise HTTPException(403,'Solo el administrador principal revisa todos los canales privados.')
        if not business.enabled():raise HTTPException(404,'Canales todavía no habilitados.')
        return u

    def review_channel(c,cid):
        row=c.execute('SELECT ch.id,ch.name,ch.owner_id,ch.enabled,coalesce(p.display_name,u.name) AS owner_name FROM community_channels ch JOIN users u ON u.user_id=ch.owner_id LEFT JOIN community_profiles p ON p.user_id=ch.owner_id WHERE ch.id=?',(cid,)).fetchone()
        if not row:raise HTTPException(404,'Canal no disponible.')
        result=dict(row);result['private_active']=bool(row['enabled'] and business.active(c,row['owner_id'],'tipster'))
        return result

    def log_review(c,u,cid,reason):
        c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(u['user_id'],'channel_review',str(cid),reason,int(time.time())))

    @app.get('/api/community/admin/channels')
    def channels(q:str=Query('',max_length=100),limit:int=Query(25,ge=1,le=100),offset:int=Query(0,ge=0),u=Depends(channel_admin)):
        source=' FROM community_channels ch JOIN users u ON u.user_id=ch.owner_id LEFT JOIN community_profiles p ON p.user_id=ch.owner_id WHERE (instr(lower(ch.name),lower(?))>0 OR instr(lower(coalesce(p.display_name,u.name)),lower(?))>0 OR instr(lower(ch.owner_id),lower(?))>0)'
        args=[q.strip()]*3
        with db() as c:
            total=c.execute('SELECT count(*)'+source,args).fetchone()[0]
            items=[review_channel(c,r[0]) for r in c.execute('SELECT ch.id'+source+' ORDER BY ch.id DESC LIMIT ? OFFSET ?',args+[limit,offset])]
        return {'items':items,'total':total,'limit':limit,'offset':offset}

    @app.get('/api/community/admin/channels/{cid}/review')
    def review(cid:int,before:int=Query(2147483647,ge=1),u=Depends(channel_admin)):
        with db(True) as c:
            channel=review_channel(c,cid)
            items=[dict(r) for r in c.execute('''SELECT p.id,p.user_id,coalesce(pr.display_name,u.name) AS display_name,
                p.content,p.sport,p.created_at,p.hidden,p.media_id,p.link,m.mime AS media_type,
                (SELECT count(*) FROM community_comments cc WHERE cc.post_id=p.id AND cc.deleted=0) AS comments
                FROM community_posts p JOIN community_post_channels pc ON pc.post_id=p.id
                JOIN users u ON u.user_id=p.user_id LEFT JOIN community_profiles pr ON pr.user_id=p.user_id
                LEFT JOIN community_media m ON m.id=p.media_id
                WHERE pc.channel_id=? AND p.deleted=0 AND p.id<? ORDER BY p.id DESC LIMIT 12''',(cid,before))]
            for post in items:
                pick=c.execute('SELECT * FROM community_picks WHERE post_id=?',(post['id'],)).fetchone()
                post['pick']=dict(pick) if pick else None
                post['corrections']=[dict(r) for r in c.execute('SELECT note,created_at FROM community_pick_corrections WHERE post_id=? ORDER BY id',(post['id'],))]
            log_review(c,u,cid,'Revisión administrativa del canal; sin suscripción ni cambio de propietario.')
        return {'channel':channel,'items':items,'next':items[-1]['id'] if len(items)==12 else None,'administrative_review':True}

    @app.get('/api/community/admin/channels/{cid}/posts/{pid}/comments')
    def review_comments(cid:int,pid:int,before:int=Query(2147483647,ge=1),u=Depends(channel_admin)):
        with db(True) as c:
            review_channel(c,cid)
            if not c.execute('SELECT 1 FROM community_posts p JOIN community_post_channels pc ON pc.post_id=p.id WHERE p.id=? AND pc.channel_id=? AND p.deleted=0',(pid,cid)).fetchone():raise HTTPException(404)
            items=[dict(r) for r in c.execute('''SELECT cc.id,cc.content,cc.created_at,cc.parent_id,coalesce(p.display_name,u.name) AS display_name
                FROM community_comments cc JOIN users u ON u.user_id=cc.user_id LEFT JOIN community_profiles p ON p.user_id=cc.user_id
                WHERE cc.post_id=? AND cc.deleted=0 AND cc.id<? ORDER BY cc.id DESC LIMIT 50''',(pid,before))]
            log_review(c,u,cid,'Revisión de comentarios de la publicación '+str(pid))
        return {'items':items,'next':items[-1]['id'] if len(items)==50 else None}

    @app.get('/api/community/admin/channels/{cid}/media/{mid}')
    def review_media(cid:int,mid:str,u=Depends(channel_admin)):
        with db(True) as c:
            review_channel(c,cid)
            media=c.execute('''SELECT m.filename,m.mime FROM community_media m
                JOIN community_posts p ON m.id IN (SELECT pm.media_id FROM community_post_media pm WHERE pm.post_id=p.id UNION SELECT p.media_id) JOIN community_post_channels pc ON pc.post_id=p.id
                WHERE pc.channel_id=? AND m.id=? AND m.purpose='post' AND p.deleted=0''',(cid,mid)).fetchone()
            if not media:raise HTTPException(404)
            path=(ctx['media_dir']/media['filename']).resolve()
            if not path.is_relative_to(ctx['media_dir'].resolve()) or not path.is_file():raise HTTPException(404)
            log_review(c,u,cid,'Consulta de archivo adjunto mediante revisión administrativa.')
        return FileResponse(path,media_type=media['mime'],headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
