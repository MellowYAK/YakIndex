"""Durable index jobs; shared by CLI, MCP and local UI."""
import json,os
from .workspace import uid,now
SCHEMA="""
CREATE TABLE index_job(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),state TEXT NOT NULL,created_at TEXT NOT NULL,started_at TEXT,finished_at TEXT,result TEXT);
PRAGMA user_version=4;
"""
def decode(row):
    if row is None:return None
    out=dict(row);out["result"]=json.loads(out["result"]) if out["result"] else None
    if out["state"]=="RUNNING" and out.get("runner_pid"):
        from .runtime_recovery import absent
        if absent(out["runner_pid"]):out["state"]="UNCONFIRMED"
    out["cancellable"]=out["state"]=="QUEUED"
    return out
def status(s,rid,jid):
    row=s.conn.execute("SELECT * FROM index_job WHERE id=? AND root_id=?",(jid,rid)).fetchone()
    if not row:raise ValueError("Job outside scope")
    return decode(row)
def latest(c,rid):
    return decode(c.execute("SELECT * FROM index_job WHERE root_id=? ORDER BY rowid DESC LIMIT 1",(rid,)).fetchone())
def existing(c,rid,request_key=None):
    if request_key:
        row=c.execute("SELECT * FROM index_job WHERE root_id=? AND request_key=?",(rid,request_key)).fetchone()
        if row:return decode(row)
    for row in c.execute("SELECT * FROM index_job WHERE root_id=? AND state IN ('QUEUED','RUNNING') ORDER BY rowid DESC",(rid,)):
        value=decode(row)
        if value["state"] in {"QUEUED","RUNNING"}:return value
    return None
def enqueue(s,rid,request_key=None):
    s.root(rid)
    if request_key is not None and (not isinstance(request_key,str) or not 1<=len(request_key)<=100):raise ValueError("Invalid request key")
    c=s.conn;old=existing(c,rid,request_key)
    if old:return old
    c.execute("BEGIN IMMEDIATE")
    try:
        old=existing(c,rid,request_key)
        if old:c.commit();return old
        jid=uid()
        c.execute("INSERT INTO index_job(id,root_id,state,created_at,request_key) VALUES(?,?,?,?,?)",(jid,rid,"QUEUED",now(),request_key))
        c.commit()
    except BaseException:c.rollback();raise
    return status(s,rid,jid)
def refresh(s,rid,defer=False,job_id=None,request_key=None):
    c=s.conn
    if job_id is None:
        job=enqueue(s,rid,request_key);job_id=job["id"]
    else:job=status(s,rid,job_id)
    if defer or job["state"]!="QUEUED":return job
    # Conditional claim; a concurrent worker cannot execute the same job twice.
    with c:
        cur=c.execute("UPDATE index_job SET state='RUNNING',started_at=?,runner_pid=? WHERE root_id=? AND id=? AND state='QUEUED'",(now(),os.getpid(),rid,job_id))
        claimed=cur.rowcount==1
    if not claimed:return status(s,rid,job_id)
    try:
        result=s.index(rid)
        state="COMPLETE" if result["graph"]["state"]!="stale" else "PARTIAL"
    except Exception as exc:
        result={"error":str(exc)[:1000]};state="FAILED"
    with c:c.execute("UPDATE index_job SET state=?,finished_at=?,result=? WHERE id=? AND root_id=?",(state,now(),json.dumps(result),job_id,rid))
    return status(s,rid,job_id)
def cancel(s,rid,jid):
    with s.conn:
        cur=s.conn.execute("UPDATE index_job SET state='CANCELLED',finished_at=? WHERE id=? AND root_id=? AND state='QUEUED'",(now(),jid,rid))
        if cur.rowcount!=1:raise ValueError("Only queued jobs can be cancelled safely; running jobs finish transactionally")
    return status(s,rid,jid)
