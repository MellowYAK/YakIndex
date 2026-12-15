"""Owner-local observation of build artifacts and managed service identity.
No model-controlled command execution. External reports remain UNVERIFIED.
"""
import hashlib,json,stat
from pathlib import Path,PurePosixPath
from . import ledger
from .workspace import uid,now

def checked_file(base,name):
    rel=PurePosixPath(name)
    if not name or rel.is_absolute() or ".." in rel.parts or "\\" in name or ":" in name:raise ValueError("Invalid artifact path")
    p=base.joinpath(*rel.parts)
    if not p.resolve(strict=True).is_relative_to(base):raise ValueError("Artifact outside bundle")
    for part in (p,*p.parents):
        if part==base:break
        st=part.lstat()
        if stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:raise ValueError("Artifact link not allowed")
    if not p.is_file():raise ValueError("Artifact unavailable")
    return p

def file_hash(path):
    with path.open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()

def record(s,rid,vid,kind,actual,digest,metadata):
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        v=ledger._version(s,rid,vid)
        if not ledger.current(s,rid,vid):raise ValueError("STALE version source")
        if not v["commit_id"] or metadata.get("source_commit")!=v["commit_id"]:raise ValueError("Artifact commit mismatch")
        old=c.execute("SELECT e.id FROM evidence e JOIN evidence_provenance p ON p.evidence_id=e.id WHERE e.version_id=? AND p.kind=? AND p.artifact_sha256=? AND e.trust='LOCAL_OBSERVATION'",(vid,kind,digest)).fetchone()
        if old:c.commit();return {"evidence_id":old[0],"duplicate":True,"states":ledger._state(c,vid)}
        eid=uid();at=now()
        c.execute("INSERT INTO evidence VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(eid,vid,"LOCAL_OBSERVATION",kind,ledger.js(v["commit_id"]),ledger.js(actual),"OBSERVED",None,None,at,None,ledger.js({}),"local-owner"))
        c.execute("INSERT INTO evidence_provenance VALUES(?,?,?,?,?,?,?,?)",(eid,rid,kind,v["commit_id"],None,digest,at,ledger.js(metadata)))
        axis,value={"BUILD":("deployment","BUILT"),"DEPLOYMENT":("deployment","DEPLOYED"),"ACTIVATION":("activation","ACTIVE")}[kind]
        if not (kind=="BUILD" and ledger._state(c,vid)["deployment"]=="DEPLOYED"):
            ledger._event(c,vid,axis,value,"Local artifact or managed runtime observation","local-owner",eid)
        c.commit();return {"evidence_id":eid,"states":ledger._state(c,vid),"runtime_verification":"NOT_INFERRED"}
    except BaseException:c.rollback();raise

def build(s,rid,vid,bundle):
    base=Path(bundle).resolve(strict=True);p=checked_file(base,"manifest.json")
    if p.stat().st_size>4_000_000:raise ValueError("Invalid build manifest")
    manifest=json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(manifest.get("files"),list) or not manifest["files"] or len(manifest["files"])>20000:raise ValueError("Invalid build manifest")
    v=ledger._version(s,rid,vid)
    if manifest.get("source_commit")!=v["commit_id"]:raise ValueError("Artifact commit mismatch")
    seen=set();wheels=[]
    for item in manifest["files"]:
        name=item["name"]
        if name in seen:raise ValueError("Duplicate artifact")
        seen.add(name);path=checked_file(base,name)
        if path.stat().st_size!=item["bytes"] or file_hash(path)!=item["sha256"]:raise ValueError("Artifact integrity failure")
        if name.endswith(".whl"):wheels.append(item["sha256"])
    if len(wheels)!=1:raise ValueError("Build wheel unavailable")
    metadata={"source_commit":manifest["source_commit"],"version":manifest.get("version"),"built_at":manifest.get("built_at"),"wheel_sha256":wheels[0],"files":len(seen)}
    return record(s,rid,vid,"BUILD",metadata,file_hash(p),metadata)

def installed(s,rid,vid,folder,active=False):
    from .about import marker
    base=Path(folder).resolve(strict=True);p=checked_file(base,"installed.json")
    m=json.loads(p.read_text(encoding="utf-8"));identity=marker(base)
    v=ledger._version(s,rid,vid)
    if not identity or identity["source_commit"]!=v["commit_id"]:raise ValueError("Installed commit mismatch")
    built=s.conn.execute("SELECT 1 FROM evidence_provenance p JOIN evidence e ON e.id=p.evidence_id WHERE p.root_id=? AND e.version_id=? AND e.trust='LOCAL_OBSERVATION' AND p.kind='BUILD' AND json_extract(p.metadata,'$.wheel_sha256')=?",(rid,vid,m.get("wheel_sha256"))).fetchone()
    if not built:raise ValueError("Matching build evidence required")
    metadata={**identity,"wheel_sha256":m["wheel_sha256"]}
    kind="DEPLOYMENT"
    if active:
        from .launcher import read_state,state_path,describe,request
        state=read_state(state_path(s.db))
        if not state or describe(state)["state"]!="ACTIVE":raise ValueError("Managed service not active")
        about=request(state,"about")
        if about.get("source_commit")!=v["commit_id"] or about.get("version")!=identity["version"]:raise ValueError("Active source mismatch")
        kind="ACTIVATION";metadata["instance_id"]=state["instance_id"]
    digest=hashlib.sha256(ledger.js(metadata).encode()).hexdigest()
    return record(s,rid,vid,kind,metadata,digest,metadata)
