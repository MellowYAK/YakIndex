"""Persistent root-scoped orchestration; existing jobs and proposals remain authoritative."""
import json
from .workspace import uid,now
from . import semantics,workflow,jobs,ledger
from .request_audit import current_request
SCHEMA=(
    """CREATE TABLE work_session(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),request_key TEXT,initial_basis INTEGER NOT NULL,job_id TEXT REFERENCES index_job(id),created_at TEXT NOT NULL,finalized_at TEXT,final_basis INTEGER,UNIQUE(root_id,request_key))""",
    """CREATE TABLE work_session_event(id TEXT PRIMARY KEY,session_id TEXT NOT NULL REFERENCES work_session(id),request_id TEXT,kind TEXT NOT NULL,basis INTEGER NOT NULL,created_at TEXT NOT NULL,refs TEXT NOT NULL)""",
    """CREATE INDEX work_session_root ON work_session(root_id,created_at)""",
    """CREATE INDEX work_session_event_parent ON work_session_event(session_id,created_at)""",
)
RANK={"read":0,"write":1,"review":2,"owner":3}
def row(s,rid,wid):
    r=s.conn.execute("SELECT * FROM work_session WHERE root_id=? AND id=?",(rid,wid)).fetchone()
    if r is None:raise ValueError("Workflow outside scope")
    return dict(r)
def event(s,wid,kind,basis,refs):
    s.conn.execute("INSERT INTO work_session_event VALUES(?,?,?,?,?,?,?)",(uid(),wid,current_request.get(),kind,basis,now(),json.dumps(refs,sort_keys=True)))
def start(s,rid,role,limit=4,request_key=None,defer=False,job_id=None,workflow_id=None,feature_id=None):
    s.root(rid)
    if type(limit) is not int or not 1<=limit<=8:raise ValueError("limit must be 1..8")
    if RANK[role]<1:raise ValueError("Operation outside granted role")
    if request_key is not None and (not isinstance(request_key,str) or not request_key.strip() or len(request_key)>200):raise ValueError("Invalid request key")
    c=s.conn
    if job_id is not None:jobs.status(s,rid,job_id)
    c.execute("BEGIN IMMEDIATE")
    try:
        if workflow_id:
            w=row(s,rid,workflow_id)
            if w["finalized_at"]:raise ValueError("Workflow already finalized")
            if job_id and w["job_id"] and job_id!=w["job_id"]:raise ValueError("Workflow job conflict")
        else:
            w=c.execute("SELECT * FROM work_session WHERE root_id=? AND request_key=?",(rid,request_key)).fetchone() if request_key else None
            if w:
                w=dict(w)
                if job_id and w["job_id"] and job_id!=w["job_id"]:raise ValueError("Workflow job conflict")
            else:
                wid=uid()
                c.execute("INSERT INTO work_session VALUES(?,?,?,?,?,?,NULL,NULL)",(wid,rid,request_key,semantics.revision(s,rid),job_id,now()))
                w=row(s,rid,wid);event(s,wid,"STARTED",w["initial_basis"],{})
        if feature_id:
            feature=c.execute("SELECT state FROM future_feature WHERE root_id=? AND id=?",(rid,feature_id)).fetchone()
            if not feature or feature["state"] in {"REJECTED","MERGED"}:raise ValueError("Feature unavailable")
            if w["finalized_at"]:raise ValueError("Workflow already finalized")
            if c.execute("INSERT OR IGNORE INTO work_session_feature VALUES(?,?)",(w["id"],feature_id)).rowcount:
                event(s,w["id"],"FEATURE_LINKED",semantics.revision(s,rid),{"feature_id":feature_id})
        c.commit()
    except BaseException:c.rollback();raise
    if w["finalized_at"]:return status(s,rid,role,w["id"],limit)
    result=workflow.prepare(s,rid,limit,"workflow:"+w["id"],defer,w["job_id"] or job_id)
    with c:
        changed=c.execute("UPDATE work_session SET job_id=? WHERE id=? AND root_id=? AND job_id IS NULL",(result["job_id"],w["id"],rid)).rowcount
        if changed:event(s,w["id"],"JOB_LINKED",semantics.revision(s,rid),{"job_id":result["job_id"]})
    return {**result,**status(s,rid,role,w["id"],limit)}
