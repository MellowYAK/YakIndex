"""Bounded local content checkpoints. Restore only explicitly selected whole files."""
import hashlib,json,os,stat,tempfile,io,shutil
from contextlib import contextmanager
from pathlib import Path,PurePosixPath
from .workspace import uid,now
from .inventory import protected,EXCLUDED_DIRS
CHUNK=1024*1024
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
def inspect_file(base,rel,out=None):
    p=path_at(base,rel)
    try: st=p.lstat()
    except FileNotFoundError:return None,None,0
    if not stat.S_ISREG(st.st_mode):raise ValueError("Unsupported checkpoint file: "+rel)
    h=hashlib.sha256();size=0
    with p.open("rb") as f:
        a=os.fstat(f.fileno())
        while chunk:=f.read(CHUNK):
            h.update(chunk);size+=len(chunk)
            if out is not None:out.write(chunk)
        b=os.fstat(f.fileno())
    z=path_at(base,rel).lstat();sig=lambda x:(x.st_dev,x.st_ino,x.st_size,x.st_mtime_ns,x.st_ctime_ns)
    if sig(st)!=sig(z) or sig(a)!=sig(b) or (a.st_size,a.st_mtime_ns)!=(z.st_size,z.st_mtime_ns) or size!=z.st_size:raise ValueError("File changed while reading: "+rel)
    return h.hexdigest(),stat.S_IMODE(z.st_mode),size

def object_path(c,h):
    if len(h)!=64 or any(x not in "0123456789abcdef" for x in h):raise ValueError("Invalid content hash")
    db=Path(c.execute("PRAGMA database_list").fetchone()[2])
    return db.with_name(db.name+".objects")/"sha256"/h[:2]/h

@contextmanager
def open_object(c,h):
    if h is None:
        yield None;return
    row=c.execute("SELECT content,storage FROM source_object WHERE sha256=?",(h,)).fetchone()
    if not row:raise ValueError("Checkpoint object missing or corrupt")
    try:f=object_path(c,h).open("rb") if row["storage"]=="external" else io.BytesIO(row["content"])
    except OSError as exc:raise ValueError("Checkpoint object missing or corrupt") from exc
    with f:yield f

def verify_object(c,h):
    if h is None:return
    with open_object(c,h) as f:
        if hashlib.file_digest(f,"sha256").hexdigest()!=h:raise ValueError("Checkpoint object missing or corrupt")

def object_bytes(c,h):
    # Compatibility helper; production capture and restore use streaming.
    if h is None:return None
    with open_object(c,h) as f:data=f.read()
    if digest(data)!=h:raise ValueError("Checkpoint object missing or corrupt")
    return data

