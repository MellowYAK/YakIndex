"""Durable index jobs; shared by CLI, MCP and local UI."""
import json,os,logging,sqlite3,threading
from datetime import datetime,timezone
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
    def elapsed(a,b):
        if not a or not b:return None
        try:return max(0,round((datetime.fromisoformat(b)-datetime.fromisoformat(a)).total_seconds()*1000))
        except (ValueError,TypeError):return None
    clock=datetime.now(timezone.utc).isoformat()
    out["queue_wait_ms"]=elapsed(out["created_at"],out["started_at"] or out["finished_at"] or clock)
    out["execution_ms"]=elapsed(out["started_at"],out["finished_at"] or clock)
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
def list_jobs(s,rid,limit=50,offset=0):
    s.root(rid)
    limit=min(100,max(1,int(limit)));offset=max(0,int(offset))
    rows=s.conn.execute("SELECT * FROM index_job WHERE root_id=? ORDER BY rowid DESC LIMIT ? OFFSET ?",(rid,limit+1,offset)).fetchall()
    return {"items":[decode(row) for row in rows[:limit]],"next_cursor":offset+limit if len(rows)>limit else None}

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
    from .lifecycle import ensure_open
    ensure_open(s.db)
    # Conditional claim; a concurrent worker cannot execute the same job twice.
    with c:
        cur=c.execute("UPDATE index_job SET state='RUNNING',started_at=?,runner_pid=? WHERE root_id=? AND id=? AND state='QUEUED' AND NOT EXISTS (SELECT 1 FROM index_job other WHERE other.root_id=index_job.root_id AND other.state='RUNNING')",(now(),os.getpid(),rid,job_id))
        claimed=cur.rowcount==1
    if not claimed:return status(s,rid,job_id)
    try:
        result=s.index(rid)
        state="COMPLETE" if result["graph"]["state"]!="stale" and result.get("recovery",{}).get("state")!="PARTIAL" else "PARTIAL"
    except Exception as exc:
        result={"error":str(exc)[:1000]};state="FAILED"
    with c:c.execute("UPDATE index_job SET state=?,finished_at=?,result=? WHERE id=? AND root_id=?",(state,now(),json.dumps(result),job_id,rid))
    return status(s,rid,job_id)
def cancel(s,rid,jid):
    with s.conn:
        cur=s.conn.execute("UPDATE index_job SET state='CANCELLED',finished_at=? WHERE id=? AND root_id=? AND state='QUEUED'",(now(),jid,rid))
        if cur.rowcount!=1:raise ValueError("Only queued jobs can be cancelled safely; running jobs finish transactionally")
    return status(s,rid,jid)


class QueueWorker:
    """Drain durable authorized queue while the hosting service is alive.
    Claims remain transactional across multiple API/MCP processes. Interrupted
    RUNNING work is reported as UNCONFIRMED, never automatically replayed.
    """
    def __init__(self,db,roots=None):
        self.db=db;self.roots=None if roots is None else frozenset(roots)
        self.stop=threading.Event();self.thread=None
    def start(self):
        self.thread=threading.Thread(target=self.run,name="YakIndexQueue",daemon=False)
        self.thread.start()
        return self
    def close(self):
        self.stop.set()
        if self.thread and self.thread is not threading.current_thread():self.thread.join()
    def __enter__(self):return self.start()
    def __exit__(self,*exc):self.close()
    def run(self):
        from .service import Service
        from .lifecycle import barrier
        from .runtime_recovery import absent
        log=logging.getLogger(__name__)
        while not self.stop.is_set() and not barrier(self.db).exists():
            s=None
            try:
                s=Service(self.db)
                c=s.conn
                where="";params=()
                if self.roots is not None:
                    if not self.roots:return
                    params=tuple(sorted(self.roots))
                    where=" AND root_id IN ("+",".join("?" for _ in params)+")"
                running=c.execute("SELECT id,root_id,runner_pid FROM index_job WHERE state='RUNNING'"+where,params).fetchall()
                for row in running:
                    if absent(row["runner_pid"]):
                        with c:
                            c.execute("UPDATE index_job SET state='UNCONFIRMED',finished_at=?,result=? WHERE id=? AND state='RUNNING' AND runner_pid=?",(now(),json.dumps({"error":"Runner exited before durable completion; inspect index before requesting a new refresh."}),row["id"],row["runner_pid"]))
                # Do not take a second job for a root with a live runner.
                row=c.execute("SELECT id,root_id FROM index_job WHERE state='QUEUED'"+where+" AND NOT EXISTS (SELECT 1 FROM index_job active WHERE active.root_id=index_job.root_id AND active.state='RUNNING') ORDER BY rowid LIMIT 1",params).fetchone()
                if row and not self.stop.is_set() and not barrier(self.db).exists():
                    refresh(s,row["root_id"],job_id=row["id"])
                    continue
            except (sqlite3.Error,OSError,ValueError):
                if not self.stop.is_set() and not barrier(self.db).exists():log.warning("YakIndex queue temporarily blocked; retrying")
            finally:
                if s:s.close()
            self.stop.wait(.5)
