"""Source-bound semantic batches, proposals and confirmation. No model runner."""
import json,hashlib,os
from datetime import datetime,timezone,timedelta
from .request_audit import current_request,identifier
from .workspace import uid,now

SCHEMA="""
CREATE TABLE analysis_batch(id TEXT PRIMARY KEY,root_id TEXT NOT NULL,basis INTEGER NOT NULL,assets TEXT NOT NULL,state TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE proposal(id TEXT PRIMARY KEY,batch_id TEXT NOT NULL REFERENCES analysis_batch(id),root_id TEXT NOT NULL,digest TEXT NOT NULL UNIQUE,actor TEXT NOT NULL,payload TEXT NOT NULL,state TEXT NOT NULL,created_at TEXT NOT NULL,reviewed_at TEXT,reviewer TEXT);
CREATE TABLE component(id TEXT PRIMARY KEY,root_id TEXT NOT NULL,name TEXT NOT NULL,responsibility TEXT NOT NULL,UNIQUE(root_id,name));
CREATE TABLE capability(id TEXT PRIMARY KEY,root_id TEXT NOT NULL,component_id TEXT NOT NULL REFERENCES component(id),parent_id TEXT REFERENCES capability(id),name TEXT NOT NULL,behavior TEXT NOT NULL,expected TEXT NOT NULL,semantic_state TEXT NOT NULL,UNIQUE(root_id,component_id,name));
CREATE TABLE capability_asset(capability_id TEXT NOT NULL REFERENCES capability(id),asset_id TEXT NOT NULL REFERENCES asset(id),sha256 TEXT NOT NULL,purpose TEXT NOT NULL,evidence TEXT NOT NULL,PRIMARY KEY(capability_id,asset_id));
CREATE TABLE semantic_event(id TEXT PRIMARY KEY,root_id TEXT NOT NULL,kind TEXT NOT NULL,object_id TEXT NOT NULL,actor TEXT NOT NULL,data TEXT NOT NULL,created_at TEXT NOT NULL);
PRAGMA user_version=3;
"""
def revision(s,rid):
    s.root(rid)
    return s.conn.execute("SELECT coalesce(max(revision),0) FROM generation WHERE root_id=?",(rid,)).fetchone()[0]

def _json(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=True,separators=(",",":"))

def _event(s,rid,kind,obj,actor,data):
    s.conn.execute("INSERT INTO semantic_event VALUES(?,?,?,?,?,?,?)",(uid(),rid,kind,obj,actor,_json(data),now()))

def coverage_current(s,rid):
    rows=s.conn.execute("""SELECT x.*,a.path AS current_path,
        (SELECT max(h.observed_at) FROM asset_history h WHERE h.asset_id=x.asset_id AND h.event='renamed_physical_identity_and_hash') AS last_rename
        FROM analysis_coverage x JOIN asset a ON a.id=x.asset_id AND a.root_id=x.root_id WHERE x.root_id=? ORDER BY x.rowid""",(rid,))
    out={}
    for row in rows:
        entry=dict(row)
        if entry["last_rename"] and entry["last_rename"]>entry["recorded_at"]:
            entry["historical_state"]=entry["state"];entry["state"]="STALE"
        out[(entry["asset_id"],entry["sha256"])]=entry
    from .deep_review import file_states
    deep=file_states(s.conn,rid)
    for (aid,h),entry in out.items():
        d=deep.get(aid)
        if d and h==d["sha256"] and d["state"]!="COMPLETE" and entry["state"] in {"COMPLETE","NO_CAPABILITY"}:
            entry["historical_state"]=entry["state"];entry["state"]="PARTIAL";entry["deep_review_state"]=d["state"]
    return out
