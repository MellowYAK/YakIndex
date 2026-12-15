"""Project-owned future features. Planning claims never certify runtime behavior."""
import json,unicodedata,re,hashlib
from .workspace import uid,now
from . import ledger
SCHEMA=[
"""CREATE TABLE future_feature(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),number INTEGER NOT NULL,original TEXT NOT NULL,title TEXT NOT NULL,spec TEXT NOT NULL,purpose TEXT NOT NULL,source TEXT NOT NULL,source_ref TEXT NOT NULL,priority TEXT NOT NULL,state TEXT NOT NULL,execution_prompt TEXT NOT NULL,decision TEXT NOT NULL,requirements TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,revision INTEGER NOT NULL,merged_into TEXT REFERENCES future_feature(id),UNIQUE(root_id,number))""",
"CREATE INDEX future_feature_root ON future_feature(root_id,state,priority)",
"""CREATE TABLE future_feature_event(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),feature_id TEXT NOT NULL REFERENCES future_feature(id),kind TEXT NOT NULL,actor TEXT NOT NULL,revision INTEGER NOT NULL,detail TEXT NOT NULL,created_at TEXT NOT NULL)""",
"CREATE INDEX feature_event_feature ON future_feature_event(feature_id,revision)",
"""CREATE TABLE future_feature_link(id TEXT PRIMARY KEY,feature_id TEXT NOT NULL REFERENCES future_feature(id),kind TEXT NOT NULL,target_id TEXT NOT NULL,sha256 TEXT NOT NULL,requirement_id TEXT NOT NULL,note TEXT NOT NULL,created_at TEXT NOT NULL,UNIQUE(feature_id,kind,target_id,requirement_id,sha256))""",
"""CREATE TABLE future_feature_dependency(feature_id TEXT NOT NULL REFERENCES future_feature(id),depends_on TEXT NOT NULL REFERENCES future_feature(id),PRIMARY KEY(feature_id,depends_on))""",
]
STATES={"IDEA","PLANNING","PLANNED","IN_DEVELOPMENT","PARTIAL","IMPLEMENTED","DEFERRED","REJECTED","MERGED"}
PRIORITIES={"P0","P1","P2","P3","UNSPECIFIED"}
SOURCES={"USER","AI","DOCUMENT","IMPORT"}
EDITABLE={"title","spec","purpose","source_ref","priority","state","execution_prompt","decision","requirements"}
def js(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))
def text(value,required=False,limit=100000):
    if not isinstance(value,str) or len(value)>limit or (required and not value.strip()):raise ValueError("FEATURE_INVALID_TEXT")
    return value
def row(c,rid,fid):
    r=c.execute("SELECT * FROM future_feature WHERE id=? AND root_id=?",(fid,rid)).fetchone()
    if not r:raise ValueError("Feature outside scope")
    d=dict(r);d["requirements"]=json.loads(d["requirements"]);d["display_id"]="F-"+str(d["number"]).zfill(3)
    return d
def event(c,rid,fid,kind,actor,rev,detail):
    c.execute("INSERT INTO future_feature_event VALUES(?,?,?,?,?,?,?,?)",(uid(),rid,fid,kind,text(actor,True,200),rev,js(detail),now()))
def normalize(value):
    return " ".join(unicodedata.normalize("NFKC",value).casefold().split())
def tokens(value):return set(re.findall(r"[^\W_]+",normalize(value),flags=re.UNICODE))
def similarity(a,b):
    x,y=tokens(a),tokens(b)
    return len(x&y)/len(x|y) if x and y else 0.0
