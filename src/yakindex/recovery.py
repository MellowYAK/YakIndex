"""Bounded local content checkpoints. Restore only explicitly selected whole files."""
import hashlib,json,os,stat,tempfile
from pathlib import Path,PurePosixPath
from .workspace import uid,now
from .inventory import protected,EXCLUDED_DIRS
MAX_FILE=16*1024*1024
MAX_TOTAL=128*1024*1024
MAX_FILES=2000
SCHEMA=(
 "CREATE TABLE source_object(sha256 TEXT PRIMARY KEY,content BLOB NOT NULL)",
 "CREATE TABLE source_checkpoint(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),version_id TEXT REFERENCES capability_version(id),label TEXT NOT NULL,kind TEXT NOT NULL,created_at TEXT NOT NULL)",
 "CREATE TABLE checkpoint_file(checkpoint_id TEXT NOT NULL REFERENCES source_checkpoint(id),path TEXT NOT NULL,sha256 TEXT REFERENCES source_object(sha256),mode INTEGER,PRIMARY KEY(checkpoint_id,path))",
 "CREATE TABLE restore_event(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),target_id TEXT NOT NULL REFERENCES source_checkpoint(id),safety_id TEXT NOT NULL REFERENCES source_checkpoint(id),plan TEXT NOT NULL,state TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,detail TEXT NOT NULL)"
)
def digest(b):return hashlib.sha256(b).hexdigest()
def root(s,rid):return Path(s.root(rid)["path"]).resolve(strict=True)
def path_at(base,rel):
    q=PurePosixPath(rel)
    if not q.parts or q.is_absolute() or any(x in {"..","."} or ":" in x or "\\" in x or x.casefold() in EXCLUDED_DIRS for x in q.parts):raise ValueError("Unsafe source path")
    p=base.joinpath(*q.parts)
    for part in (p,*p.parents):
        if part==base:break
        if protected(part):raise ValueError("Protected path")
        try: st=part.lstat()
        except FileNotFoundError:
            if part!=p:raise ValueError("Parent missing")
            continue
        if stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:raise ValueError("Link or junction not allowed")
    if not p.resolve().is_relative_to(base):raise ValueError("Path outside root")
    return p
def read(base,rel):
    p=path_at(base,rel)
    try: st=p.lstat()
    except FileNotFoundError:return None,None
    if not stat.S_ISREG(st.st_mode) or st.st_size>MAX_FILE:raise ValueError("Unsupported or oversized checkpoint file: "+rel)
    with p.open("rb") as f:
        a=os.fstat(f.fileno());data=f.read(MAX_FILE+1);b=os.fstat(f.fileno())
    z=p.lstat();sig=lambda x:(x.st_dev,x.st_ino,x.st_size,x.st_mtime_ns)
    if len(data)>MAX_FILE or sig(a)!=sig(b) or sig(b)!=sig(z):raise ValueError("File changed while reading: "+rel)
    return data,stat.S_IMODE(z.st_mode)
def store(c,data):
    if data is None:return None
    h=digest(data);c.execute("INSERT OR IGNORE INTO source_object VALUES(?,?)",(h,data));return h
def object_bytes(c,h):
    if h is None:return None
    row=c.execute("SELECT content FROM source_object WHERE sha256=?",(h,)).fetchone()
    if not row or digest(row[0])!=h:raise ValueError("Checkpoint object missing or corrupt")
    return row[0]
def checkpoint(s,rid,label,rows,version_id=None,kind="FILES"):
    if not label.strip() or len(label)>200:raise ValueError("Checkpoint label required")
    if not rows or len(rows)>MAX_FILES:raise ValueError("Checkpoint file count outside limit")
    c=s.conn;cid=uid();total=0;base=root(s,rid);entries=[]
    for rel,expected in sorted(rows.items()):
        data,mode=read(base,rel);h=None if data is None else digest(data)
        if h!=expected:raise ValueError("Source changed since expected hash: "+rel)
        total+=len(data or b"")
        if total>MAX_TOTAL:raise ValueError("Checkpoint exceeds total size limit")
        entries.append((cid,rel,store(c,data),mode))
    c.execute("INSERT INTO source_checkpoint VALUES(?,?,?,?,?,?)",(cid,rid,version_id,label,kind,now()))
    c.executemany("INSERT INTO checkpoint_file VALUES(?,?,?,?)",entries)
    return {"checkpoint_id":cid,"files":len(entries),"bytes":total,"kind":kind}
def capture_version(s,rid,vid,label,links):
    rows={}
    for link in links:
        a=s.conn.execute("SELECT path,sha256,status FROM asset WHERE root_id=? AND id=?",(rid,link["asset_id"])).fetchone()
        if not a or a["status"]!="present" or a["sha256"]!=link["sha256"]:raise ValueError("Stale version checkpoint basis")
        rows[a["path"]]=a["sha256"]
    return checkpoint(s,rid,label,rows,vid,"CAPABILITY")
def create(s,rid,label,asset_ids=None):
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        rows={a["id"]:a for a in s.assets(rid) if a["status"]=="present" and a["sha256"] and a["kind"] not in {"aggregate","link"}}
        ids=list(rows) if asset_ids is None else list(dict.fromkeys(asset_ids))
        if any(i not in rows for i in ids):raise ValueError("Asset unavailable or outside scope")
        result=checkpoint(s,rid,label,{rows[i]["path"]:rows[i]["sha256"] for i in ids},kind="PROJECT" if asset_ids is None else "FILES")
        c.commit();return result
    except BaseException:c.rollback();raise
