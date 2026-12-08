"""Ordered attachments; the legacy primary media remains compatible."""
from fastapi import HTTPException
SCHEMA='''CREATE TABLE IF NOT EXISTS community_post_media(post_id INTEGER NOT NULL,media_id TEXT NOT NULL UNIQUE,position INTEGER NOT NULL,PRIMARY KEY(post_id,position));'''
def ids(c,pid,primary=None):
 rows=c.execute('SELECT media_id FROM community_post_media WHERE post_id=? ORDER BY position',(pid,)).fetchall()
 return [r[0] for r in rows] if rows else ([primary] if primary else [])
def payload_ids(p):
 result=list(p.media_ids) if p.media_ids else ([p.media_id] if p.media_id else [])
 if p.media_id and result and p.media_id!=result[0]:raise HTTPException(422,'El archivo principal debe ser la primera imagen.')
 if len(result)!=len(set(result)) or any(not isinstance(x,str) or not 1<=len(x)<=100 for x in result):raise HTTPException(422,'Archivos duplicados o identificadores inválidos.')
 return result
POST_SQL="NOT EXISTS (SELECT 1 FROM community_content_checks ac WHERE ac.status<>'approved' AND (ac.media_id=p.media_id OR ac.media_id IN (SELECT pm.media_id FROM community_post_media pm WHERE pm.post_id=p.id)))"
BIND="? IN (SELECT pm.media_id FROM community_post_media pm WHERE pm.post_id=p.id UNION SELECT p.media_id)"