def candidates(c,rid,query,limit=10):
    q=normalize(query);found=[]
    if not q:return []
    for r in c.execute("SELECT id,number,title,original,spec,purpose,execution_prompt,decision,state,priority,requirements FROM future_feature WHERE root_id=? ORDER BY number",(rid,)):
        d=dict(r)
        score=max(similarity(query,d[k]) for k in ("title","original","spec","purpose","execution_prompt","decision"))
        if any(q in normalize(d[k]) for k in ("title","original","spec","purpose","execution_prompt","decision")):score=max(score,.9)
        for req in json.loads(d["requirements"]):
            desc=req.get("description","")
            score=max(score,similarity(query,desc),.9 if q in normalize(desc) else 0)
        context_score=0.0
        for link in c.execute("""SELECT cap.name,cap.behavior FROM future_feature_link l JOIN capability cap ON cap.id=l.target_id AND cap.root_id=? WHERE l.feature_id=? AND l.kind='CAPABILITY' AND cap.semantic_state='CONFIRMED'""",(rid,d["id"])):
            context_score=max(context_score,similarity(query,link["name"]),similarity(query,link["behavior"]))
        for link in c.execute("""SELECT a.path,x.summary FROM future_feature_link l JOIN asset a ON a.id=l.target_id AND a.root_id=? AND a.status='present' AND a.sha256=l.sha256 LEFT JOIN asset_annotation x ON x.root_id=a.root_id AND x.asset_id=a.id AND x.sha256=a.sha256 AND x.state='CONFIRMED' WHERE l.feature_id=? AND l.kind='ASSET'""",(rid,d["id"])):
            context_score=max(context_score,similarity(query,link["path"]),similarity(query,link["summary"] or ""))
        score=max(score,context_score*.8)
        if score>0:found.append({k:d[k] for k in ("id","number","title","original","state","priority")}|{"score":round(score,3),"indexed_context_score":round(context_score,3),"merge_requires_review":True})
    return sorted(found,key=lambda x:(-x["score"],x["number"]))[:limit]
def create(s,rid,original,title=None,source="USER",source_ref="",priority="UNSPECIFIED",allow_duplicate=False,actor="external-client"):
    s.root(rid);original=text(original,True);title=text(title if title is not None else next(x.strip() for x in original.splitlines() if x.strip())[:240],True,240)
    if source not in SOURCES or priority not in PRIORITIES or type(allow_duplicate) is not bool:raise ValueError("FEATURE_INVALID_METADATA")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        found=[x for x in candidates(c,rid,original) if x["score"]>=.8 and x["state"]!="MERGED"]
        if found and not allow_duplicate:
            c.commit();return {"state":"DUPLICATE_REVIEW_REQUIRED","candidates":found,"created":False}
        fid=uid();number=c.execute("SELECT coalesce(max(number),0)+1 FROM future_feature WHERE root_id=?",(rid,)).fetchone()[0];at=now()
        c.execute("INSERT INTO future_feature VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
          (fid,rid,number,original,title,"","",source,text(source_ref),priority,"IDEA","","","[]",at,at,1,None))
        event(c,rid,fid,"CREATED",actor,1,{"original":original,"title":title,"source":source,"source_ref":source_ref})
        c.commit();return {**get(s,rid,fid),"created":True}
    except BaseException:c.rollback();raise
def _requirements(value,old):
    if not isinstance(value,list):raise ValueError("FEATURE_INVALID_REQUIREMENTS")
    prior={r["id"]:r for r in old};out=[];seen=set()
    for item in value:
        if not isinstance(item,dict) or set(item)-{"id","description"}:raise ValueError("FEATURE_INVALID_REQUIREMENT")
        ident=item.get("id") or uid()
        if ident in seen or (item.get("id") and ident not in prior):raise ValueError("FEATURE_INVALID_REQUIREMENT_ID")
        desc=text(item.get("description"),True)
        if ident in prior and desc!=prior[ident]["description"]:raise ValueError("FEATURE_REQUIREMENT_TEXT_IMMUTABLE_ADD_NEW")
        seen.add(ident);out.append({"id":ident,"description":desc})
    if set(prior)-seen:raise ValueError("FEATURE_REQUIREMENT_REMOVAL_REQUIRES_HISTORY")
    return out
def _version(s,rid,vid):
    return ledger._version(s,rid,vid)
