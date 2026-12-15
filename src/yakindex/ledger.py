"""Append-only capability version ledger and explicit evidence trust boundaries."""
import hashlib,json,platform,sys
from .workspace import uid,now
from . import semantics
SCHEMA="""
CREATE TABLE capability_version(id TEXT PRIMARY KEY,capability_id TEXT NOT NULL REFERENCES capability(id),human_version TEXT NOT NULL,parent_id TEXT REFERENCES capability_version(id),basis INTEGER NOT NULL,commit_id TEXT,source_basis TEXT NOT NULL,behavior TEXT NOT NULL,expected TEXT NOT NULL,changes TEXT NOT NULL,limitations TEXT NOT NULL,created_at TEXT NOT NULL,actor TEXT NOT NULL,UNIQUE(capability_id,human_version));
CREATE TABLE version_event(id TEXT PRIMARY KEY,version_id TEXT NOT NULL REFERENCES capability_version(id),axis TEXT NOT NULL,value TEXT NOT NULL,reason TEXT NOT NULL,evidence_id TEXT,actor TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE INDEX version_events ON version_event(version_id,axis,created_at);
CREATE TABLE evidence(id TEXT PRIMARY KEY,version_id TEXT NOT NULL REFERENCES capability_version(id),trust TEXT NOT NULL,check_name TEXT NOT NULL,expected TEXT NOT NULL,actual TEXT NOT NULL,result TEXT NOT NULL,started_at TEXT,finished_at TEXT,recorded_at TEXT NOT NULL,artifact_sha256 TEXT,environment TEXT NOT NULL,actor TEXT NOT NULL);
CREATE TABLE defect(id TEXT PRIMARY KEY,capability_id TEXT NOT NULL REFERENCES capability(id),version_id TEXT NOT NULL REFERENCES capability_version(id),evidence_id TEXT NOT NULL REFERENCES evidence(id),symptom TEXT NOT NULL,root_cause TEXT,created_at TEXT NOT NULL);
CREATE TABLE repair(id TEXT PRIMARY KEY,defect_id TEXT NOT NULL REFERENCES defect(id),fix_version_id TEXT NOT NULL REFERENCES capability_version(id),evidence_id TEXT NOT NULL REFERENCES evidence(id),created_at TEXT NOT NULL);
PRAGMA user_version=5;
"""
AXES={"implementation":"IN_DEVELOPMENT","verification":"NOT_RUN","activation":"NOT_ACTIVE","deployment":"NOT_BUILT","acceptance":"NOT_ACCEPTED","source_review":"NOT_REVIEWED"}
def js(obj):return json.dumps(obj,ensure_ascii=True,sort_keys=True,separators=(",",":"))
def _version(s,rid,vid):
    row=s.conn.execute("SELECT v.* FROM capability_version v JOIN capability c ON c.id=v.capability_id WHERE v.id=? AND c.root_id=?",(vid,rid)).fetchone()
    if not row:raise ValueError("Version outside scope")
    return dict(row)
def _state(c,vid):
    result=dict(AXES)
    for row in c.execute("SELECT axis,value FROM version_event WHERE version_id=? ORDER BY rowid",(vid,)):result[row["axis"]]=row["value"]
    return result
def _event(c,vid,axis,value,reason,actor,evidence=None):
    c.execute("INSERT INTO version_event VALUES(?,?,?,?,?,?,?,?)",(uid(),vid,axis,value,reason,evidence,actor,now()))
