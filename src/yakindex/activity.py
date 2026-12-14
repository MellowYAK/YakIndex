"""Read-only monitoring of the canonical DB; independent of indexing write lock."""
import argparse,datetime,json,os,sqlite3
from pathlib import Path
from .storage import default_db
from .workspace import now,uid

def begin(s,rid):
    ident=uid()
    with s.conn:s.conn.execute("INSERT INTO index_activity(id,root_id,pid,started_at,state) VALUES(?,?,?,?,?)",(ident,rid,os.getpid(),now(),"RUNNING"))
    return ident

def finish(s,ident,state,result):
    with s.conn:s.conn.execute("UPDATE index_activity SET state=?,finished_at=?,result=? WHERE id=?",(state,now(),json.dumps(result,ensure_ascii=True),ident))

def alive(pid):
    if os.name=="nt":
        import ctypes
        k=ctypes.WinDLL("kernel32",use_last_error=True);k.OpenProcess.restype=ctypes.c_void_p;k.OpenProcess.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.c_uint32];k.CloseHandle.argtypes=[ctypes.c_void_p];k.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_uint32]
        h=k.OpenProcess(0x100000,False,pid)
        if not h:return False
        try:return k.WaitForSingleObject(h,0)==258
        finally:k.CloseHandle(h)
    try:os.kill(pid,0);return True
    except OSError:return False

def snapshot(db,rid=None):
    p=Path(db).resolve()
    if not p.exists():return {"state":"IDLE","projects":[],"running":0}
    c=sqlite3.connect(p.as_uri()+"?mode=ro",uri=True,timeout=2);c.row_factory=sqlite3.Row
    try:
        c.execute("BEGIN")
        if c.execute("PRAGMA user_version").fetchone()[0]<11:return {"state":"UNAVAILABLE","projects":[],"running":0}
        roots=c.execute("SELECT id,path,project_id FROM root WHERE id=?",(rid,)).fetchall() if rid else c.execute("SELECT id,path,project_id FROM root ORDER BY path").fetchall()
        if rid and not roots:raise ValueError("Unknown root")
        projects=[];running=0;uncertain=0;recent=False;instant=datetime.datetime.now(datetime.timezone.utc)
        def age(at):
            if not at:return float("inf")
            return max(0,(instant-datetime.datetime.fromisoformat(at)).total_seconds())
        for r in roots:
            key=r["id"];active=[]
            for row in c.execute("SELECT * FROM index_activity WHERE root_id=? AND state='RUNNING' ORDER BY rowid DESC LIMIT 100",(key,)):
                d=dict(row);d["state"]="RUNNING" if age(d["started_at"])<600 and alive(d["pid"]) else "UNCONFIRMED";active.append(d)
            running+=sum(x["state"]=="RUNNING" for x in active);uncertain+=sum(x["state"]=="UNCONFIRMED" for x in active)
            last=c.execute("SELECT * FROM index_activity WHERE root_id=? AND finished_at IS NOT NULL ORDER BY rowid DESC LIMIT 1",(key,)).fetchone();last=dict(last) if last else None
            if last:last["result"]=json.loads(last["result"]);recent|=age(last["finished_at"])<8 and (bool({k:v for k,v in last["result"].get("counts",{}).items() if k!="unchanged" and v}) or bool(last["result"].get("dependency_stats",{}).get("record_changes")))
            g=c.execute("SELECT * FROM generation WHERE root_id=? ORDER BY revision DESC LIMIT 1",(key,)).fetchone();g=dict(g) if g else None
            changes=[dict(x) for x in c.execute("SELECT h.path,h.event,h.observed_at,h.revision FROM asset_history h JOIN asset a ON a.id=h.asset_id WHERE a.root_id=? ORDER BY h.revision DESC,h.path LIMIT 30",(key,))]
            sem=c.execute("SELECT kind,created_at,object_id FROM semantic_event WHERE root_id=? ORDER BY rowid DESC LIMIT 1",(key,)).fetchone();sem=dict(sem) if sem else None
            ann=c.execute("SELECT state,coalesce(reviewed_at,created_at) AS at,asset_id FROM asset_annotation WHERE root_id=? ORDER BY coalesce(reviewed_at,created_at) DESC LIMIT 1",(key,)).fetchone();ann=dict(ann) if ann else None
            cov=c.execute("SELECT state,recorded_at,asset_id FROM analysis_coverage WHERE root_id=? ORDER BY rowid DESC LIMIT 1",(key,)).fetchone();cov=dict(cov) if cov else None
            recent|=any(age(at)<8 for at in [sem and sem["created_at"],ann and ann["at"],cov and cov["recorded_at"]])
            eligible=c.execute("SELECT count(*) FROM asset WHERE root_id=? AND status='present' AND kind='source' AND size<=2000000",(key,)).fetchone()[0]
            reviewed=c.execute("SELECT count(*) FROM asset a WHERE a.root_id=? AND a.status='present' AND a.kind='source' AND a.size<=2000000 AND (SELECT v.state FROM analysis_coverage v WHERE v.root_id=a.root_id AND v.asset_id=a.id AND v.sha256=a.sha256 ORDER BY v.rowid DESC LIMIT 1) IN ('COMPLETE','NO_CAPABILITY')",(key,)).fetchone()[0]
            from .jobs import latest
            from .recovery import revision_status
            recovery=revision_status(c,key) if c.execute("PRAGMA user_version").fetchone()[0]>=13 else {"state":"NOT_CAPTURED"}
            projects.append({"recovery":recovery,"latest_job":latest(c,key),"root_id":key,"project_id":r["project_id"],"path":r["path"],"active":active,"last_scan":last,"generation":g,"changes":changes,"last_semantic":sem,"last_annotation":ann,"last_coverage":cov,"eligible_sources":eligible,"reviewed_current_hashes":reviewed,"pending_coverage":eligible-reviewed})
        return {"state":"RUNNING" if running else "UNCONFIRMED" if uncertain else "RECENT_UPDATE" if recent else "IDLE","projects":projects,"running":running,"unconfirmed":uncertain,"note":"Running is process-liveness plus persisted start record; no claim of AI work outside YakIndex. Coverage is explicit current-hash review."}
    finally:c.close()

def main():
    p=argparse.ArgumentParser();p.add_argument("--db",type=Path,default=default_db());p.add_argument("--root");a=p.parse_args();print(json.dumps(snapshot(a.db,a.root),ensure_ascii=True))
if __name__=="__main__":main()