def status(s,rid,fid):
    f=row(s.conn,rid,fid);links=[];done=set();verified=set();stale=False
    raw=[dict(l) for l in s.conn.execute("SELECT * FROM future_feature_link WHERE feature_id=? ORDER BY created_at,rowid",(fid,))]
    def key(d):
        target=d["target_id"]
        if d["kind"]=="VERSION":target=_version(s,rid,target)["capability_id"]
        return (d["kind"],target,d["requirement_id"])
    latest={key(d):d["id"] for d in raw}
    for d in raw:
        kind=d["kind"];target=d["target_id"];current=False;axes=None
        active=latest[key(d)]==d["id"]
        d["historical"]=not active
        if kind in {"ASSET","IMAGE"}:
            a=s.conn.execute("SELECT status,sha256,path FROM asset WHERE root_id=? AND id=?",(rid,target)).fetchone()
            current=bool(a and a["status"]=="present" and a["sha256"]==d["sha256"])
            d["path"]=a["path"] if a else None
        elif kind=="CAPABILITY":
            a=s.conn.execute("SELECT semantic_state,name FROM capability WHERE root_id=? AND id=?",(rid,target)).fetchone()
            current=bool(a and a["semantic_state"]=="CONFIRMED")
            d["name"]=a["name"] if a else None
        elif kind=="VERSION":
            v=_version(s,rid,target);current=ledger.current(s,rid,target);axes=ledger._state(s.conn,target)
            d["version"]=v["human_version"]
            if active and current and axes["implementation"]=="IMPLEMENTED" and d["requirement_id"]:
                done.add(d["requirement_id"])
                if axes["verification"]=="VERIFIED":verified.add(d["requirement_id"])
        d["current"]=current;d["axes"]=axes;links.append(d)
        if active and not current and kind!="IMAGE":stale=True
    reqs=[{**r,"implementation":"SOURCE_LINKED" if r["id"] in done else "OPEN","verification":"VERIFIED" if r["id"] in verified else "NOT_VERIFIED"} for r in f["requirements"]]
    req_versions={r["id"]:[x for x in links if x["kind"]=="VERSION" and not x["historical"] and x["current"] and x["requirement_id"]==r["id"]] for r in reqs}
    def delivery_axes(vs):
        implemented=bool(vs) and all(x["axes"]["implementation"]=="IMPLEMENTED" for x in vs)
        deployed=implemented and all(x["axes"]["deployment"]=="DEPLOYED" for x in vs)
        accepted=deployed and all(x["axes"]["acceptance"]=="CUSTOMER_ACCEPTED" for x in vs)
        return {"implementation":"IMPLEMENTED" if implemented else "UNCONFIRMED","deployment":"DEPLOYED" if deployed else "UNCONFIRMED",
            "acceptance":"CUSTOMER_ACCEPTED" if accepted else "NOT_CONFIRMED","current_activation_confirmed":False}
    for r in reqs:r["delivery"]=delivery_axes(req_versions[r["id"]])
    deps=[dict(r) for r in s.conn.execute("SELECT d.depends_on AS id,f.title,f.state FROM future_feature_dependency d JOIN future_feature f ON f.id=d.depends_on WHERE d.feature_id=? ORDER BY f.number",(fid,))]
    blocked=[]
    for dep in deps:
        if dep["state"]!="IMPLEMENTED":
            blocked.append(dep);continue
        version_ids=[r[0] for r in s.conn.execute("SELECT target_id FROM future_feature_link WHERE feature_id=? AND kind='VERSION'",(dep["id"],))]
        if not any(ledger.current(s,rid,vid) and ledger._state(s.conn,vid)["implementation"]=="IMPLEMENTED" for vid in version_ids):
            blocked.append({**dep,"reason":"DEPENDENCY_SOURCE_REVIEW_REQUIRED"})
    has_version=any(x["kind"]=="VERSION" and not x["historical"] and x["current"] and x["axes"]["implementation"]=="IMPLEMENTED" for x in links)
    evidence_state="REVIEW_REQUIRED" if stale else "SOURCE_LINKED" if has_version else "UNCONFIRMED"
    if reqs and 0<len(done)<len(reqs) and not stale:evidence_state="PARTIAL_SOURCE_LINKED"
    if f["state"]=="IMPLEMENTED" and (not has_version or len(done)<len(reqs) or blocked):evidence_state="REVIEW_REQUIRED"
    active_versions=[x for x in links if x["kind"]=="VERSION" and not x["historical"]]
    all_current=bool(active_versions) and all(x["current"] for x in active_versions)
    delivery=delivery_axes(active_versions if all_current and not stale and not blocked and len(done)==len(reqs) else [])
    lifecycle=f["state"]
    if lifecycle not in {"REJECTED","MERGED","DEFERRED"}:
        if stale or (f["state"]=="IMPLEMENTED" and evidence_state!="SOURCE_LINKED"):lifecycle="REVIEW_REQUIRED"
        elif delivery["acceptance"]=="CUSTOMER_ACCEPTED":lifecycle="CUSTOMER_ACCEPTED"
        elif delivery["deployment"]=="DEPLOYED":lifecycle="DEPLOYED"
        elif delivery["implementation"]=="IMPLEMENTED" and f["state"]=="IMPLEMENTED":lifecycle="IMPLEMENTED"
        elif has_version:lifecycle="SOURCE_LINKED" if evidence_state=="SOURCE_LINKED" else "PARTIAL_SOURCE_LINKED"
    linked_versions_verified=bool(active_versions and all(x["current"] and x["axes"]["verification"]=="VERIFIED" for x in active_versions))
    return {"feature_id":fid,"state":f["state"],"lifecycle":lifecycle,"delivery":delivery,"evidence_state":evidence_state,"requirements":reqs,
            "linked_versions_verified":linked_versions_verified,
            "linked_version_deployment":[{"version_id":x["target_id"],"deployment":x["axes"]["deployment"],"activation":x["axes"]["activation"],"acceptance":x["axes"]["acceptance"]} for x in active_versions],
            "requirements_total":len(reqs),"requirements_source_linked":len(done),"requirements_verified":len(verified),
            "links":links,"dependencies":deps,"blocked_by":blocked,"regression_review_required":stale,
            "runtime_verified":False,"note_code":"FEATURE_RUNTIME_REQUIRES_EXPLICIT_LEDGER_EVIDENCE"}