def coverage_record(s,rid,aid,sha256,state,note,actor):
    if state not in {"COMPLETE","PARTIAL","NO_CAPABILITY"} or not isinstance(note,str) or not note.strip() or len(note)>4000:raise ValueError("Explicit coverage state and review note required")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        a=c.execute("SELECT * FROM asset WHERE root_id=? AND id=? AND status='present'",(rid,aid)).fetchone()
        if not a or a["kind"]!="source" or a["sha256"]!=sha256:raise ValueError("STALE or ineligible asset")
        linked=c.execute("SELECT 1 FROM capability_asset ca JOIN capability cap ON cap.id=ca.capability_id WHERE cap.root_id=? AND ca.asset_id=? AND ca.sha256=? AND cap.semantic_state='CONFIRMED'",(rid,aid,sha256)).fetchone()
        if state=="COMPLETE" and not linked:raise ValueError("Confirm at least one source-bound capability or mark NO_CAPABILITY")
        if state=="NO_CAPABILITY" and linked:raise ValueError("Existing confirmed mapping conflicts with NO_CAPABILITY")
        if state in {"COMPLETE","NO_CAPABILITY"}:
            from .deep_review import file_states
            if file_states(c,rid).get(aid,{}).get("state")!="COMPLETE":raise ValueError("DEEP_REVIEW_REQUIRED")
        # Recheck current disk content using the existing hash-bound reader.
        if s.file_read(rid,aid,1,1)["sha256"]!=sha256:raise ValueError("Source changed")
        entry={"id":uid(),"root_id":rid,"asset_id":aid,"sha256":sha256,"state":state,"note":note,"actor":actor,"recorded_at":now()}
        c.execute("INSERT INTO analysis_coverage VALUES(?,?,?,?,?,?,?,?)",tuple(entry.values()))
        c.commit();return entry
    except BaseException:c.rollback();raise
def _pending_assets(eligible,covered,reviews):
    def needs(a):
        key=(a["id"],a["sha256"]);state=reviews.get(key,{}).get("state")
        return not ((state=="COMPLETE" and key in covered) or (state=="NO_CAPABILITY" and key not in covered))
    pending=[a for a in eligible.values() if needs(a)]
    return sorted(pending,key=lambda a:((a["id"],a["sha256"]) in covered,a["path"]))

