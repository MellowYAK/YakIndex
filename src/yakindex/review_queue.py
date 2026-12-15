"""Durable, root-scoped deep review leases with atomic submission fencing."""
import secrets,hashlib,re
from datetime import datetime,timezone,timedelta
from . import deep_review as deep
from .semantics import revision
from .workspace import uid,now

SCHEMA=(
 "CREATE TABLE deep_review_batch(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),basis INTEGER NOT NULL,token_hash TEXT NOT NULL,actor TEXT NOT NULL,created_at TEXT NOT NULL,expires_at TEXT NOT NULL,state TEXT NOT NULL,lease_seconds INTEGER NOT NULL)",
 "CREATE INDEX deep_review_batch_scope ON deep_review_batch(root_id,state,expires_at)",
 "CREATE TABLE deep_review_claim(unit_id TEXT PRIMARY KEY REFERENCES deep_unit(id),batch_id TEXT NOT NULL REFERENCES deep_review_batch(id),finished INTEGER NOT NULL DEFAULT 0)",
 "CREATE INDEX deep_review_claim_batch ON deep_review_claim(batch_id,finished)",
 "CREATE INDEX deep_unit_fingerprint ON deep_unit(snapshot_id,fingerprint,kind,syntax_kind,name,branch_role)",
)
REQUEST_SCHEMA=(
 "CREATE TABLE deep_review_claim_request(root_id TEXT NOT NULL REFERENCES root(id),token_hash TEXT NOT NULL,options_hash TEXT NOT NULL,batch_id TEXT REFERENCES deep_review_batch(id),basis INTEGER NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(root_id,token_hash))",
)
def clock():return datetime.now(timezone.utc).isoformat()
def expiry(seconds):return (datetime.now(timezone.utc)+timedelta(seconds=seconds)).isoformat()
def token_hash(token):
 if not isinstance(token,str) or len(token)!=64:raise ValueError("INVALID_REVIEW_LEASE")
 return hashlib.sha256(token.encode()).hexdigest()
def clean(c,rid,basis,at):
 c.execute("UPDATE deep_review_batch SET state=CASE WHEN basis<>? THEN 'STALE' ELSE 'EXPIRED' END WHERE root_id=? AND state='ACTIVE' AND (basis<>? OR expires_at<=?)",(basis,rid,basis,at))
 c.execute("DELETE FROM deep_review_claim WHERE finished=0 AND batch_id IN (SELECT id FROM deep_review_batch WHERE root_id=? AND state<>'ACTIVE')",(rid,))
def active(c,rid,batch_id,token,basis):
 r=c.execute("SELECT * FROM deep_review_batch WHERE root_id=? AND id=?",(rid,batch_id)).fetchone()
 if not r or not secrets.compare_digest(r["token_hash"],token_hash(token)) or r["state"]!="ACTIVE" or r["basis"]!=basis or r["expires_at"]<=clock():raise ValueError("STALE_REVIEW_LEASE")
 return r
def remaining(c,rid,batch_id):
 rows=c.execute("SELECT u.*,a.path,a.id AS asset_id,a.sha256,r.id AS review_id,r.payload AS review,r.classification,CASE WHEN "+deep.CONTEXT_STALE+" THEN 1 ELSE 0 END AS context_stale "+deep.CURRENT+" JOIN deep_unit u ON u.snapshot_id=d.id "+deep.LATEST+" JOIN deep_review_claim q ON q.unit_id=u.id WHERE q.batch_id=? AND q.finished=0 AND a.root_id=? AND a.status='present' ORDER BY a.path,u.ordinal",(batch_id,rid)).fetchall()
 return [{**dict(r),"review":deep.json.loads(r["review"]) if r["review"] else None} for r in rows]