def list_checkpoints(s,rid,limit=100):
    return [dict(x) for x in s.conn.execute("SELECT c.*, (SELECT count(*) FROM checkpoint_file f WHERE f.checkpoint_id=c.id) AS files FROM source_checkpoint c WHERE root_id=? ORDER BY rowid DESC LIMIT ?",(rid,min(200,max(1,int(limit)))))]
def entries(s,rid,cid):
    cp=s.conn.execute("SELECT * FROM source_checkpoint WHERE id=? AND root_id=?",(cid,rid)).fetchone()
    if not cp:raise ValueError("Checkpoint outside scope")
    return dict(cp),[dict(x) for x in s.conn.execute("SELECT path,sha256,mode FROM checkpoint_file WHERE checkpoint_id=? ORDER BY path",(cid,))]
def compare(s,rid,cid,paths=None):
    cp,files=entries(s,rid,cid);base=root(s,rid)
    selected={x["path"] for x in files} if paths is None else set(paths)
    if not selected or not selected.issubset({x["path"] for x in files}):raise ValueError("Select existing checkpoint paths")
    out=[]
    for f in files:
        rel=f["path"]
        if rel not in selected:continue
        data,mode=read(base,rel);h=None if data is None else digest(data)
        object_bytes(s.conn,f["sha256"])
        # Shared capability references are warnings, never an assertion of complete impact.
        related=[dict(r) for r in s.conn.execute("SELECT DISTINCT v.capability_id FROM capability_version v JOIN capability cap ON cap.id=v.capability_id JOIN json_each(v.source_basis) j JOIN asset a ON a.id=json_extract(j.value,'$.asset_id') WHERE cap.root_id=? AND a.path=?",(rid,rel))]
        out.append({"path":rel,"current_sha256":h,"target_sha256":f["sha256"],"current_mode":mode,"target_mode":f["mode"],"state":"MATCHING" if h==f["sha256"] else "CHANGED" if h else "MISSING","related_capabilities":[x["capability_id"] for x in related]})
    raw=json.dumps({"root":rid,"checkpoint":cid,"files":out},sort_keys=True,separators=(",",":"))
    return {"checkpoint":cp,"files":out,"confirmation":"RESTORE "+digest(raw.encode()),"scope":"WHOLE_SELECTED_FILES","warning":"Shared files may contain unrelated edits. Review changes and stop concurrent editors before restore. Runtime checks must be rerun."}
def write(base,rel,data,mode,expected):
    p=path_at(base,rel);current,_=read(base,rel)
    if (None if current is None else digest(current))!=expected:raise ValueError("Concurrent change: "+rel)
    if data is None:
        if current is not None:p.unlink()
        return
    fd,tmp=tempfile.mkstemp(prefix=".yakindex-restore-",dir=p.parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(data);f.flush();os.fsync(f.fileno())
        if mode is not None:os.chmod(tmp,mode)
        current,_=read(base,rel)
        if (None if current is None else digest(current))!=expected:raise ValueError("Concurrent change: "+rel)
        os.replace(tmp,p)
    finally:Path(tmp).unlink(missing_ok=True)
def restore(s,rid,cid,paths,confirmation):
    if not isinstance(paths,list) or not paths:raise ValueError("Explicit paths required")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        plan=compare(s,rid,cid,paths)
        if confirmation!=plan["confirmation"]:raise ValueError("Restore plan changed or confirmation invalid")
        changes=[f for f in plan["files"] if f["current_sha256"]!=f["target_sha256"]]
        if not changes:c.rollback();return {"state":"ALREADY_MATCHING"}
        if c.execute("SELECT 1 FROM restore_event WHERE root_id=? AND state='PENDING'",(rid,)).fetchone():raise ValueError("Unresolved restore journal; inspect before another restore")
        safety=checkpoint(s,rid,"Before restore "+cid,{f["path"]:f["current_sha256"] for f in changes},kind="SAFETY")
        event=uid();at=now();c.execute("INSERT INTO restore_event VALUES(?,?,?,?,?,?,?,?,?)",(event,rid,cid,safety["checkpoint_id"],json.dumps(plan),"PENDING",at,at,""));c.commit()
    except BaseException:c.rollback();raise
    base=root(s,rid);done=[];state="RESTORED";detail=""
    try:
        for f in changes:
            write(base,f["path"],object_bytes(c,f["target_sha256"]),f["target_mode"],f["current_sha256"]);done.append(f)
        for f in changes:
            data,_=read(base,f["path"])
            if (None if data is None else digest(data))!=f["target_sha256"]:raise ValueError("Read-back failed: "+f["path"])
    except (OSError,ValueError) as exc:
        state="ROLLED_BACK";detail=str(exc)
        for f in reversed(done):
            try:write(base,f["path"],object_bytes(c,f["current_sha256"]),f["current_mode"],f["target_sha256"])
            except (OSError,ValueError) as err:state="PARTIAL_RECOVERY_REQUIRED";detail+="; "+str(err)
    with c:c.execute("UPDATE restore_event SET state=?,updated_at=?,detail=? WHERE id=?",(state,now(),detail,event))
    return {"state":state,"restore_id":event,"safety_checkpoint_id":safety["checkpoint_id"],"detail":detail,"files":[f["path"] for f in changes],"index_refresh_required":True,"runtime_reverification_required":True}
def events(s,rid):return [dict(r) for r in s.conn.execute("SELECT * FROM restore_event WHERE root_id=? ORDER BY rowid DESC LIMIT 100",(rid,))]