def get(s,rid,fid):
    from .feature_images import metadata
    from .localized_metadata import present
    f=row(s.conn,rid,fid);return {**f,"implementation":status(s,rid,fid),"images":metadata(s,rid,fid),"localized":present(s,rid,"feature",fid)}
def update(s,rid,fid,changes,expected_revision,actor="external-client",review=False):
    if not isinstance(changes,dict) or not changes or set(changes)-EDITABLE:raise ValueError("FEATURE_INVALID_CHANGES")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        old=row(c,rid,fid)
        if old["revision"]!=expected_revision:raise ValueError("STALE feature revision")
        if old["state"]=="MERGED":raise ValueError("FEATURE_MERGED")
        patch=dict(changes)
        for k,v in patch.items():
            if k=="requirements":patch[k]=_requirements(v,old["requirements"])
            elif k=="priority":
                if v not in PRIORITIES:raise ValueError("FEATURE_INVALID_PRIORITY")
            elif k=="state":
                if v not in STATES-{"MERGED"}:raise ValueError("FEATURE_INVALID_STATE")
                if (v in {"IMPLEMENTED","REJECTED"} or old["state"] in {"IMPLEMENTED","REJECTED"}) and not review:raise ValueError("FEATURE_REVIEW_ROLE_REQUIRED")
                if v=="REJECTED" and not text(patch.get("decision",old["decision"]),True).strip():raise ValueError("FEATURE_DECISION_REQUIRED")
            else:patch[k]=text(v,k=="title",240 if k=="title" else 100000)
        rev=old["revision"]+1
        vals={k:js(v) if k=="requirements" else v for k,v in patch.items()}
        c.execute("UPDATE future_feature SET "+",".join(k+"=?" for k in vals)+",revision=?,updated_at=? WHERE id=?",
                  (*vals.values(),rev,now(),fid))
        if patch.get("state",old["state"])=="IMPLEMENTED" and ("state" in patch or "requirements" in patch):
            st=status(s,rid,fid)
            if st["evidence_state"]!="SOURCE_LINKED" or st["blocked_by"]:raise ValueError("FEATURE_IMPLEMENTATION_LINKS_INCOMPLETE")
        event(c,rid,fid,"UPDATED",actor,rev,{"before":{k:old[k] for k in patch},"after":patch})
        c.commit();return get(s,rid,fid)
    except BaseException:c.rollback();raise
def _reachable(c,start,target):
    return bool(c.execute("""WITH RECURSIVE chain(id) AS (SELECT ? UNION SELECT d.depends_on FROM future_feature_dependency d JOIN chain x ON x.id=d.feature_id) SELECT 1 FROM chain WHERE id=?""",(start,target)).fetchone())