def claim(s,rid,actor,limit=20,lease_seconds=600,kind=None,asset_id=None,max_source_lines=3000,claim_token=None):
 if not isinstance(actor,str) or not actor.strip() or len(actor)>160 or type(limit) is not int or not 1<=limit<=50 or type(lease_seconds) is not int or not 30<=lease_seconds<=86400 or type(max_source_lines) is not int or not 1<=max_source_lines<=100000:raise ValueError("INVALID_REVIEW_QUEUE_OPTIONS")
 if kind is not None and kind not in {"MODULE","CLASS","FUNCTION","DECISION","BRANCH","IMPORT","CALL","STATEMENT","SYNTAX","MANUAL_RANGE"}:raise ValueError("INVALID_REVIEW_KIND")
 # A caller-generated secret is both the retry key and lease credential.
 # Store only its digest; a public batch/request ID alone cannot recover a lease.
 if claim_token is not None and (not isinstance(claim_token,str) or not re.fullmatch(r"[0-9a-f]{64}",claim_token)):raise ValueError("INVALID_REVIEW_LEASE")
 th=token_hash(claim_token) if claim_token is not None else None
 options_hash=hashlib.sha256(deep.json.dumps([actor.strip(),limit,lease_seconds,kind,asset_id,max_source_lines],ensure_ascii=False,separators=(",",":")).encode("utf-8")).hexdigest()
 s.root(rid);c=s.conn;c.create_function("deep_parser_identity",1,deep.parser_id,deterministic=True)
 c.execute("BEGIN IMMEDIATE")
 try:
  basis=revision(s,rid);at=clock();clean(c,rid,basis,at)
  request=c.execute("SELECT * FROM deep_review_claim_request WHERE root_id=? AND token_hash=?",(rid,th)).fetchone() if th else None
  if request:
   if not secrets.compare_digest(request["options_hash"],options_hash):raise ValueError("REVIEW_CLAIM_OPTIONS_CONFLICT")
   bid=request["batch_id"]
   b=c.execute("SELECT * FROM deep_review_batch WHERE root_id=? AND id=?",(rid,bid)).fetchone() if bid else None
   if b and b["state"]=="ACTIVE" and b["basis"]==basis and b["expires_at"]>at:
    if not secrets.compare_digest(b["token_hash"],th):raise ValueError("INVALID_REVIEW_LEASE")
    items=remaining(c,rid,bid);lines=sum(u["end_line"]-u["start_line"]+1 for u in items)
    c.commit();return {"batch_id":bid,"lease_token":claim_token,"basis_revision":basis,"expires_at":b["expires_at"],"items":items,"source_lines":lines,"budget_exceeded":lines>max_source_lines,"state":"ACTIVE","replayed":True}
   c.commit();return {"batch_id":None,"previous_batch_id":bid,"basis_revision":basis,"items":[],"state":b["state"] if b else "NO_AVAILABLE_UNITS","replayed":True}
  sql="SELECT u.*,a.path,a.id AS asset_id,a.sha256,r.id AS review_id,r.payload AS review,r.classification,CASE WHEN "+deep.CONTEXT_STALE+" THEN 1 ELSE 0 END AS context_stale "+deep.CURRENT+" JOIN deep_unit u ON u.snapshot_id=d.id "+deep.LATEST+" WHERE a.root_id=? AND a.status='present' AND a.kind='source' AND d.parser=deep_parser_identity(a.path) AND NOT coalesce(("+deep.REVIEWED+"),0) AND NOT EXISTS(SELECT 1 FROM deep_review_claim q JOIN deep_review_batch b ON b.id=q.batch_id WHERE q.unit_id=u.id AND q.finished=0 AND b.state='ACTIVE')"
  args=[rid]
  if asset_id is not None:
   if not c.execute("SELECT 1 FROM asset WHERE root_id=? AND id=?",(rid,asset_id)).fetchone():raise ValueError("Asset outside scope")
   sql+=" AND a.id=?";args.append(asset_id)
  if kind:sql+=" AND u.kind=?";args.append(kind)
  sql+=" ORDER BY CASE u.kind WHEN 'FUNCTION' THEN 0 WHEN 'BRANCH' THEN 1 WHEN 'DECISION' THEN 2 WHEN 'CLASS' THEN 3 WHEN 'MODULE' THEN 4 ELSE 5 END,a.path,u.ordinal LIMIT ?"
  rows=c.execute(sql,(*args,limit)).fetchall();items=[];lines=0
  for row in rows:
   n=row["end_line"]-row["start_line"]+1
   if items and lines+n>max_source_lines:continue
   # A single large range remains claimable rather than being starved forever.
   v=dict(row);v["review"]=deep.json.loads(v["review"]) if v["review"] else None;items.append(v);lines+=n
  if not items:
   if th:c.execute("INSERT INTO deep_review_claim_request VALUES(?,?,?,?,?,?)",(rid,th,options_hash,None,basis,now()))
   c.commit();return {"basis_revision":basis,"batch_id":None,"items":[],"state":"NO_AVAILABLE_UNITS"}
  bid=uid();token=claim_token or secrets.token_hex(32);until=expiry(lease_seconds)
  c.execute("INSERT INTO deep_review_batch VALUES(?,?,?,?,?,?,?,?,?)",(bid,rid,basis,token_hash(token),actor.strip(),now(),until,"ACTIVE",lease_seconds))
  for u in items:c.execute("INSERT INTO deep_review_claim VALUES(?,?,0) ON CONFLICT(unit_id) DO UPDATE SET batch_id=excluded.batch_id,finished=0",(u["id"],bid))
  if th:c.execute("INSERT INTO deep_review_claim_request VALUES(?,?,?,?,?,?)",(rid,th,options_hash,bid,basis,now()))
  c.commit();return {"batch_id":bid,"lease_token":token,"basis_revision":basis,"expires_at":until,"items":items,"source_lines":lines,"budget_exceeded":lines>max_source_lines,"state":"ACTIVE"}
 except BaseException:c.rollback();raise