def status(s,rid,role,wid=None,limit=4):
    s.root(rid)
    if type(limit) is not int or not 1<=limit<=8:raise ValueError("limit must be 1..8")
    if wid:w=row(s,rid,wid)
    else:
        r=s.conn.execute("SELECT * FROM work_session WHERE root_id=? ORDER BY rowid DESC LIMIT 1",(rid,)).fetchone()
        w=dict(r) if r else None
    audit=workflow.audit(s,rid,limit);basis=audit["basis_revision"];c=s.conn
    missing=[dict(x) for x in c.execute("""SELECT k.id,k.name FROM capability k WHERE k.root_id=? AND k.semantic_state='CONFIRMED' AND NOT EXISTS(SELECT 1 FROM capability_version v WHERE v.capability_id=k.id) ORDER BY k.id LIMIT ?""",(rid,limit))]
    stale=[]
    for v in c.execute("SELECT v.* FROM capability_version v JOIN capability k ON k.id=v.capability_id WHERE k.root_id=? AND v.rowid=(SELECT max(w.rowid) FROM capability_version w WHERE w.capability_id=k.id)",(rid,)):
        if ledger.source_status(c,rid,v)["state"]!="CURRENT" and len(stale)<limit:stale.append({"id":v["id"],"capability_id":v["capability_id"]})
    action=audit["next_action"]
    if action and action["operation"]=="review_queue_status" and RANK[role]>=RANK["review"] and audit["review_queue"]["available_units"]:
        action={"operation":"review_queue_claim","arguments":{"root_id":rid},"required_role":"review","reason":"DEEP_REVIEW_REQUIRED"}
    if action:action={**action,"arguments":{"root_id":rid,**action.get("arguments",{})}}
    job=jobs.status(s,rid,w["job_id"]) if w and w["job_id"] else None
    state=audit["state"]
    if job and job["state"]!="COMPLETE":
        state="TECHNICAL_JOB_"+job["state"]
        action={"operation":"job_status","arguments":{"root_id":rid,"job_id":job["id"]},"required_role":"read","reason":"TECHNICAL_JOB_REQUIRES_INSPECTION"}
    elif not action and (missing or stale):
        state="LEDGER_WORK_PENDING"
        action={"operation":"capability_get","arguments":{"root_id":rid,"capability_id":missing[0]["id"] if missing else stale[0]["capability_id"]},"required_role":"read","reason":"VERSION_SOURCE_REVIEW_REQUIRED"}
    from . import future_features
    features=[]
    if w:
        for f in c.execute("SELECT feature_id FROM work_session_feature WHERE session_id=?",(w["id"],)):
            st=future_features.status(s,rid,f[0]);features.append(st)
    incomplete=next((x for x in features if x["evidence_state"]!="SOURCE_LINKED" or x["requirements_source_linked"]<x["requirements_total"] or x["blocked_by"]),None)
    if not action and incomplete:
        state="FEATURE_LINKAGE_PENDING"
        action={"operation":"feature_status","arguments":{"root_id":rid,"feature_id":incomplete["feature_id"]},"required_role":"read","reason":"REVIEW_SOURCE_EVIDENCE"}
    if w and not action and state=="INDEXED_SCOPE_REVIEWED":state="READY_TO_FINALIZE"
    if w and w["finalized_at"]:
        state="COMPLETE" if w["final_basis"]==basis and state=="READY_TO_FINALIZE" else "STALE"
        if state=="COMPLETE":action=None
    if state=="READY_TO_FINALIZE":action={"operation":"work_finalize","arguments":{"root_id":rid,"workflow_id":w["id"],"expected_revision":basis},"required_role":"review"}
    allowed=bool(action and RANK[role]>=RANK.get(action["required_role"],99))
    return {**audit,"workflow_id":w["id"] if w else None,"state":state,"basis":basis,"request_id":current_request.get(),"role":role,"can_continue":allowed,"blocker":None if allowed or state=="COMPLETE" else ("ROLE_REQUIRED" if action else state),"next_action":action,"refs":{"job_id":w["job_id"] if w else None},"ledger_gaps":{"missing_versions":missing,"stale_versions":stale},"session":w,"linked_features":features,"result_code":"OK"}
def listing(s,rid,limit=50,offset=0):
    s.root(rid);limit=min(100,max(1,int(limit)));offset=max(0,int(offset))
    rows=[dict(r) for r in s.conn.execute("SELECT * FROM work_session WHERE root_id=? ORDER BY rowid DESC LIMIT ? OFFSET ?",(rid,limit+1,offset))]
    return {"items":rows[:limit],"next_cursor":offset+limit if len(rows)>limit else None}
def finalize(s,rid,role,wid,expected_revision):
    if RANK[role]<2:raise ValueError("Operation outside granted role")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        data=status(s,rid,role,wid)
        if data["state"]!="READY_TO_FINALIZE" or data["basis"]!=expected_revision:raise ValueError("Workflow incomplete or stale")
        if semantics.revision(s,rid)!=expected_revision:raise ValueError("STALE basis")
        w=row(s,rid,wid)
        if w["finalized_at"]:raise ValueError("Workflow already finalized")
        from . import future_features
        future_features.record_reconciliation(s,rid,expected_revision)
        c.execute("UPDATE work_session SET finalized_at=?,final_basis=? WHERE id=? AND root_id=?",(now(),expected_revision,wid,rid))
        event(s,wid,"SOURCE_WORK_FINALIZED",expected_revision,{"job_id":w["job_id"],"runtime_verification":"NOT_INFERRED"})
        c.commit()
    except BaseException:c.rollback();raise
    return status(s,rid,role,wid)