def link(s,rid,fid,kind,target_id,expected_revision,requirement_id="",sha256="",note="",actor="external-client"):
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        f=row(c,rid,fid)
        if f["revision"]!=expected_revision:raise ValueError("STALE feature revision")
        if f["state"]=="MERGED":raise ValueError("FEATURE_MERGED")
        if requirement_id and requirement_id not in {r["id"] for r in f["requirements"]}:raise ValueError("FEATURE_UNKNOWN_REQUIREMENT")
        if kind=="DEPENDENCY":
            dep=row(c,rid,target_id)
            if dep["state"]=="MERGED" or _reachable(c,target_id,fid):raise ValueError("FEATURE_DEPENDENCY_CYCLE_OR_MERGED")
            c.execute("INSERT OR IGNORE INTO future_feature_dependency VALUES(?,?)",(fid,target_id))
        else:
            if kind in {"ASSET","IMAGE"}:
                a=c.execute("SELECT sha256,status,path FROM asset WHERE root_id=? AND id=?",(rid,target_id)).fetchone()
                if not a or a["status"]!="present" or not sha256 or a["sha256"]!=sha256:raise ValueError("STALE or outside scope asset")
                if kind=="IMAGE" and not a["path"].lower().endswith((".png",".jpg",".jpeg",".webp",".gif",".svg",".bmp")):raise ValueError("FEATURE_IMAGE_ASSET_REQUIRED")
            elif kind=="CAPABILITY":
                if not c.execute("SELECT 1 FROM capability WHERE root_id=? AND id=?",(rid,target_id)).fetchone():raise ValueError("Capability outside scope")
                sha256=""
            elif kind=="VERSION":
                _version(s,rid,target_id);sha256=""
            else:raise ValueError("FEATURE_INVALID_LINK_KIND")
            c.execute("INSERT OR IGNORE INTO future_feature_link VALUES(?,?,?,?,?,?,?,?)",(uid(),fid,kind,target_id,sha256,requirement_id,text(note),now()))
        rev=f["revision"]+1
        c.execute("UPDATE future_feature SET revision=?,updated_at=? WHERE id=?",(rev,now(),fid))
        event(c,rid,fid,"LINKED",actor,rev,{"kind":kind,"target_id":target_id,"requirement_id":requirement_id,"sha256":sha256,"note":note})
        c.commit();return get(s,rid,fid)
    except BaseException:c.rollback();raise
def merge(s,rid,source_id,target_id,source_revision,target_revision,reason,actor="authorized-reviewer"):
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        source=row(c,rid,source_id);target=row(c,rid,target_id)
        if source_id==target_id or source["state"]=="MERGED" or target["state"]=="MERGED":raise ValueError("FEATURE_INVALID_MERGE")
        if source["revision"]!=source_revision or target["revision"]!=target_revision:raise ValueError("STALE feature revision")
        reason=text(reason,True)
        # Preserve originals and all links, requirements and decisions. Copy explicit references
        # to the target, keeping the source record as a permanent alias.
        reqs=target["requirements"]+source["requirements"]
        for l in c.execute("SELECT kind,target_id,sha256,requirement_id,note,created_at FROM future_feature_link WHERE feature_id=?",(source_id,)).fetchall():
            c.execute("INSERT OR IGNORE INTO future_feature_link VALUES(?,?,?,?,?,?,?,?)",(uid(),target_id,l["kind"],l["target_id"],l["sha256"],l["requirement_id"],l["note"],l["created_at"]))
        edges=c.execute("SELECT feature_id,depends_on FROM future_feature_dependency WHERE feature_id=? OR depends_on=?",(source_id,source_id)).fetchall()
        for e in edges:
            a=target_id if e[0]==source_id else e[0];b=target_id if e[1]==source_id else e[1]
            if a==b:continue
            if _reachable(c,b,a):raise ValueError("FEATURE_MERGE_DEPENDENCY_CYCLE")
            c.execute("INSERT OR IGNORE INTO future_feature_dependency VALUES(?,?)",(a,b))
        for dependent in {e[0] for e in edges if e[1]==source_id and e[0] not in {source_id,target_id}}:
            d=row(c,rid,dependent);rev=d["revision"]+1
            c.execute("UPDATE future_feature SET revision=?,updated_at=? WHERE id=?",(rev,now(),dependent))
            event(c,rid,dependent,"DEPENDENCY_REDIRECTED",actor,rev,{"from":source_id,"to":target_id,"reason":reason})
        c.execute("DELETE FROM future_feature_dependency WHERE depends_on=?",(source_id,))
        c.execute("UPDATE future_feature SET state='MERGED',merged_into=?,revision=?,updated_at=? WHERE id=?",(target_id,source_revision+1,now(),source_id))
        c.execute("UPDATE future_feature SET requirements=?,revision=?,updated_at=? WHERE id=?",(js(reqs),target_revision+1,now(),target_id))
        event(c,rid,source_id,"MERGED_INTO",actor,source_revision+1,{"target_id":target_id,"reason":reason})
        event(c,rid,target_id,"MERGED_FROM",actor,target_revision+1,{"source_id":source_id,"reason":reason,"source_snapshot":source})
        c.commit();return get(s,rid,target_id)
    except BaseException:c.rollback();raise