def analysis_plan(s,rid,max_files=6,asset_ids=None):
    """Prepare bounded local metadata; external clients fetch code only as needed."""
    if not 1<=max_files<=8:raise ValueError("max_files must be 1..8")
    c=s.conn;basis=revision(s,rid)
    eligible={a["id"]:a for a in s.assets(rid) if a["status"]=="present" and a["kind"]=="source" and a["sha256"] and a["size"] is not None and a["size"]<=2000000}
    covered={(r["asset_id"],r["sha256"]) for r in c.execute("SELECT ca.asset_id,ca.sha256 FROM capability_asset ca JOIN capability cap ON cap.id=ca.capability_id WHERE cap.root_id=? AND cap.semantic_state='CONFIRMED'",(rid,))}
    if asset_ids is not None and (len(asset_ids)>max_files or len(set(asset_ids))!=len(asset_ids) or any(a not in eligible for a in asset_ids)):raise ValueError("Invalid selected IDs")
    reviews=coverage_current(s,rid)
    candidates=_pending_assets(eligible,covered,reviews)
    selected=[eligible[i] for i in asset_ids] if asset_ids is not None else candidates[:max_files]
    from . import semantic_delta
    items=[]
    for a in selected:
        aid=a["id"]
        caps=[dict(r) for r in c.execute("SELECT cap.id,cap.name,cap.semantic_state,ca.sha256 AS mapped_hash FROM capability_asset ca JOIN capability cap ON cap.id=ca.capability_id WHERE cap.root_id=? AND ca.asset_id=? ORDER BY cap.name LIMIT 20",(rid,aid))]
        symbols=[dict(r) for r in c.execute("SELECT id,label,source_file FROM graph_node WHERE root_id=? AND asset_id=? ORDER BY label LIMIT 24",(rid,aid))]
        related=[dict(r) for r in c.execute("""SELECT DISTINCT n.asset_id,n.label,n.source_file,e.relation FROM graph_node n JOIN graph_edge e ON e.root_id=n.root_id AND (e.source=n.id OR e.target=n.id) JOIN graph_node own ON own.root_id=e.root_id AND (own.id=e.source OR own.id=e.target) WHERE n.root_id=? AND own.asset_id=? AND n.asset_id IS NOT NULL AND n.asset_id<>? ORDER BY n.source_file,n.label LIMIT 20""",(rid,aid,aid))]
        annotations=[dict(r) for r in c.execute("SELECT sha256,category,summary,tags,aliases,state FROM asset_annotation WHERE root_id=? AND asset_id=? AND state='CONFIRMED' ORDER BY rowid DESC LIMIT 3",(rid,aid))]
        features=[dict(r) for r in c.execute("""SELECT DISTINCT f.id,f.number,f.title,f.state FROM future_feature f JOIN future_feature_link l ON l.feature_id=f.id WHERE f.root_id=? AND ((l.kind='ASSET' AND l.target_id=?) OR (l.kind='CAPABILITY' AND l.target_id IN (SELECT capability_id FROM capability_asset WHERE asset_id=?))) ORDER BY f.number LIMIT 12""",(rid,aid,aid))]
        items.append({"annotations":annotations,"related_features":features,"next_step":"REVIEW_CHANGED_SYMBOLS_AND_EXACT_SOURCE_ANCHORS","asset_id":aid,"path":a["path"],"sha256":a["sha256"],"size":a["size"],"reason":"changed_since_mapping" if caps and (aid,a["sha256"]) not in covered else "already_linked_context" if (aid,a["sha256"]) in covered else "new_or_unmapped","coverage":reviews.get((aid,a["sha256"]),{}).get("state","NOT_REVIEWED"),"existing_capabilities":caps,"symbols":symbols,"related_symbols":related,"delta":semantic_delta.context(c,rid,aid,a["sha256"],a["path"])})
    return {"basis_revision":basis,"eligible_source_count":len(eligible),"unlinked_current_hash_count":sum((a["id"],a["sha256"]) not in covered for a in eligible.values()),"pending_review_count":len(candidates),"items":items,"limits":"Current-hash links do not prove exhaustive semantic coverage. Static relationships may be incomplete. Read exact source anchors; related unchanged code is context, not automatically reanalyzed."}

def _lease(c,batch,claim_id,lease_seconds):
    at=datetime.now(timezone.utc)
    expiry=datetime.fromisoformat(batch["lease_expires_at"]) if batch["lease_expires_at"] else None
    active=bool(batch["lease_owner"] and expiry and expiry>at)
    generation=batch["lease_generation"]
    if claim_id is None:
        return {"lease_generation":generation,"lease_expires_at":batch["lease_expires_at"],"claim_required":generation>0,"lease_state":"CLAIMED" if active else "WAITING_FOR_CLIENT"}
    if not identifier(claim_id) or type(lease_seconds) is not int or lease_seconds<=0:
        raise ValueError("LEASE_INVALID")
    owner=hashlib.sha256(identifier(claim_id).encode()).hexdigest()
    if active and owner!=batch["lease_owner"]:raise ValueError("LEASE_ACTIVE")
    if not active:generation+=1
    try:until=(at+timedelta(seconds=lease_seconds)).isoformat()
    except OverflowError:raise ValueError("LEASE_INVALID") from None
    c.execute("UPDATE analysis_batch SET lease_owner=?,lease_generation=?,lease_expires_at=?,heartbeat_at=?,lease_seconds=?,attempt=attempt+? WHERE id=? AND root_id=?",(owner,generation,until,at.isoformat(),lease_seconds,int(not active),batch["id"],batch["root_id"]))
    return {"lease_generation":generation,"lease_expires_at":until,"claim_required":True,"lease_state":"CLAIMED"}

def _check_claim(batch,claim_id,generation):
    if not batch["lease_generation"]:
        if claim_id is not None or generation is not None:raise ValueError("LEASE_REQUIRED")
        return
    if not identifier(claim_id) or type(generation) is not int:raise ValueError("LEASE_REQUIRED")
    owner=hashlib.sha256(identifier(claim_id).encode()).hexdigest()
    if owner!=batch["lease_owner"] or generation!=batch["lease_generation"] or not batch["lease_expires_at"] or datetime.fromisoformat(batch["lease_expires_at"])<=datetime.now(timezone.utc):
        raise ValueError("LEASE_FENCED")

