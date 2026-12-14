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
def object_path(c,h):
    if len(h)!=64 or any(x not in "0123456789abcdef" for x in h):raise ValueError("Invalid content hash")
    db=Path(c.execute("PRAGMA database_list").fetchone()[2])
    return db.with_name(db.name+".objects")/"sha256"/h[:2]/h

def store(c,data):
    if data is None:return None
    h=digest(data)
    row=c.execute("SELECT storage FROM source_object WHERE sha256=?",(h,)).fetchone()
    if row:
        try:object_bytes(c,h);return h
        except ValueError:pass # exact known bytes can repair a damaged object
    target=object_path(c,h);target.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".object-",dir=target.parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(data);f.flush();os.fsync(f.fileno())
        if digest(Path(tmp).read_bytes())!=h:raise ValueError("Object write verification failed")
        os.replace(tmp,target)
    finally:Path(tmp).unlink(missing_ok=True)
    c.execute("INSERT INTO source_object(sha256,content,storage) VALUES(?,?,'external') ON CONFLICT(sha256) DO UPDATE SET content=excluded.content,storage=excluded.storage",(h,b""))
    return h

def object_bytes(c,h):
    if h is None:return None
    row=c.execute("SELECT content,storage FROM source_object WHERE sha256=?",(h,)).fetchone()
    if not row:raise ValueError("Checkpoint object missing or corrupt")
    try:data=object_path(c,h).read_bytes() if row["storage"]=="external" else row["content"]
    except OSError as exc:raise ValueError("Checkpoint object missing or corrupt") from exc
    if digest(data)!=h:raise ValueError("Checkpoint object missing or corrupt")
    return data

def revision_status(c,rid):
    row=c.execute("SELECT r.summary,r.checkpoint_id,r.revision FROM source_revision r JOIN source_checkpoint p ON p.id=r.checkpoint_id WHERE r.root_id=? ORDER BY r.revision DESC,p.rowid DESC LIMIT 1",(rid,)).fetchone()
    return {**json.loads(row["summary"]),"checkpoint_id":row["checkpoint_id"],"revision":row["revision"]} if row else {"state":"NOT_CAPTURED","automatic":True}

def capture_revision(s,rid,rev,observed):
    """Called inside the canonical index transaction, without an AI or a client."""
    c=s.conn;base=root(s,rid);prior=revision_status(c,rid)
    entries=[];gaps=[];excluded=[];new_bytes=0;new_objects=0;reused=0;cid=uid();verified=set()
    # Existing immutable manifests supply mode and hash; never reread unchanged source bytes.
    old={}
    if prior.get("checkpoint_id"):
        old={r["path"]:dict(r) for r in c.execute("SELECT path,sha256,mode FROM checkpoint_file WHERE checkpoint_id=?",(prior["checkpoint_id"],))}
    for a in observed:
        rel=a["path"];h=a["sha256"]
        if a["status"] in {"protected","excluded_aggregate","link_or_junction","not_regular_file"}:
            excluded.append({"path":rel,"reason":a["status"]});continue
        if a["status"]!="present" or not h or a["size"]>MAX_FILE:
            gaps.append({"path":rel,"reason":a["status"] if a["status"]!="present" else "SIZE_LIMIT"});continue
        try:
            # Validate path and mode even when content is reused. Verify the stored
            # object, not a second copy of the unchanged working file.
            mode=stat.S_IMODE(path_at(base,rel).lstat().st_mode)
            if h in verified:reused+=1
            else:
                try:object_bytes(c,h);reused+=1
                except ValueError:
                    data,mode=read(base,rel)
                    if data is None or digest(data)!=h:raise ValueError("Source changed after scan")
                    store(c,data);new_objects+=1;new_bytes+=len(data)
                verified.add(h)
            entries.append((cid,rel,h,mode))
        except (OSError,ValueError) as exc:gaps.append({"path":rel,"reason":str(exc)})
    current={rel:(h,mode) for _,rel,h,mode in entries}
    previous={rel:(r["sha256"],r["mode"]) for rel,r in old.items()}
    summary={"automatic":True,"state":"PARTIAL" if gaps else "COMPLETE","files":len(entries),"new_objects":new_objects,"new_bytes":new_bytes,"reused_files":reused,"gaps":gaps,"excluded":excluded,"added":len(current.keys()-previous.keys()),"removed":len(previous.keys()-current.keys()),"modified":sum(current[k]!=previous[k] for k in current.keys()&previous.keys()),"storage":"SHA256_CAS","scope":"INDEXED_REGULAR_FILES"}
    if prior.get("revision")==rev and current==previous and gaps==prior.get("gaps") and excluded==prior.get("excluded"):
        return {**prior,"new_objects":new_objects,"new_bytes":new_bytes,"reused_files":reused,"added":0,"removed":0,"modified":0}
    c.execute("INSERT INTO source_checkpoint VALUES(?,?,?,?,?,?)",(cid,rid,None,"Index revision "+str(rev),"AUTO_PROJECT" if not gaps else "AUTO_PARTIAL",now()))
    c.executemany("INSERT INTO checkpoint_file VALUES(?,?,?,?)",entries)
    c.execute("INSERT INTO source_revision VALUES(?,?,?,?)",(cid,rid,rev,json.dumps(summary,ensure_ascii=False)))
    return {**summary,"checkpoint_id":cid,"revision":rev}