def listing(s,rid,state=None,query="",limit=50,offset=0,category=None):
    s.root(rid);limit=min(200,max(1,int(limit)));offset=max(0,int(offset))
    if state is not None and state not in STATES:raise ValueError("FEATURE_INVALID_STATE")
    categories={None:"", "future":" AND state NOT IN ('IMPLEMENTED','REJECTED','MERGED')",
        "development":" AND state IN ('IN_DEVELOPMENT','PARTIAL')","ai":" AND source='AI'",
        "completed":" AND state IN ('IMPLEMENTED','REJECTED','MERGED','DEFERRED')"}
    if category not in categories:raise ValueError("FEATURE_INVALID_CATEGORY")
    ids=[r[0] for r in s.conn.execute("SELECT id FROM future_feature WHERE root_id=? AND (? IS NULL OR state=?)"+categories[category]+" ORDER BY CASE priority WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 WHEN 'P2' THEN 2 WHEN 'P3' THEN 3 ELSE 4 END,number",(rid,state,state))]
    if query:
        matches={r["id"] for r in candidates(s.conn,rid,query,len(ids))}
        from .localized_metadata import present,normal
        q=normal(query)
        def semantic_values(i):
            localized=present(s,rid,"feature",i)
            def strings(v):
                if isinstance(v,str):yield v
                elif isinstance(v,list):
                    for x in v:yield from strings(x)
                elif isinstance(v,dict):
                    for k,x in v.items():
                        if k in {"title","description","tags","aliases"} or k in {"en","he","ru"}:yield from strings(x)
            return " ".join(strings(localized))
        ids=[i for i in ids if i in matches or q in normal(semantic_values(i))]
    items=[get(s,rid,i) for i in ids[offset:offset+limit]]
    counts={r[0]:r[1] for r in s.conn.execute("SELECT state,count(*) FROM future_feature WHERE root_id=? GROUP BY state",(rid,))}
    return {"items":items,"total":len(ids),"counts":counts,"existing_capabilities":s.conn.execute("SELECT count(*) FROM capability WHERE root_id=? AND semantic_state='CONFIRMED'",(rid,)).fetchone()[0],"next_cursor":offset+limit if offset+limit<len(ids) else None}
def history(s,rid,fid,limit=100,offset=0):
    row(s.conn,rid,fid);limit=min(200,max(1,int(limit)));offset=max(0,int(offset))
    rows=[{**dict(r),"detail":json.loads(r["detail"])} for r in s.conn.execute("SELECT * FROM future_feature_event WHERE root_id=? AND feature_id=? ORDER BY rowid DESC LIMIT ? OFFSET ?",(rid,fid,limit+1,offset))]
    return {"items":rows[:limit],"next_cursor":offset+limit if len(rows)>limit else None}
def reconcile(s,rid,fid=None,limit=50,offset=0):
    if fid:
        f=row(s.conn,rid,fid)
        return {**status(s,rid,fid),"candidate_links":code_candidates(s,rid,f["title"]+" "+f["original"],min(50,max(1,int(limit))))}
    data=listing(s,rid,limit=limit,offset=offset)
    return {"items":[x["implementation"] for x in data["items"]],"next_cursor":data["next_cursor"],"mode":"READ_ONLY_SOURCE_EVIDENCE"}
def roadmap(s,rid,limit=50,offset=0):
    """Dependency-first ordering across the project, before pagination."""
    s.root(rid);limit=min(200,max(1,int(limit)));offset=max(0,int(offset))
    rows=[dict(r) for r in s.conn.execute("SELECT id,number,state,priority FROM future_feature WHERE root_id=? ORDER BY number LIMIT 10001",(rid,))]
    truncated=len(rows)>10000;rows=rows[:10000]
    rank={"P0":0,"P1":1,"P2":2,"P3":3}
    by_id={r["id"]:r for r in rows}
    pending={r["id"] for r in rows if r["state"] not in {"REJECTED","MERGED","DEFERRED","IMPLEMENTED"}}
    deps={fid:set() for fid in pending}
    for r in s.conn.execute("SELECT d.feature_id,d.depends_on FROM future_feature_dependency d JOIN future_feature f ON f.id=d.feature_id AND f.root_id=?",(rid,)):
        if r[0] in pending and r[1] in pending:deps[r[0]].add(r[1])
    def key(fid):return (rank.get(by_id[fid]["priority"],4),by_id[fid]["number"])
    ordered=[];depth={};remaining=set(pending)
    while remaining:
        ready=sorted((fid for fid in remaining if not deps[fid]&remaining),key=key)
        if not ready:break
        for fid in ready:depth[fid]=1+max((depth[d] for d in deps[fid]),default=-1)
        ordered.extend(ready);remaining.difference_update(ready)
    ordered.extend(sorted(remaining,key=key))
    # Completed and rejected records stay visible after planned work.
    ordered.extend(sorted(set(by_id)-pending,key=key))
    items=[get(s,rid,fid) for fid in ordered[offset:offset+limit]]
    for item in items:
        item["roadmap_stage"]=depth.get(item["id"])
        item["roadmap_state"]="DEPENDENCY_ORDER_UNRESOLVED" if item["id"] in remaining else "BLOCKED" if item["implementation"]["blocked_by"] else "READY" if item["id"] in pending else "HISTORICAL"
    counts={r[0]:r[1] for r in s.conn.execute("SELECT state,count(*) FROM future_feature WHERE root_id=? GROUP BY state",(rid,))}
    return {"items":items,"total":len(rows),"counts":counts,"next_cursor":offset+limit if offset+limit<len(ordered) else None,
        "ready":[x["id"] for x in items if x["roadmap_state"]=="READY"],"truncated":truncated,"unresolved_order_count":len(remaining),
        "mode":"PRIORITY_AND_DEPENDENCY_ORDER","automatic_development":False}