def store_file(c,base,rel,expected):
    if expected is None:
        h,mode,size=inspect_file(base,rel)
        if h is not None:raise ValueError("Source changed since expected hash: "+rel)
        return h,mode,size,False
    try:verify_object(c,expected)
    except (OSError,ValueError):pass
    else:
        h,mode,size=inspect_file(base,rel)
        if h!=expected:raise ValueError("Source changed since expected hash: "+rel)
        return h,mode,size,False
    target=object_path(c,expected);target.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".object-",dir=target.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            h,mode,size=inspect_file(base,rel,f);f.flush();os.fsync(f.fileno())
        if h!=expected:raise ValueError("Source changed since expected hash: "+rel)
        with open(tmp,"rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=h:raise ValueError("Object write verification failed")
        os.replace(tmp,target)
    finally:Path(tmp).unlink(missing_ok=True)
    c.execute("INSERT INTO source_object(sha256,content,storage) VALUES(?,?,'external') ON CONFLICT(sha256) DO UPDATE SET content=excluded.content,storage=excluded.storage",(h,b""))
    return h,mode,size,True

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
        if a["status"]!="present" or not h:
            gaps.append({"path":rel,"reason":a["status"] if a["status"]!="present" else "HASH_MISSING"});continue
        try:
            # Validate path and mode even when content is reused. Verify the stored
            # object, not a second copy of the unchanged working file.
            mode=stat.S_IMODE(path_at(base,rel).lstat().st_mode)
            if h in verified:reused+=1
            else:
                try:verify_object(c,h);reused+=1
                except (OSError,ValueError):
                    _,mode,size,created=store_file(c,base,rel,h)
                    new_objects+=int(created);new_bytes+=size if created else 0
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
    if not rows:raise ValueError("Checkpoint must contain files")
    c=s.conn;cid=uid();total=0;base=root(s,rid);entries=[]
    for rel,expected in sorted(rows.items()):
        h,mode,size,_=store_file(c,base,rel,expected)
        total+=size
        entries.append((cid,rel,h,mode))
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
def create(s,rid,label,asset_ids=None,feature_id=None,capability_id=None):
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        if feature_id and not c.execute("SELECT 1 FROM future_feature WHERE root_id=? AND id=?",(rid,feature_id)).fetchone():raise ValueError("Feature outside scope")
        if capability_id and not c.execute("SELECT 1 FROM capability WHERE root_id=? AND id=?",(rid,capability_id)).fetchone():raise ValueError("Capability outside scope")
        if capability_id and asset_ids is None:
            asset_ids=[x[0] for x in c.execute("SELECT l.asset_id FROM capability_asset l JOIN capability k ON k.id=l.capability_id WHERE k.root_id=? AND k.id=?",(rid,capability_id))]
        rows={a["id"]:a for a in s.assets(rid) if a["status"]=="present" and a["sha256"] and a["kind"] not in {"aggregate","link"}}
        ids=list(rows) if asset_ids is None else list(dict.fromkeys(asset_ids))
        if any(i not in rows for i in ids):raise ValueError("Asset unavailable or outside scope")
        result=checkpoint(s,rid,label,{rows[i]["path"]:rows[i]["sha256"] for i in ids},kind="PROJECT" if asset_ids is None else "FILES")
        revision=c.execute("SELECT coalesce(max(revision),0) FROM generation WHERE root_id=?",(rid,)).fetchone()[0]
        c.execute("INSERT INTO checkpoint_context VALUES(?,?,?,?,?)",(result["checkpoint_id"],rid,revision,capability_id,feature_id))
        c.commit();return {**result,"basis_revision":revision,"capability_id":capability_id,"feature_id":feature_id}
    except BaseException:c.rollback();raise
def list_checkpoints(s,rid,limit=100):
    return [dict(x) for x in s.conn.execute("SELECT c.*, EXISTS(SELECT 1 FROM checkpoint_pin p WHERE p.checkpoint_id=c.id) AS pinned, (SELECT count(*) FROM checkpoint_file f WHERE f.checkpoint_id=c.id) AS files, (SELECT r.checkpoint_id FROM source_revision r JOIN capability_version v ON v.id=c.version_id WHERE r.root_id=c.root_id AND r.revision=v.basis ORDER BY r.rowid DESC LIMIT 1) AS project_revision_checkpoint FROM source_checkpoint c WHERE root_id=? ORDER BY rowid DESC LIMIT ?",(rid,min(200,max(1,int(limit)))))]
def entries(s,rid,cid):
    cp=s.conn.execute("SELECT * FROM source_checkpoint WHERE id=? AND root_id=?",(cid,rid)).fetchone()
    if not cp:raise ValueError("Checkpoint outside scope")
    data=dict(cp)
    ctx=s.conn.execute("SELECT basis,capability_id,feature_id FROM checkpoint_context WHERE checkpoint_id=? AND root_id=?",(cid,rid)).fetchone() if s.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='checkpoint_context'").fetchone() else None
    data["context"]=dict(ctx) if ctx else None
    return data,[dict(x) for x in s.conn.execute("SELECT path,sha256,mode FROM checkpoint_file WHERE checkpoint_id=? ORDER BY path",(cid,))]
def compare(s,rid,cid,paths=None):
    from .restore_impact import related_capabilities,preview
    cp,files=entries(s,rid,cid);base=root(s,rid)
    if cp["kind"]=="AUTO_PROJECT":
        from .inventory import scan
        target={f["path"] for f in files}
        for a in scan(base):
            if a["status"]=="present" and a["sha256"] and a["path"] not in target:
                files.append({"path":a["path"],"sha256":None,"mode":None})
    selected={x["path"] for x in files} if paths is None else set(paths)
    if not selected or not selected.issubset({x["path"] for x in files}):raise ValueError("Select existing checkpoint paths")
    out=[]
    for f in files:
        rel=f["path"]
        if rel not in selected:continue
        h,mode,_=inspect_file(base,rel)
        verify_object(s.conn,f["sha256"])
        # Shared capability references are warnings, never an assertion of complete impact.
        related=related_capabilities(s.conn,rid,rel)
        out.append({"path":rel,"current_sha256":h,"target_sha256":f["sha256"],"current_mode":mode,"target_mode":f["mode"],"state":"MATCHING" if h==f["sha256"] and (h is None or mode==f["mode"]) else "REMOVE" if f["sha256"] is None else "CHANGED" if h else "MISSING","related_capabilities":related})
    impact=preview(s,rid,cp,out)
    raw=json.dumps({"root":rid,"checkpoint":cid,"files":out,"impact":impact},sort_keys=True,separators=(",",":"))
    return {"checkpoint":cp,"files":out,"impact":impact,"confirmation":"RESTORE "+digest(raw.encode()),"scope":"COMPLETE_INDEXED_REVISION" if cp["kind"]=="AUTO_PROJECT" and paths is None else "WHOLE_SELECTED_FILES","warning":"Shared files may contain unrelated edits. Review changes and stop concurrent editors before restore. Runtime checks must be rerun."}
def write(c,base,rel,target_hash,mode,expected,expected_mode):
    p=path_at(base,rel)
    if inspect_file(base,rel)[:2]!=(expected,expected_mode):raise ValueError("Concurrent change: "+rel)
    if target_hash is None:
        if expected is not None:p.unlink()
        return
    p.parent.mkdir(parents=True,exist_ok=True);p=path_at(base,rel)
    fd,tmp=tempfile.mkstemp(prefix=".yakindex-restore-",dir=p.parent)
    try:
        with os.fdopen(fd,"wb") as f,open_object(c,target_hash) as src:
            h=hashlib.sha256()
            while chunk:=src.read(CHUNK):h.update(chunk);f.write(chunk)
            if h.hexdigest()!=target_hash:raise ValueError("Checkpoint object missing or corrupt")
            f.flush();os.fsync(f.fileno())
        if mode is not None:os.chmod(tmp,mode)
        if inspect_file(base,rel)[:2]!=(expected,expected_mode):raise ValueError("Concurrent change: "+rel)
        os.replace(tmp,path_at(base,rel))
    finally:Path(tmp).unlink(missing_ok=True)
def restore_lock(s,rid):
    from contextlib import contextmanager
    @contextmanager
    def acquire():
        s.root(rid)
        path=s.db.parent/(s.db.name+".restore-"+rid+".lock")
        with path.open("a+b") as stream:
            if os.name=="nt":
                import msvcrt
                stream.seek(0,os.SEEK_END)
                if not stream.tell():stream.write(b"0");stream.flush()
                stream.seek(0)
                try:msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
                except OSError:raise ValueError("Restore already running")
            else:
                import fcntl
                try:fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                except OSError:raise ValueError("Restore already running")
            yield
    return acquire()

def restore(s,rid,cid,paths,confirmation):
    with restore_lock(s,rid):return _restore(s,rid,cid,paths,confirmation)

def _restore(s,rid,cid,paths,confirmation):
    if not isinstance(paths,list) or not paths:raise ValueError("Explicit paths required")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        plan=compare(s,rid,cid,paths)
        if confirmation!=plan["confirmation"]:raise ValueError("Restore plan changed or confirmation invalid")
        changes=[f for f in plan["files"] if f["state"]!="MATCHING"]
        if not changes:c.rollback();return {"state":"ALREADY_MATCHING"}
        if c.execute("SELECT 1 FROM restore_event WHERE root_id=? AND state IN ('PENDING','PARTIAL_RECOVERY_REQUIRED')",(rid,)).fetchone():raise ValueError("Unresolved restore journal; inspect before another restore")
        safety=checkpoint(s,rid,"Before restore "+cid,{f["path"]:f["current_sha256"] for f in changes},kind="SAFETY")
        event=uid();at=now();c.execute("INSERT INTO restore_event VALUES(?,?,?,?,?,?,?,?,?)",(event,rid,cid,safety["checkpoint_id"],json.dumps(plan),"PENDING",at,at,""));c.commit()
    except BaseException:c.rollback();raise
    base=root(s,rid);done=[];state="RESTORED";detail=""
    try:
        for f in changes:
            write(c,base,f["path"],f["target_sha256"],f["target_mode"],f["current_sha256"],f["current_mode"]);done.append(f)
        for f in changes:
            if inspect_file(base,f["path"])[:2]!=(f["target_sha256"],f["target_mode"]):raise ValueError("Read-back failed: "+f["path"])
    except (OSError,ValueError) as exc:
        state="ROLLED_BACK";detail=str(exc)
        for f in reversed(done):
            try:write(c,base,f["path"],f["current_sha256"],f["current_mode"],f["target_sha256"],f["target_mode"])
            except (OSError,ValueError) as err:state="PARTIAL_RECOVERY_REQUIRED";detail+="; "+str(err)
    # The failing write itself may already have changed the file. Do not report
    # rollback merely because all previously completed writes were undone.
    if state=="ROLLED_BACK":
        for f in changes:
            try:
                if inspect_file(base,f["path"])[:2]!=(f["current_sha256"],f["current_mode"]):state="PARTIAL_RECOVERY_REQUIRED"
            except (OSError,ValueError):state="PARTIAL_RECOVERY_REQUIRED"
    with c:c.execute("UPDATE restore_event SET state=?,updated_at=?,detail=? WHERE id=?",(state,now(),detail,event))
    return {"state":state,"restore_id":event,"safety_checkpoint_id":safety["checkpoint_id"],"detail":detail,"files":[f["path"] for f in changes],"index_refresh_required":True,"runtime_reverification_required":True}
def events(s,rid):return [dict(r) for r in s.conn.execute("SELECT * FROM restore_event WHERE root_id=? ORDER BY rowid DESC LIMIT 100",(rid,))]


def inspect_restore(s,rid,restore_id):
    """Observe interrupted journal without replaying any write."""
    rec=s.conn.execute("SELECT * FROM restore_event WHERE root_id=? AND id=?",(rid,restore_id)).fetchone()
    if not rec:raise ValueError("Restore outside scope")
    plan=json.loads(rec["plan"]);base=root(s,rid);rows=[]
    for f in plan["files"]:
        try:h,mode,_=inspect_file(base,f["path"])
        except (OSError,ValueError):
            rows.append({"path":f["path"],"state":"UNKNOWN"});continue
        old=(f["current_sha256"],f["current_mode"]);new=(f["target_sha256"],f["target_mode"])
        state="MATCHING_BOTH" if (h,mode)==old==new else "ORIGINAL" if (h,mode)==old else "TARGET" if (h,mode)==new else "DIVERGED"
        rows.append({"path":f["path"],"state":state,"sha256":h,"mode":mode})
    states={x["state"] for x in rows}
    outcome="ORIGINAL" if states<={"ORIGINAL","MATCHING_BOTH"} else "TARGET" if states<={"TARGET","MATCHING_BOTH"} else "PARTIAL_RECOVERY_REQUIRED"
    data={"restore_id":restore_id,"journal_state":rec["state"],"observed_outcome":outcome,"files":rows}
    data["confirmation"]="RECONCILE "+digest(json.dumps(data,sort_keys=True).encode())
    return data

def reconcile_restore(s,rid,restore_id,confirmation):
    with restore_lock(s,rid):return _reconcile_restore(s,rid,restore_id,confirmation)

def _reconcile_restore(s,rid,restore_id,confirmation):
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        data=inspect_restore(s,rid,restore_id)
        if data["confirmation"]!=confirmation:raise ValueError("Restore journal changed")
        if data["journal_state"] not in {"PENDING","PARTIAL_RECOVERY_REQUIRED"} or data["observed_outcome"] not in {"ORIGINAL","TARGET"}:raise ValueError("Unresolved restore journal")
        state="ROLLED_BACK" if data["observed_outcome"]=="ORIGINAL" else "RESTORED"
        c.execute("UPDATE restore_event SET state=?,updated_at=?,detail=? WHERE root_id=? AND id=?",(state,now(),"OWNER_CONFIRMED_OBSERVED_FILES",rid,restore_id))
        c.commit();return {**data,"state":state,"index_refresh_required":True,"runtime_reverification_required":True}
    except BaseException:c.rollback();raise