def version_record(s,rid,cid,label,changes,limitations,expected_revision,actor="local-owner"):
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        if semantics.revision(s,rid)!=expected_revision:raise ValueError("STALE revision")
        cap=semantics.capability(s,rid,cid)
        if cap["semantic_state"]!="CONFIRMED":raise ValueError("Confirm current semantic mapping first")
        if not label.strip() or len(label)>80 or not changes.strip() or len(changes)>4000 or len(limitations)>4000:raise ValueError("Invalid version metadata")
        links=cap["links"]
        if not links:raise ValueError("No source links")
        for link in links:
            asset=c.execute("SELECT * FROM asset WHERE id=? AND root_id=?",(link["asset_id"],rid)).fetchone()
            if not asset or asset["status"]!="present" or asset["sha256"]!=link["sha256"]:raise ValueError("STALE source basis")
        prev=c.execute("SELECT id FROM capability_version WHERE capability_id=? ORDER BY rowid DESC LIMIT 1",(cid,)).fetchone()
        gen=c.execute("SELECT commit_id,branch FROM generation WHERE root_id=? AND revision=?",(rid,expected_revision)).fetchone()
        vid=uid();basis=[{"asset_id":l["asset_id"],"sha256":l["sha256"],"path":c.execute("SELECT path FROM asset WHERE root_id=? AND id=?",(rid,l["asset_id"])).fetchone()[0],"branch":gen["branch"] if gen else None} for l in links]
        c.execute("INSERT INTO capability_version VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(vid,cid,label,prev["id"] if prev else None,expected_revision,gen["commit_id"] if gen else None,js(basis),cap["behavior"],cap["expected"],changes,limitations,now(),actor))
        from .recovery import capture_version
        checkpoint=capture_version(s,rid,vid,label,links)
        _event(c,vid,"implementation","IMPLEMENTED","Source-bound version recorded",actor)
        _event(c,vid,"source_review","SOURCE_REVIEWED","Confirmed mapping on captured source basis",actor)
        c.commit();return {**_version(s,rid,vid),"states":_state(c,vid),"checkpoint":checkpoint}
    except BaseException:c.rollback();raise
def source_status(c,rid,v):
    """Compare immutable source identity. Never rewrite historical evidence."""
    gaps=[]
    for item in json.loads(v["source_basis"]):
        a=c.execute("SELECT status,sha256,path FROM asset WHERE root_id=? AND id=?",(rid,item["asset_id"])).fetchone()
        path=item.get("path")
        if path is None:
            old=c.execute("SELECT path FROM asset_history WHERE asset_id=? AND revision<=? ORDER BY revision DESC LIMIT 1",(item["asset_id"],v["basis"])).fetchone()
            path=old["path"] if old else None
        reason=None
        if not a or a["status"]!="present":reason="SOURCE_NOT_PRESENT"
        elif a["sha256"]!=item["sha256"]:reason="SOURCE_HASH_CHANGED"
        elif path is None:reason="HISTORICAL_PATH_UNKNOWN"
        elif a["path"]!=path:reason="SOURCE_PATH_CHANGED"
        if reason:gaps.append({"asset_id":item["asset_id"],"reason":reason,"historical_path":path})
    return {"state":"REVIEW_REQUIRED" if gaps else "CURRENT","gaps":gaps}

def current(s,rid,vid):
    return source_status(s.conn,rid,_version(s,rid,vid))["state"]=="CURRENT"
def invalidate(c,rid):
    rows=c.execute("SELECT v.* FROM capability_version v JOIN capability cap ON cap.id=v.capability_id WHERE cap.root_id=? AND v.rowid=(SELECT max(w.rowid) FROM capability_version w WHERE w.capability_id=v.capability_id)",(rid,)).fetchall()
    for v in rows:
        changed=source_status(c,rid,v)["state"]!="CURRENT"
        if changed:
            states=_state(c,v["id"])
            if states["verification"]!="STALE":_event(c,v["id"],"verification","STALE","Linked source changed","index")
            if states["source_review"]!="STALE":_event(c,v["id"],"source_review","STALE","Source identity changed","index")
def external_evidence(s,rid,vid,check_name,expected,actual,actor):
    _version(s,rid,vid)
    eid=uid()
    with s.conn:s.conn.execute("INSERT INTO evidence VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(eid,vid,"EXTERNAL_CLAIM",check_name,js(expected),js(actual),"UNVERIFIED",None,None,now(),None,js({}),actor))
    return {"evidence_id":eid,"result":"UNVERIFIED","verification":_state(s.conn,vid)["verification"]}
def local_check(s,rid,vid,check_name,expected,actual,started_at,finished_at,exit_code,artifact,actor="local-check-runner"):
    # Local trusted integration only; not exposed as an MCP/API tool.
    if not isinstance(artifact,bytes) or not artifact or len(artifact)>2000000:raise ValueError("Invalid check artifact")
    from datetime import datetime
    start=datetime.fromisoformat(started_at);end=datetime.fromisoformat(finished_at)
    if start.tzinfo is None or end.tzinfo is None or start>end:raise ValueError("Invalid check timestamps")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        v=_version(s,rid,vid)
        if not current(s,rid,vid):raise ValueError("STALE version source")
        passed=exit_code==0 and expected==actual
        digest=hashlib.sha256(artifact).hexdigest();folder=s.db.parent/"evidence";folder.mkdir(parents=True,exist_ok=True);target=folder/(digest+".bin")
        if not target.exists():target.write_bytes(artifact)
        if hashlib.sha256(target.read_bytes()).hexdigest()!=digest:raise ValueError("Artifact integrity failure")
        eid=uid();result="PASS" if passed else "FAIL"
        c.execute("INSERT INTO evidence VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(eid,vid,"LOCAL_CHECK",check_name,js(expected),js(actual),result,started_at,finished_at,now(),digest,js({"python":sys.version,"platform":platform.platform(),"exit_code":exit_code}),actor))
        previous_pass=c.execute("SELECT 1 FROM evidence e JOIN capability_version v ON v.id=e.version_id WHERE v.capability_id=? AND e.trust='LOCAL_CHECK' AND e.result='PASS' AND v.id<>?",(v["capability_id"],vid)).fetchone()
        pending_failure=c.execute("SELECT 1 FROM evidence e WHERE e.version_id=? AND e.trust='LOCAL_CHECK' AND e.result='FAIL' AND e.rowid=(SELECT max(x.rowid) FROM evidence x WHERE x.version_id=e.version_id AND x.check_name=e.check_name AND x.trust='LOCAL_CHECK')",(vid,)).fetchone()
        state="VERIFIED" if passed and not pending_failure else ("REGRESSION" if previous_pass else "FAILED")
        c.execute("INSERT INTO evidence_provenance VALUES(?,?,?,?,?,?,?,?)",(eid,rid,"LOCAL_CHECK",v["commit_id"],None,digest,now(),js({"exit_code":exit_code,"started_at":started_at,"finished_at":finished_at})))
        _event(c,vid,"verification",state,"Actual local check compared expected/actual",actor,eid)
        c.commit();return {"evidence_id":eid,"result":result,"verification":state,"artifact_sha256":digest}
    except BaseException:c.rollback();raise
def defect_record(s,rid,vid,eid,symptom,root_cause=None):
    v=_version(s,rid,vid)
    e=s.conn.execute("SELECT * FROM evidence WHERE id=? AND version_id=?",(eid,vid)).fetchone()
    if not e or e["result"]!="FAIL" or e["trust"]!="LOCAL_CHECK":raise ValueError("Observed failed check required")
    did=uid()
    with s.conn:s.conn.execute("INSERT INTO defect VALUES(?,?,?,?,?,?,?)",(did,v["capability_id"],vid,eid,symptom,root_cause,now()))
    return {"defect_id":did}
def repair_record(s,rid,did,vid,eid):
    v=_version(s,rid,vid)
    d=s.conn.execute("SELECT * FROM defect WHERE id=? AND capability_id=?",(did,v["capability_id"])).fetchone()
    e=s.conn.execute("SELECT * FROM evidence WHERE id=? AND version_id=?",(eid,vid)).fetchone()
    if not d or not e or e["trust"]!="LOCAL_CHECK" or e["result"]!="PASS" or not current(s,rid,vid):raise ValueError("Current passed repair evidence required")
    if d["version_id"]==vid:raise ValueError("Repair must link a new version")
    repair_id=uid()
    with s.conn:s.conn.execute("INSERT INTO repair VALUES(?,?,?,?,?)",(repair_id,did,vid,eid,now()))
    return {"repair_id":repair_id}
def history(s,rid,cid):
    semantics.capability(s,rid,cid)
    out=[]
    for row in s.conn.execute("SELECT * FROM capability_version WHERE capability_id=? ORDER BY rowid",(cid,)):
        v=dict(row);vid=v["id"];v["states"]=_state(s.conn,vid);v["source_status"]=source_status(s.conn,rid,v)
        v["checkpoint"]=next((dict(x) for x in s.conn.execute("SELECT id AS checkpoint_id,kind,created_at FROM source_checkpoint WHERE version_id=?",(vid,))),None)
        v["events"]=[dict(e) for e in s.conn.execute("SELECT * FROM version_event WHERE version_id=? ORDER BY rowid",(vid,))]
        v["evidence"]=[dict(e) for e in s.conn.execute("SELECT e.*,p.kind AS evidence_kind,p.source_ref,p.metadata AS provenance FROM evidence e LEFT JOIN evidence_provenance p ON p.evidence_id=e.id AND p.root_id=? WHERE e.version_id=? ORDER BY e.rowid",(rid,vid))]
        v["feature_links"]=[dict(x) for x in s.conn.execute("SELECT f.id AS feature_id,f.title,l.requirement_id,l.id AS link_id FROM future_feature_link l JOIN future_feature f ON f.id=l.feature_id WHERE f.root_id=? AND l.kind='VERSION' AND l.target_id=?",(rid,vid))]
        out.append(v)
    defects=[]
    for row in s.conn.execute("SELECT * FROM defect WHERE capability_id=? ORDER BY rowid",(cid,)):
        d=dict(row);d["repairs"]=[dict(r) for r in s.conn.execute("SELECT * FROM repair WHERE defect_id=?",(d["id"],))];defects.append(d)
    return {"versions":out,"defects":defects}

def acceptance_record(s,rid,vid,decision,note,actor="local-owner"):
    _version(s,rid,vid)
    if decision not in {"CUSTOMER_ACCEPTED","REJECTED"} or not note.strip():raise ValueError("Explicit acceptance decision and note required")
    eid=uid();at=now()
    with s.conn:
        s.conn.execute("INSERT INTO evidence VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(eid,vid,"CUSTOMER_DECISION","CUSTOMER_ACCEPTANCE",js("EXPLICIT_DECISION"),js(note),decision,None,None,at,None,js({}),actor))
        _event(s.conn,vid,"acceptance",decision,note,actor,eid)
    return {"version_id":vid,"acceptance":decision,"evidence_id":eid}