def code_candidates(s,rid,query,limit):
    """Local text matches are hints only; no new evidence or implementation claim."""
    q=text(query)
    if not q.strip():return []
    hits=[]
    for r in s.conn.execute("SELECT id,name,behavior,semantic_state FROM capability WHERE root_id=?",(rid,)):
        score=max(similarity(q,r["name"]),similarity(q,r["behavior"]))
        if score>0:hits.append({"kind":"CAPABILITY","target_id":r["id"],"label":r["name"],"state":r["semantic_state"],"score":round(score,3)})
    for r in s.conn.execute("SELECT a.id,a.path,a.sha256,x.summary FROM asset a JOIN asset_annotation x ON x.asset_id=a.id AND x.root_id=a.root_id AND x.sha256=a.sha256 WHERE a.root_id=? AND a.status='present' AND x.state='CONFIRMED'",(rid,)):
        score=max(similarity(q,r["path"]),similarity(q,r["summary"]))
        if score>0:hits.append({"kind":"ASSET","target_id":r["id"],"label":r["path"],"sha256":r["sha256"],"score":round(score,3)})
    return sorted(hits,key=lambda x:(-x["score"],x["label"]))[:limit]
def suggest(s,rid,query="",limit=10):
    s.root(rid);limit=min(50,max(1,int(limit)))
    from .functional_intelligence import report
    gaps=report(s,rid,limit)
    plan=roadmap(s,rid,limit)
    suggestions=[]
    for f in plan["items"]:
        if f["state"] in {"REJECTED","MERGED","DEFERRED"}:continue
        st=f["implementation"]
        if f["state"]=="IMPLEMENTED" and st["evidence_state"]!="REVIEW_REQUIRED":continue
        suggestions.append({"feature_id":f["id"],"title":f["title"],"priority":f["priority"],"state":f["state"],"open_requirements":[r for r in st["requirements"] if r["implementation"]=="OPEN"],"blockers":st["blocked_by"],"evidence_state":st["evidence_state"],"next_action":"REVIEW_DEPENDENCIES" if st["blocked_by"] else "REVIEW_SOURCE_EVIDENCE"})
    rank={"P0":0,"P1":1,"P2":2,"P3":3}
    suggestions.sort(key=lambda x:(bool(x["blockers"]),rank.get(x["priority"],4),x["feature_id"]))
    return {"similar_features":candidates(s.conn,rid,query,limit),"candidate_links":code_candidates(s,rid,query,limit),"roadmap":plan,"recommendations":suggestions[:limit],"coverage_gaps":gaps["gaps"],"rejected_ideas_are_not_recommended":True,"automatic_development":False,"mode":"LOCAL_CONTEXT_ONLY","ai_generated":False}

def import_identity(items,source_ref):
    return hashlib.sha256(js({"items":items,"source_ref":source_ref}).encode("utf-8")).hexdigest()

def import_preview(s,rid,items,source_ref=""):
    s.root(rid)
    if not isinstance(items,list) or not items or len(items)>100:raise ValueError("FEATURE_IMPORT_ITEMS_REQUIRED")
    text(source_ref)
    rows=[];seen=set()
    for item in items:
        if not isinstance(item,dict) or set(item)-{"original","title","priority","source_ref"}:raise ValueError("FEATURE_INVALID_IMPORT_ITEM")
        original=text(item.get("original"),True)
        title=text(item["title"],True,240) if item.get("title") is not None else None
        priority=item.get("priority","UNSPECIFIED")
        if priority not in PRIORITIES:raise ValueError("FEATURE_INVALID_PRIORITY")
        ref=text(item.get("source_ref",source_ref))
        key=normalize(original)
        rows.append({"original":original,"title":title,"priority":priority,"source_ref":ref,"duplicates":candidates(s.conn,rid,original,5),"duplicate_in_document":key in seen})
        seen.add(key)
    return {"items":rows,"count":len(rows),"preview_hash":import_identity(items,source_ref),"automatic_development":False,"execution_authorized":False,"requires_explicit_import":True}