def next_batch(s,rid,max_files=6,asset_ids=None,batch_id=None,claim_id=None,lease_seconds=None):
    c=s.conn
    if not 1<=max_files<=8:raise ValueError("max_files must be 1..8")
    if asset_ids is not None and (len(asset_ids)>max_files or len(set(asset_ids))!=len(asset_ids)):raise ValueError("Invalid selected IDs")
    c.execute("BEGIN IMMEDIATE")
    try:
        basis=revision(s,rid)
        if not basis:raise ValueError("Index before analysis")
        c.execute("UPDATE analysis_batch SET state='STALE' WHERE root_id=? AND basis<>? AND state IN ('PENDING','SUBMITTED')",(rid,basis))
        eligible={a["id"]:a for a in s.assets(rid) if a["status"]=="present" and a["kind"]=="source" and a["sha256"] and a["size"] is not None and a["size"]<=2000000}
        if asset_ids is not None and any(a not in eligible for a in asset_ids):raise ValueError("Asset outside scope or ineligible")
        covered={(r["asset_id"],r["sha256"]) for r in c.execute("SELECT ca.asset_id,ca.sha256 FROM capability_asset ca JOIN capability cap ON cap.id=ca.capability_id WHERE cap.root_id=? AND cap.semantic_state='CONFIRMED'",(rid,))}
        seconds=lease_seconds if lease_seconds is not None else int(os.environ.get("YAKINDEX_SEMANTIC_LEASE_SECONDS","300"))
        # Explicit resume can address a submitted batch as well. Implicit
        # selection never opens overlapping work on already reserved hashes.
        open_rows=c.execute("SELECT * FROM analysis_batch WHERE root_id=? AND basis=? AND state IN ('PENDING','SUBMITTED') ORDER BY rowid",(rid,basis)).fetchall()
        if batch_id and not any(b["id"]==batch_id for b in open_rows):raise ValueError("BATCH_OUTSIDE_SCOPE")
        reserved=set();busy=False
        for pending in open_rows:
            saved=json.loads(pending["assets"])
            if not all(a["id"] in eligible and eligible[a["id"]]["sha256"]==a["sha256"] and eligible[a["id"]]["path"]==a["path"] for a in saved):
                if pending["id"]==batch_id:raise ValueError("BATCH_BASIS_CHANGED")
                continue
            ids={a["id"] for a in saved};reserved.update(ids)
            matching=(pending["id"]==batch_id if batch_id else (bool(ids.intersection(asset_ids)) if asset_ids is not None else pending["state"]=="PENDING"))
            if not matching:continue
            if pending["lease_owner"] and pending["lease_expires_at"] and datetime.fromisoformat(pending["lease_expires_at"])>datetime.now(timezone.utc) and claim_id is None and not batch_id and asset_ids is None:
                busy=True;continue
            try:lease=_lease(c,pending,claim_id,seconds)
            except ValueError as exc:
                if str(exc)!="LEASE_ACTIVE" or batch_id or asset_ids is not None:raise
                busy=True;continue
            c.commit()
            result={"batch_id":pending["id"],"basis_revision":basis,"assets":saved,"state":pending["state"],"resumed":True,**lease}
            if len(saved)<=max_files:result["plan"]=analysis_plan(s,rid,max_files,[a["id"] for a in saved])
            else:result["max_files_required"]=len(saved)
            return result
        chosen=[eligible[i] for i in asset_ids if i not in reserved] if asset_ids is not None else [a for a in _pending_assets(eligible,covered,coverage_current(s,rid)) if a["id"] not in reserved][:max_files]
        chosen=[{k:a[k] for k in ("id","path","sha256","size")} for a in chosen]
        if not chosen:
            c.commit();return {"state":"WAITING_FOR_CLIENT" if busy else "WAITING_FOR_REVIEW" if reserved else "COMPLETE","basis_revision":basis,"assets":[],"plan":analysis_plan(s,rid,max_files)}
        digest=_json(chosen)
        old=c.execute("SELECT * FROM analysis_batch WHERE root_id=? AND basis=? AND assets=? AND state='PENDING'",(rid,basis,digest)).fetchone()
        bid=old["id"] if old else uid()
        if not old:c.execute("INSERT INTO analysis_batch(id,root_id,basis,assets,state,created_at,request_id) VALUES(?,?,?,?,?,?,?)",(bid,rid,basis,digest,"PENDING",now(),current_request.get()))
        lease=_lease(c,c.execute("SELECT * FROM analysis_batch WHERE root_id=? AND id=?",(rid,bid)).fetchone(),claim_id,seconds)
        c.commit()
        return {"batch_id":bid,"basis_revision":basis,"assets":chosen,"state":"PENDING","plan":analysis_plan(s,rid,max_files,[a["id"] for a in chosen]),**lease,"instruction_code":"SOURCE_BOUND_PROPOSAL_REQUIRED"}
    except BaseException:
        c.rollback();raise