def checkpoint(s,rid,label,rows,version_id=None,kind="FILES"):
    if not label.strip() or len(label)>200:raise ValueError("Checkpoint label required")
    if not rows or (kind!="SAFETY" and len(rows)>MAX_FILES):raise ValueError("Checkpoint file count outside limit")
    c=s.conn;cid=uid();total=0;base=root(s,rid);entries=[]
    for rel,expected in sorted(rows.items()):
        data,mode=read(base,rel);h=None if data is None else digest(data)
        if h!=expected:raise ValueError("Source changed since expected hash: "+rel)
        total+=len(data or b"")
        if kind!="SAFETY" and total>MAX_TOTAL:raise ValueError("Checkpoint exceeds total size limit")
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
    if cp["kind"]=="AUTO_PROJECT":
        from .inventory import scan
        target={f["path"] for f in files}
        for a in scan(base):
            if a["status"]=="present" and a["sha256"] and a["size"]<=MAX_FILE and a["path"] not in target:
                files.append({"path":a["path"],"sha256":None,"mode":None})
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
        out.append({"path":rel,"current_sha256":h,"target_sha256":f["sha256"],"current_mode":mode,"target_mode":f["mode"],"state":"MATCHING" if h==f["sha256"] and (h is None or mode==f["mode"]) else "REMOVE" if f["sha256"] is None else "CHANGED" if h else "MISSING","related_capabilities":[x["capability_id"] for x in related]})
    raw=json.dumps({"root":rid,"checkpoint":cid,"files":out},sort_keys=True,separators=(",",":"))
    return {"checkpoint":cp,"files":out,"confirmation":"RESTORE "+digest(raw.encode()),"scope":"COMPLETE_INDEXED_REVISION" if cp["kind"]=="AUTO_PROJECT" and paths is None else "WHOLE_SELECTED_FILES","warning":"Shared files may contain unrelated edits. Review changes and stop concurrent editors before restore. Runtime checks must be rerun."}
def write(base,rel,data,mode,expected):
    p=path_at(base,rel);current,_=read(base,rel)
    if (None if current is None else digest(current))!=expected:raise ValueError("Concurrent change: "+rel)
    if data is None:
        if current is not None:p.unlink()
        return
    p.parent.mkdir(parents=True,exist_ok=True)
    p=path_at(base,rel)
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
        changes=[f for f in plan["files"] if f["state"]!="MATCHING"]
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
