"""Durable index jobs; queued cancellation only, no independent task engine."""
import json
from .workspace import uid,now
SCHEMA="""
CREATE TABLE index_job(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),state TEXT NOT NULL,created_at TEXT NOT NULL,started_at TEXT,finished_at TEXT,result TEXT);
PRAGMA user_version=4;
"""
def status(s,rid,jid):
    row=s.conn.execute("SELECT * FROM index_job WHERE id=? AND root_id=?",(jid,rid)).fetchone()
    if not row:raise ValueError("Job outside scope")
    out=dict(row);out["result"]=json.loads(out["result"]) if out["result"] else None
    out["cancellable"]=out["state"]=="QUEUED"
    return out
def refresh(s,rid,defer=False,job_id=None):
    c=s.conn
    if job_id is None:
        job_id=uid()
        with c:c.execute("INSERT INTO index_job(id,root_id,state,created_at) VALUES(?,?,?,?)",(job_id,rid,"QUEUED",now()))
    if defer:return status(s,rid,job_id)
    with c:
        cur=c.execute("UPDATE index_job SET state='RUNNING',started_at=? WHERE root_id=? AND id=? AND state='QUEUED'",(now(),rid,job_id))
        if cur.rowcount!=1:raise ValueError("Job not queued")
    try:
        result=s.index(rid)
        state="COMPLETE" if result["graph"]["state"]!="stale" else "PARTIAL"
    except Exception as exc:
        result={"error":str(exc)};state="FAILED"
    with c:c.execute("UPDATE index_job SET state=?,finished_at=?,result=? WHERE id=?",(state,now(),json.dumps(result),job_id))
    return status(s,rid,job_id)
def cancel(s,rid,jid):
    with s.conn:
        cur=s.conn.execute("UPDATE index_job SET state='CANCELLED',finished_at=? WHERE id=? AND root_id=? AND state='QUEUED'",(now(),jid,rid))
        if cur.rowcount!=1:raise ValueError("Only queued jobs can be cancelled safely; running jobs finish transactionally")
    return status(s,rid,jid)
