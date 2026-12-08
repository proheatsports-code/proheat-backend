"""Reversible Connect access controls. Native identities and payment records are retained."""
import re,time
from typing import Literal
from fastapi import Depends,HTTPException
from pydantic import BaseModel,ConfigDict,Field
SCHEMA='''
CREATE TABLE IF NOT EXISTS community_access_state (
 user_id TEXT PRIMARY KEY,state TEXT NOT NULL CHECK(state IN ('approved','muted','suspended','removed')),
 reason TEXT NOT NULL,updated_by TEXT NOT NULL,updated_at INTEGER NOT NULL);
'''
STATE_SQL="CASE WHEN m.state='removed' THEN 'removed' WHEN coalesce(s.suspended,0)=1 THEN 'suspended' WHEN m.state='muted' THEN 'muted' ELSE 'approved' END"
def state(c,uid):
    old=c.execute('SELECT suspended FROM community_user_state WHERE user_id=?',(uid,)).fetchone()
    ready=c.execute("SELECT 1 FROM sqlite_master WHERE name='community_access_state'").fetchone()
    row=c.execute('SELECT state FROM community_access_state WHERE user_id=?',(uid,)).fetchone() if ready else None
    if row and row[0]=='removed':return 'removed'
    if old and old[0]:return 'suspended'
    return 'muted' if row and row[0]=='muted' else 'approved'
def check_access(c,u):
    if u.get('role') in {'superadmin','subadmin'}:return
    value=state(c,u['user_id'])
    if value=='removed':raise HTTPException(403,'Tu acceso a Connect fue eliminado. Contacta al administrador para solicitar revisión.')
    if value=='suspended':raise HTTPException(403,'Tu acceso a Comunidad está suspendido.')
def can_publish(c,u):
    check_access(c,u)
    if state(c,u['user_id'])=='muted':raise HTTPException(403,'Estás silenciado en Connect: puedes leer y reaccionar, pero no publicar, comentar, programar ni subir archivos.')
def check_request(c,u,path,method):
    check_access(c,u)
    writes=(method=='POST' and (path in {'/api/community/posts','/api/community/media'} or re.fullmatch(r'/api/community/posts/\d+/comments',path)))
    schedule=path.startswith('/api/community/scheduled-posts') and method in {'POST','PUT','PATCH'} and not path.endswith('/cancel')
    if writes or schedule:can_publish(c,u)
def set_state(c,uid,value,actor,reason):
    now=int(time.time())
    c.execute('INSERT INTO community_access_state VALUES (?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET state=excluded.state,reason=excluded.reason,updated_by=excluded.updated_by,updated_at=excluded.updated_at',(uid,value,reason,actor,now))
    c.execute('INSERT INTO community_user_state VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET suspended=excluded.suspended',(uid,int(value in {'suspended','removed'})))
    if value!='approved' and c.execute("SELECT 1 FROM sqlite_master WHERE name='community_scheduled_posts'").fetchone():
        c.execute("UPDATE community_scheduled_posts SET status='blocked',reason=?,updated_at=? WHERE user_id=? AND status='scheduled'",('Publicación detenida por cambio de acceso a Connect; revisar y reprogramar.',now,uid))
class Decision(BaseModel):
    model_config=ConfigDict(extra='forbid')
    action:Literal['mute','suspend','remove','approve']
    reason:str=Field(min_length=3,max_length=500)
    confirmation:str=Field(default='',max_length=120)
def install(app,native,ctx):
    db=ctx['db']
    def init():
        if ctx['enabled']():
            with db() as c:c.executescript(SCHEMA)
    app.router.add_event_handler('startup',init)
    @app.put('/api/community/admin/users/{uid}/access')
    def decide(uid:str,p:Decision,u=Depends(ctx['moderator'])):
        if u.get('role')!='superadmin':raise HTTPException(403,'Solo el administrador principal puede silenciar, eliminar o aprobar usuarios.')
        reason=p.reason.strip()
        if len(reason)<3:raise HTTPException(422,'Escribe un motivo de al menos 3 caracteres.')
        with db(True) as c:
            target=ctx['user_exists'](c,uid)
            if uid==u['user_id'] or target['role']!='user':raise HTTPException(400,'No puedes aplicar estas acciones a tu cuenta ni a otras cuentas administrativas.')
            if p.action=='remove' and p.confirmation!=uid:raise HTTPException(422,'Confirma el identificador del usuario para eliminar su acceso a Connect.')
            value={'mute':'muted','suspend':'suspended','remove':'removed','approve':'approved'}[p.action]
            set_state(c,uid,value,u['user_id'],reason)
            action={'mute':'user_muted','suspend':'suspend','remove':'user_removed','approve':'user_approved'}[p.action]
            c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(u['user_id'],action,uid,reason,int(time.time())))
        return {'user_id':uid,'access_state':value,'suspended':value in {'suspended','removed'}}