def batch_close(s,rid,bid,reason,actor):
    if not isinstance(reason,str) or not reason.strip():raise ValueError("BATCH_CLOSE_REASON_REQUIRED")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        b=c.execute("SELECT * FROM analysis_batch WHERE root_id=? AND id=?",(rid,bid)).fetchone()
        if not b or b["state"]!="PENDING":raise ValueError("BATCH_NOT_PENDING")
        if c.execute("SELECT 1 FROM proposal WHERE batch_id=? AND state='PROPOSED'",(bid,)).fetchone():raise ValueError("BATCH_REVIEW_PENDING")
        c.execute("UPDATE analysis_batch SET state='CANCELLED' WHERE id=?",(bid,))
        _event(s,rid,"BATCH_CANCELLED",bid,actor,{"reason":reason})
        c.commit();return {"batch_id":bid,"state":"CANCELLED"}
    except BaseException:c.rollback();raise

def _text(obj,k,maxlen):
    value=obj.get(k)
    if not isinstance(value,str) or not value.strip() or len(value)>maxlen:raise ValueError("Invalid "+k)
    return value.strip()

def _validate(s,rid,batch,payload):
    allowed={"component","responsibility","name","behavior","expected","confidence","unknowns","links","parent_id","profile"}
    if not isinstance(payload,dict) or set(payload)-allowed or len(_json(payload))>48000:raise ValueError("Invalid proposal fields or size")
    for k,n in (("component",100),("responsibility",1000),("name",160),("behavior",4000),("expected",2000),("confidence",20),("unknowns",2000)):_text(payload,k,n)
    if payload["confidence"] not in {"LOW","MEDIUM","HIGH"}:raise ValueError("Invalid confidence")
    links=payload.get("links")
    if not isinstance(links,list) or not 1<=len(links)<=8:raise ValueError("Invalid links")
    assets={a["id"]:a for a in json.loads(batch["assets"])}
    seen=set()
    for link in links:
        if not isinstance(link,dict) or set(link)!={"asset_id","sha256","start","end","purpose"}:raise ValueError("Invalid evidence fields")
        aid=link["asset_id"]
        if aid in seen or aid not in assets or assets[aid]["sha256"]!=link["sha256"]:raise ValueError("Evidence outside batch or duplicate")
        seen.add(aid);_text(link,"purpose",1000)
        if type(link["start"]) is not int or type(link["end"]) is not int:raise ValueError("Invalid source range")
        evidence=s.file_read(rid,aid,link["start"],link["end"])
        if evidence["sha256"]!=link["sha256"] or evidence["end"]!=link["end"] or not evidence["text"]:raise ValueError("Stale or invalid source range")
    from .functional_profiles import validate
    validate(s.conn,rid,payload.get("profile"),seen)
    parent=payload.get("parent_id")
    if parent and not s.conn.execute("SELECT 1 FROM capability WHERE root_id=? AND id=?",(rid,parent)).fetchone():raise ValueError("Parent outside root")