def status(s,rid):
 basis=revision(s,rid);c=s.conn;at=clock()
 rows=c.execute("""SELECT b.id,b.actor,b.basis,b.created_at,b.expires_at,b.state,count(q.unit_id) AS units,coalesce(sum(q.finished),0) AS finished FROM deep_review_batch b LEFT JOIN deep_review_claim q ON q.batch_id=b.id WHERE b.root_id=? GROUP BY b.id ORDER BY b.created_at DESC LIMIT 50""",(rid,)).fetchall()
 items=[]
 for r in rows:
  v=dict(r)
  if v["state"]=="ACTIVE":v["state"]="STALE" if v["basis"]!=basis else "EXPIRED" if v["expires_at"]<=at else "ACTIVE"
  items.append(v)
 n=c.execute("SELECT count(*) FROM deep_review_batch WHERE root_id=? AND state='ACTIVE' AND basis=? AND expires_at>?",(rid,basis,at)).fetchone()[0]
 c.create_function("deep_parser_identity",1,deep.parser_id,deterministic=True)
 available=c.execute("SELECT count(*) "+deep.CURRENT+" JOIN deep_unit u ON u.snapshot_id=d.id "+deep.LATEST+" WHERE a.root_id=? AND a.status='present' AND a.kind='source' AND d.parser=deep_parser_identity(a.path) AND NOT coalesce(("+deep.REVIEWED+"),0) AND NOT EXISTS(SELECT 1 FROM deep_review_claim q JOIN deep_review_batch b ON b.id=q.batch_id WHERE q.unit_id=u.id AND q.finished=0 AND b.root_id=? AND b.state='ACTIVE' AND b.basis=? AND b.expires_at>?)",(rid,rid,basis,at)).fetchone()[0]
 return {"basis_revision":basis,"active_batches":n,"available_units":available,"items":items,"resume_requires_private_token":True}
def resume(s,rid,batch_id,lease_token,release=False):
 c=s.conn;c.execute("BEGIN IMMEDIATE")
 try:
  basis=revision(s,rid);clean(c,rid,basis,clock());b=active(c,rid,batch_id,lease_token,basis)
  if release:
   c.execute("UPDATE deep_review_batch SET state='RELEASED' WHERE id=?",(batch_id,))
   c.execute("DELETE FROM deep_review_claim WHERE batch_id=? AND finished=0",(batch_id,))
   result={"batch_id":batch_id,"state":"RELEASED"}
  else:
   until=expiry(b["lease_seconds"])
   c.execute("UPDATE deep_review_batch SET expires_at=? WHERE id=?",(until,batch_id))
   items=remaining(c,rid,batch_id)
   result={"batch_id":batch_id,"basis_revision":basis,"expires_at":until,"state":"ACTIVE","items":items}
  c.commit();return result
 except BaseException:c.rollback();raise
def fence(c,rid,basis,unit_ids,batch_id,lease_token):
 clean(c,rid,basis,clock())
 if (batch_id is None)!=(lease_token is None):raise ValueError("INVALID_REVIEW_LEASE")
 if batch_id is not None:active(c,rid,batch_id,lease_token,basis)
 for ident in unit_ids:
  r=c.execute("SELECT q.batch_id FROM deep_review_claim q JOIN deep_review_batch b ON b.id=q.batch_id WHERE q.unit_id=? AND q.finished=0 AND b.root_id=? AND b.state='ACTIVE'",(ident,rid)).fetchone()
  if (r and r[0]!=batch_id) or (batch_id is not None and not r):raise ValueError("REVIEW_UNIT_LEASE_CONFLICT")
def finish(c,batch_id,unit_ids):
 if batch_id is None:return
 c.executemany("UPDATE deep_review_claim SET finished=1 WHERE batch_id=? AND unit_id=?",[(batch_id,u) for u in unit_ids])
 if not c.execute("SELECT 1 FROM deep_review_claim WHERE batch_id=? AND finished=0",(batch_id,)).fetchone():c.execute("UPDATE deep_review_batch SET state='COMPLETE' WHERE id=?",(batch_id,))