def import_ideas(s,rid,items,source_ref="",actor="external-client",preview_hash=None):
    """Explicit extracted ideas only; duplicate review is preserved per item."""
    if not isinstance(items,list) or not items or len(items)>100:raise ValueError("FEATURE_IMPORT_ITEMS_REQUIRED")
    text(source_ref)
    for item in items:
        if not isinstance(item,dict) or set(item)-{"original","title","priority","source_ref"}:
            raise ValueError("FEATURE_INVALID_IMPORT_ITEM")
        text(item.get("original"),True)
        if item.get("title") is not None:text(item["title"],True,240)
        if item.get("priority","UNSPECIFIED") not in PRIORITIES:raise ValueError("FEATURE_INVALID_PRIORITY")
        text(item.get("source_ref",source_ref))
    if preview_hash is not None and preview_hash!=import_identity(items,source_ref):raise ValueError("FEATURE_IMPORT_PREVIEW_CHANGED")
    results=[]
    for item in items:
        try:
            result=create(s,rid,item["original"],item.get("title"),"IMPORT",item.get("source_ref",source_ref),item.get("priority","UNSPECIFIED"),False,actor)
            results.append(result)
        except (ValueError,OSError) as exc:
            results.append({"state":"ERROR","error":str(exc),"created":False})
    return {"items":results,"created_count":sum(bool(x.get("created")) for x in results),"duplicate_count":sum(x.get("state")=="DUPLICATE_REVIEW_REQUIRED" for x in results),"automatic_development":False}

def handoff(s,rid):
    """Portable explicit planning snapshot; never a new execution authorization."""
    s.root(rid)
    ids=[r[0] for r in s.conn.execute("SELECT id FROM future_feature WHERE root_id=? ORDER BY number",(rid,))]
    items=[]
    for fid in ids:
        f=get(s,rid,fid)
        f["history"]=[{**dict(r),"detail":json.loads(r["detail"])} for r in s.conn.execute("SELECT * FROM future_feature_event WHERE root_id=? AND feature_id=? ORDER BY rowid",(rid,fid))]
        items.append(f)
    return {"root_id":rid,"generated_at":now(),"features":items,"open_feature_ids":[f["id"] for f in items if f["state"] not in {"IMPLEMENTED","REJECTED","MERGED"} or (f["state"]=="IMPLEMENTED" and f["implementation"]["evidence_state"]=="REVIEW_REQUIRED")],"automatic_development":False,"image_bytes_included":False,"image_bytes_operation":"feature_image_read"}

def record_reconciliation(s,rid,basis):
    import hashlib
    c=s.conn
    changed=0
    for f in c.execute("SELECT id,revision FROM future_feature WHERE root_id=? ORDER BY number",(rid,)).fetchall():
        st=status(s,rid,f["id"])
        summary={"evidence_state":st["evidence_state"],"requirements":[{"id":r["id"],"implementation":r["implementation"],"verification":r["verification"]} for r in st["requirements"]],"links":[{"id":r["id"],"kind":r["kind"],"current":r["current"],"historical":r["historical"],"path":r.get("path"),"axes":r["axes"]} for r in st["links"]],"blocked_by":[{"id":r["id"],"state":r["state"],"reason":r.get("reason")} for r in st["blocked_by"]]}
        payload=js(summary);digest=hashlib.sha256(payload.encode()).hexdigest()
        prior=c.execute("SELECT digest,payload FROM feature_reconciliation WHERE root_id=? AND feature_id=?",(rid,f["id"])).fetchone()
        if prior and prior["digest"]!=digest:
            event(c,rid,f["id"],"EVIDENCE_RECONCILED","index",f["revision"],{"basis_revision":basis,"before":json.loads(prior["payload"]),"after":summary})
            changed+=1
        c.execute("INSERT INTO feature_reconciliation VALUES(?,?,?,?,?) ON CONFLICT(feature_id) DO UPDATE SET basis=excluded.basis,digest=excluded.digest,payload=excluded.payload",(f["id"],rid,basis,digest,payload))
    return {"changed_features":changed,"basis_revision":basis,"automatic_implementation":False}