def submit(s,rid,bid,basis,payload,actor,claim_id=None,lease_generation=None):
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        batch=c.execute("SELECT * FROM analysis_batch WHERE id=? AND root_id=?",(bid,rid)).fetchone()
        if not batch:raise ValueError("Batch outside scope")
        current=revision(s,rid)
        if basis!=current or basis!=batch["basis"]:raise ValueError("STALE basis; current revision "+str(current))
        _validate(s,rid,batch,payload)
        digest=hashlib.sha256(_json([rid,bid,basis,payload]).encode()).hexdigest()
        old=c.execute("SELECT id,state FROM proposal WHERE digest=?",(digest,)).fetchone()
        if old:c.commit();return {"proposal_id":old["id"],"state":old["state"],"duplicate":True}
        if batch["state"] not in {"PENDING","SUBMITTED"}:raise ValueError("Batch closed")
        _check_claim(batch,claim_id,lease_generation)
        if batch["lease_generation"]:
            at=datetime.now(timezone.utc)
            c.execute("UPDATE analysis_batch SET heartbeat_at=?,lease_expires_at=? WHERE id=? AND root_id=?",(at.isoformat(),(at+timedelta(seconds=batch["lease_seconds"])).isoformat(),bid,rid))
        pid=uid()
        c.execute("INSERT INTO proposal VALUES(?,?,?,?,?,?,?,?,NULL,NULL)",(pid,bid,rid,digest,actor,_json(payload),"PROPOSED",now()))
        c.execute("UPDATE analysis_batch SET state='SUBMITTED' WHERE id=?",(bid,))
        _event(s,rid,"PROPOSED",pid,actor,{"basis":basis,"digest":digest})
        c.commit();return {"proposal_id":pid,"state":"PROPOSED","duplicate":False}
    except BaseException:c.rollback();raise

def review(s,rid,pid,decision,actor):
    if decision not in {"CONFIRM","REJECT"}:raise ValueError("Invalid review decision")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        p=c.execute("SELECT * FROM proposal WHERE root_id=? AND id=?",(rid,pid)).fetchone()
        if not p or p["state"]!="PROPOSED":raise ValueError("Proposal unavailable")
        b=c.execute("SELECT * FROM analysis_batch WHERE id=?",(p["batch_id"],)).fetchone()
        data=json.loads(p["payload"])
        if b["basis"]!=revision(s,rid):raise ValueError("STALE proposal")
        capid=None
        if decision=="CONFIRM":
            _validate(s,rid,b,data)
            comp=c.execute("SELECT id FROM component WHERE root_id=? AND name=?",(rid,data["component"])).fetchone()
            cid=comp["id"] if comp else uid()
            if not comp:c.execute("INSERT INTO component VALUES(?,?,?,?)",(cid,rid,data["component"],data["responsibility"]))
            cap=c.execute("SELECT id FROM capability WHERE root_id=? AND component_id=? AND name=?",(rid,cid,data["name"])).fetchone()
            capid=cap["id"] if cap else uid()
            if cap:
                c.execute("UPDATE capability SET behavior=?,expected=?,semantic_state='CONFIRMED' WHERE id=?",(data["behavior"],data["expected"],capid))
            else:c.execute("INSERT INTO capability VALUES(?,?,?,?,?,?,?,?)",(capid,rid,cid,data.get("parent_id"),data["name"],data["behavior"],data["expected"],"CONFIRMED"))
            for link in data["links"]:
                c.execute("INSERT INTO capability_asset VALUES(?,?,?,?,?) ON CONFLICT(capability_id,asset_id) DO UPDATE SET sha256=excluded.sha256,purpose=excluded.purpose,evidence=excluded.evidence",(capid,link["asset_id"],link["sha256"],link["purpose"],_json(link)))
            from .functional_profiles import record
            record(c,rid,capid,pid,b["basis"],data)
        state="CONFIRMED" if decision=="CONFIRM" else "REJECTED"
        c.execute("UPDATE proposal SET state=?,reviewer=?,reviewed_at=? WHERE id=?",(state,actor,now(),pid))
        if not c.execute("SELECT 1 FROM proposal WHERE batch_id=? AND state='PROPOSED'",(b["id"],)).fetchone():c.execute("UPDATE analysis_batch SET state='COMPLETE' WHERE id=?",(b["id"],))
        _event(s,rid,state,pid,actor,{"capability_id":capid})
        c.commit();return {"proposal_id":pid,"state":state,"capability_id":capid,"verification":"NOT_RUN"}
    except BaseException:c.rollback();raise

