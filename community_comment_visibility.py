"""Personal conversation/comment visibility; never modifies shared comments."""
import time
from typing import Literal
from fastapi import Depends,HTTPException
from pydantic import BaseModel,ConfigDict,Field,StrictBool
SCHEMA='''CREATE TABLE IF NOT EXISTS community_conversation_preferences(
 user_id TEXT PRIMARY KEY,mode TEXT NOT NULL,updated_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS community_comment_visibility(
 user_id TEXT NOT NULL,kind TEXT NOT NULL,target_id INTEGER NOT NULL,hidden INTEGER NOT NULL,
 PRIMARY KEY(user_id,kind,target_id));'''
class Preference(BaseModel):
 model_config=ConfigDict(extra='forbid')
 kind:Literal['all','post','comment']
 target_id:int=Field(default=0,ge=0)
 hidden:StrictBool

def install(app,native,ctx):
 db,actor=ctx['db'],ctx['actor']
 def init():
  if ctx['enabled']():
   with db() as c:c.executescript(SCHEMA)
 app.router.add_event_handler('startup',init)
 def state(c,uid):
  r=c.execute('SELECT mode FROM community_conversation_preferences WHERE user_id=?',(uid,)).fetchone()
  result={'mode':r[0] if r else 'manual','posts':{},'comments':{}}
  for r in c.execute('SELECT kind,target_id,hidden FROM community_comment_visibility WHERE user_id=?',(uid,)):
   result['posts' if r['kind']=='post' else 'comments'][str(r['target_id'])]=bool(r['hidden'])
  return result
 @app.get('/api/community/comment-visibility')
 def read(u=Depends(actor)):
  with db() as c:return state(c,u['user_id'])
 @app.put('/api/community/comment-visibility')
 def save(payload:Preference,u=Depends(actor)):
  if (payload.kind=='all')!=(payload.target_id==0):raise HTTPException(422,'Selecciona una conversación o comentario válido.')
  with db(True) as c:
   if payload.kind=='post':ctx['get_post'](c,payload.target_id,u)
   elif payload.kind=='comment':
    row=c.execute('SELECT post_id,user_id FROM community_comments WHERE id=? AND deleted=0',(payload.target_id,)).fetchone()
    if not row:raise HTTPException(404,'Comentario no disponible.')
    ctx['get_post'](c,row['post_id'],u);ctx['profile'](c,row['user_id'],u)
   ctx['throttle'](c,u,'comment_visibility',120)
   uid=u['user_id']
   if payload.kind=='all':
    c.execute('INSERT INTO community_conversation_preferences VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET mode=excluded.mode,updated_at=excluded.updated_at',(uid,'hidden' if payload.hidden else 'shown',int(time.time())))
    # The global action supersedes individual exceptions; showing all restores all comments.
    c.execute('DELETE FROM community_comment_visibility WHERE user_id=?',(uid,))
   else:
    c.execute('INSERT INTO community_comment_visibility VALUES (?,?,?,?) ON CONFLICT(user_id,kind,target_id) DO UPDATE SET hidden=excluded.hidden',(uid,payload.kind,payload.target_id,int(payload.hidden)))
   return state(c,uid)
