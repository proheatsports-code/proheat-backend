"""Global human decisions for byte-identical images only. No similarity model."""
import hashlib,time
from fastapi import HTTPException
SCHEMA='''
CREATE TABLE IF NOT EXISTS community_image_fingerprints(media_id TEXT PRIMARY KEY,digest TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS community_image_digest ON community_image_fingerprints(digest);
CREATE TABLE IF NOT EXISTS community_image_rules(digest TEXT PRIMARY KEY,status TEXT NOT NULL,actor TEXT NOT NULL,reason TEXT NOT NULL,updated_at INTEGER NOT NULL);
'''
def expired(c,mid):
 r=c.execute('SELECT approved_at FROM community_content_checks WHERE media_id=?',(mid,)).fetchone();approved=r[0] if r else None
 return bool(c.execute('''SELECT 1 FROM community_posts p JOIN community_picks k ON k.post_id=p.id
 WHERE ? IN (SELECT pm.media_id FROM community_post_media pm WHERE pm.post_id=p.id UNION SELECT p.media_id)
 AND k.event_at<=? AND (? IS NULL OR ?>=k.event_at)''',(mid,int(time.time()),approved,approved)).fetchone())
def apply_one(c,mid,status,actor,reason):
 now=int(time.time())
 if status=='approved' and expired(c,mid):status='review';reason='La imagen está aprobada globalmente, pero el pick necesita revisión por su hora de inicio.'
 c.execute('''INSERT INTO community_content_checks(media_id,status,reason,created_at,updated_at,reviewer,approved_at)
 VALUES (?,?,?,?,?,?,?) ON CONFLICT(media_id) DO UPDATE SET status=excluded.status,reason=excluded.reason,
 updated_at=excluded.updated_at,reviewer=excluded.reviewer,revision=community_content_checks.revision+1,lease='',
 approved_at=CASE WHEN excluded.status='approved' THEN coalesce(community_content_checks.approved_at,excluded.approved_at) ELSE community_content_checks.approved_at END''',(mid,status,reason,now,now,actor,now if status=='approved' else None))
def register(c,mid,media_dir):
 r=c.execute('SELECT * FROM community_media WHERE id=?',(mid,)).fetchone()
 if not r or not r['mime'].startswith('image/'):return None
 old=c.execute('SELECT digest FROM community_image_fingerprints WHERE media_id=?',(mid,)).fetchone()
 if old:return old[0]
 path=(media_dir/r['filename']).resolve()
 if path.parent!=media_dir.resolve() or not path.is_file():return None
 h=hashlib.sha256()
 with path.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 digest=h.hexdigest();c.execute('INSERT INTO community_image_fingerprints VALUES (?,?)',(mid,digest))
 rule=c.execute('SELECT * FROM community_image_rules WHERE digest=?',(digest,)).fetchone()
 if rule:apply_one(c,mid,rule['status'],rule['actor'],'Decisión global recordada: '+rule['reason'])
 return digest

def remember(c,mid,status,actor,reason,media_dir):
 digest=register(c,mid,media_dir)
 if not digest:return 0 # videos retain their existing per-file workflow
 now=int(time.time())
 c.execute('INSERT INTO community_image_rules VALUES (?,?,?,?,?) ON CONFLICT(digest) DO UPDATE SET status=excluded.status,actor=excluded.actor,reason=excluded.reason,updated_at=excluded.updated_at',(digest,status,actor,reason,now))
 ids=[x[0] for x in c.execute('SELECT f.media_id FROM community_image_fingerprints f JOIN community_media m ON m.id=f.media_id WHERE f.digest=?',(digest,))]
 for copy in ids:apply_one(c,copy,status,actor,'Decisión global: '+reason)
 c.execute('INSERT INTO community_audit(actor,action,target,reason,created_at) VALUES (?,?,?,?,?)',(actor,'image_rule_'+status,digest,reason,now))
 return len(ids)

def startup(db,media_dir):
 with db() as c:c.executescript(SCHEMA)
 # Existing files are indexed before serving requests; old approvals are NOT imported as global rules.
 with db(True) as c:
  for r in c.execute("SELECT id FROM community_media WHERE mime LIKE 'image/%'").fetchall():register(c,r[0],media_dir)