def invalidate(c,rid,rev):
    c.execute("UPDATE capability SET semantic_state='STALE' WHERE root_id=? AND EXISTS(SELECT 1 FROM capability_asset ca JOIN asset a ON a.id=ca.asset_id WHERE ca.capability_id=capability.id AND (a.status<>'present' OR a.sha256<>ca.sha256 OR a.sha256 IS NULL))",(rid,))
    # Reuse the identity of a pending batch only when all exact paths and
    # hashes remain current. Submitted proposals retain their original basis.
    for b in c.execute("SELECT * FROM analysis_batch WHERE root_id=? AND basis<>? AND state='PENDING'",(rid,rev)).fetchall():
        saved=json.loads(b["assets"])
        same=True
        for item in saved:
            a=c.execute("SELECT path,sha256,status FROM asset WHERE id=? AND root_id=?",(item["id"],rid)).fetchone()
            if not a or a["status"]!="present" or a["sha256"]!=item["sha256"] or a["path"]!=item["path"]:
                same=False;break
        if same:
            c.execute("UPDATE analysis_batch SET basis=?,lease_owner=NULL,lease_expires_at=NULL,lease_generation=lease_generation+CASE WHEN lease_generation>0 THEN 1 ELSE 0 END WHERE id=?",(rev,b["id"]))
            c.execute("INSERT INTO semantic_event VALUES(?,?,?,?,?,?,?)",(uid(),rid,"BATCH_REBASED",b["id"],"index",_json({"old_basis":b["basis"],"new_basis":rev,"review_required":True}),now()))
    c.execute("UPDATE analysis_batch SET state='STALE',lease_owner=NULL,lease_expires_at=NULL WHERE root_id=? AND basis<>? AND state IN ('PENDING','SUBMITTED')",(rid,rev))
    c.execute("UPDATE capability SET semantic_state='STALE' WHERE root_id=? AND EXISTS(SELECT 1 FROM capability_asset ca JOIN asset_history h ON h.asset_id=ca.asset_id WHERE ca.capability_id=capability.id AND h.revision=? AND h.event='renamed_physical_identity_and_hash')",(rid,rev))
    c.execute("UPDATE proposal SET state='STALE' WHERE root_id=? AND state='PROPOSED' AND batch_id IN (SELECT id FROM analysis_batch WHERE state='STALE')",(rid,))

def capabilities(s,rid):
    from .functional_profiles import capability as profile
    from .localized_metadata import present
    return [{**dict(r),"profile":profile(s.conn,rid,r["id"]),"localized":present(s,rid,"capability",r["id"])}  for r in s.conn.execute("SELECT cap.*,co.name AS component FROM capability cap JOIN component co ON co.id=cap.component_id WHERE cap.root_id=? ORDER BY cap.name",(rid,))]

def capability(s,rid,capid):
    row=s.conn.execute("SELECT cap.*,co.name AS component FROM capability cap JOIN component co ON co.id=cap.component_id AND co.root_id=cap.root_id WHERE cap.root_id=? AND cap.id=?",(rid,capid)).fetchone()
    if not row:raise ValueError("Capability outside scope")
    cap=dict(row)
    cap["links"]=[dict(r) for r in s.conn.execute("SELECT * FROM capability_asset WHERE capability_id=?",(capid,))]
    from .functional_profiles import capability as profile
    cap["profile"]=profile(s.conn,rid,capid)
    from .localized_metadata import present
    cap["localized"]=present(s,rid,"capability",capid)
    return cap
