"""Owner-local selective knowledge import. Foreign reviews are not confirmations."""
from contextlib import contextmanager
from pathlib import Path
import hashlib,json,sqlite3
from . import backup,future_features as ff,catalog
from .workspace import uid,now

SCHEMA=(
    """CREATE TABLE knowledge_import_event(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),source_db_hash TEXT NOT NULL,source_root_id TEXT NOT NULL,kind TEXT NOT NULL,source_id TEXT NOT NULL,payload_sha256 TEXT NOT NULL,payload TEXT NOT NULL,target_id TEXT,state TEXT NOT NULL,created_at TEXT NOT NULL,UNIQUE(root_id,source_root_id,kind,source_id,payload_sha256))""",
    "CREATE INDEX knowledge_import_root ON knowledge_import_event(root_id,created_at,id)",
    "CREATE INDEX knowledge_import_target ON knowledge_import_event(root_id,kind,target_id)"
)
KINDS=("FEATURE","CATALOG","DEEP_REVIEW","CAPABILITY","METADATA","INVENTORY","VERSION","EVIDENCE")
def enc(v):return json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(",",":"))
def digest(v):return hashlib.sha256(enc(v).encode("utf-8")).hexdigest()
def tables(c):return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
def row(c,sql,args=()):
    r=c.execute(sql,args).fetchone()
    return dict(r) if r else None

@contextmanager
def source(path):
    if not isinstance(path,str) or not Path(path).is_absolute():raise ValueError("MERGE_ABSOLUTE_BACKUP_REQUIRED")
    folder=Path(path).resolve(strict=True);backup.verify(folder)
    m=json.loads(backup.checked_file(folder,"manifest.json").read_text(encoding="utf-8"))
    db=backup.checked_file(folder,"index.sqlite3");h=m["database_sha256"]
    if backup.file_hash(db)!=h:raise ValueError("MERGE_SOURCE_CHANGED")
    if any(Path(str(db)+suffix).exists() for suffix in ("-wal","-shm","-journal")):raise ValueError("MERGE_BACKUP_NOT_IMMUTABLE")
    c=sqlite3.connect(db.resolve().as_uri()+"?mode=ro&immutable=1",uri=True);c.row_factory=sqlite3.Row
    try:
        c.execute("PRAGMA query_only=ON");c.execute("PRAGMA trusted_schema=OFF")
        yield c,h,db
    finally:c.close()

QUERIES={
    "FEATURE":("future_feature","SELECT id,title AS label,state FROM future_feature WHERE root_id=? ORDER BY number,id"),
    "CATALOG":("asset_annotation","SELECT n.id,a.path AS label,n.state FROM asset_annotation n JOIN asset a ON a.id=n.asset_id AND a.root_id=n.root_id WHERE n.root_id=? ORDER BY n.rowid DESC"),
    "DEEP_REVIEW":("deep_review_event","SELECT e.id,d.path||':'||u.start_line||' '||u.name AS label,e.classification AS state FROM deep_review_event e JOIN deep_unit u ON u.id=e.unit_id JOIN deep_snapshot d ON d.id=u.snapshot_id WHERE d.root_id=? ORDER BY e.rowid DESC"),
    "CAPABILITY":("capability","SELECT id,name AS label,semantic_state AS state FROM capability WHERE root_id=? ORDER BY name,id"),
    "METADATA":("localized_metadata_event","SELECT id,target_kind||':'||target_id||' '||language AS label,language AS state FROM localized_metadata_event WHERE root_id=? ORDER BY rowid DESC"),
    "INVENTORY":("project_record_annotation","SELECT id,ecosystem||':'||name AS label,kind AS state FROM project_record_annotation WHERE root_id=? ORDER BY name,id"),
    "VERSION":("capability_version","SELECT v.id,k.name||' '||v.human_version AS label,'HISTORICAL' AS state FROM capability_version v JOIN capability k ON k.id=v.capability_id WHERE k.root_id=? ORDER BY v.rowid DESC"),
    "EVIDENCE":("evidence","SELECT e.id,k.name||': '||e.check_name AS label,e.result AS state FROM evidence e JOIN capability_version v ON v.id=e.version_id JOIN capability k ON k.id=v.capability_id WHERE k.root_id=? ORDER BY e.rowid DESC")
}

def browse(path,source_root_id=None,kind="FEATURE",limit=100,offset=0):
    if kind not in KINDS:raise ValueError("MERGE_KIND")
    limit=min(200,max(1,int(limit)));offset=max(0,int(offset))
    with source(path) as (c,h,db):
        roots=[dict(r) for r in c.execute("SELECT r.id,p.name AS project_name,p.repo_identity FROM root r JOIN project p ON p.id=r.project_id ORDER BY p.name,r.id LIMIT 1001")]
        items=[]
        if source_root_id is not None:
            if not c.execute("SELECT 1 FROM root WHERE id=?",(source_root_id,)).fetchone():raise ValueError("MERGE_SOURCE_SCOPE")
            table,sql=QUERIES[kind]
            if table in tables(c):items=[dict(r) for r in c.execute(sql+" LIMIT ? OFFSET ?",(source_root_id,limit+1,offset))]
        if backup.file_hash(db)!=h:raise ValueError("MERGE_SOURCE_CHANGED")
        return {"roots":roots[:1000],"roots_truncated":len(roots)>1000,"source_db_hash":h,"kinds":list(KINDS),"kind":kind,"items":items[:limit],"next_cursor":offset+limit if len(items)>limit else None}

def entry(c,rid,kind,ident,include_images=False):
    if kind=="FEATURE":
        v=ff.row(c,rid,ident)
        v["dependencies"]=[r[0] for r in c.execute("SELECT depends_on FROM future_feature_dependency WHERE feature_id=? ORDER BY depends_on",(ident,))]
        v["links"]=[dict(r) for r in c.execute("SELECT * FROM future_feature_link WHERE feature_id=? ORDER BY id",(ident,))]
        v["images"]=[dict(r) for r in c.execute("SELECT id,name,mime,sha256,length(content) AS size FROM feature_image WHERE root_id=? AND feature_id=? ORDER BY id",(rid,ident))] if include_images and "feature_image" in tables(c) else []
    elif kind=="CATALOG":
        v=row(c,"SELECT n.*,a.path FROM asset_annotation n JOIN asset a ON a.id=n.asset_id AND a.root_id=n.root_id WHERE n.root_id=? AND n.id=?",(rid,ident))
    elif kind=="DEEP_REVIEW":
        v=row(c,"SELECT e.id,e.classification,e.payload,e.actor,e.recorded_at,u.kind,u.syntax_kind,u.name,u.start_line,u.end_line,u.start_col,u.end_col,u.branch_role,u.fingerprint,d.asset_id,d.path,d.sha256,d.parser FROM deep_review_event e JOIN deep_unit u ON u.id=e.unit_id JOIN deep_snapshot d ON d.id=u.snapshot_id WHERE d.root_id=? AND e.id=?",(rid,ident))
    elif kind=="CAPABILITY":
        v=row(c,"SELECT * FROM capability WHERE root_id=? AND id=?",(rid,ident))
        if v:
            v["source_links"]=[dict(r) for r in c.execute("SELECT l.*,a.path FROM capability_asset l JOIN asset a ON a.id=l.asset_id AND a.root_id=? WHERE l.capability_id=? ORDER BY l.asset_id",(rid,ident))]
            v["component"]=row(c,"SELECT name,responsibility FROM component WHERE root_id=? AND id=?",(rid,v["component_id"]))
    elif kind=="METADATA":
        v=row(c,"SELECT * FROM localized_metadata_event WHERE root_id=? AND id=?",(rid,ident))
        if v:
            from . import localized_metadata as lm
            try:
                ctx,original,basis,_=lm.target(c,rid,v["target_kind"],v["target_id"])
                v["source_context"]=ctx;v["source_original"]=original;v["source_basis_current"]=basis==v["basis"]
            except ValueError:v["source_basis_current"]=False
    elif kind=="VERSION":
        v=row(c,"SELECT v.*,k.name AS capability_name FROM capability_version v JOIN capability k ON k.id=v.capability_id WHERE k.root_id=? AND v.id=?",(rid,ident))
    elif kind=="EVIDENCE":
        v=row(c,"SELECT e.*,v.capability_id,v.human_version,k.name AS capability_name FROM evidence e JOIN capability_version v ON v.id=e.version_id JOIN capability k ON k.id=v.capability_id WHERE k.root_id=? AND e.id=?",(rid,ident))
        if v and "evidence_provenance" in tables(c):v["provenance"]=row(c,"SELECT * FROM evidence_provenance WHERE evidence_id=? AND root_id=?",(ident,rid))
    else:v=row(c,"SELECT * FROM project_record_annotation WHERE root_id=? AND id=?",(rid,ident))
    if not v:raise ValueError("MERGE_RECORD_OUTSIDE_SOURCE")
    if len(enc(v).encode("utf-8"))>2_000_000:raise ValueError("MERGE_RECORD_LIMIT")
    return v

def target_asset(c,rid,v,requested=None):
    if requested:
        a=row(c,"SELECT id,path,sha256 FROM asset WHERE root_id=? AND id=? AND status='present' AND sha256=?",(rid,requested,v["sha256"]))
        if not a:raise ValueError("MERGE_TARGET_SOURCE_MISMATCH")
        return a
    a=row(c,"SELECT id,path,sha256 FROM asset WHERE root_id=? AND path=? AND status='present' AND sha256=?",(rid,v["path"],v["sha256"]))
    if a:return a
    candidates=c.execute("SELECT id,path,sha256 FROM asset WHERE root_id=? AND status='present' AND sha256=? ORDER BY path LIMIT 2",(rid,v["sha256"])).fetchall()
    return dict(candidates[0]) if len(candidates)==1 else None

def deep_target(c,rid,v,a):
    if not a:return None
    rows=c.execute("SELECT u.id,d.parser FROM deep_head h JOIN deep_snapshot d ON d.id=h.snapshot_id JOIN deep_unit u ON u.snapshot_id=d.id WHERE h.root_id=? AND h.asset_id=? AND d.sha256=? AND u.fingerprint=? AND u.kind=? AND u.syntax_kind=? AND u.name=? AND u.start_line=? AND u.end_line=? AND u.start_col=? AND u.end_col=? AND u.branch_role=? LIMIT 2",(rid,a["id"],v["sha256"],v["fingerprint"],v["kind"],v["syntax_kind"],v["name"],v["start_line"],v["end_line"],v["start_col"],v["end_col"],v["branch_role"])).fetchall()
    return dict(rows[0]) if len(rows)==1 else None


def selections(items):
    if not isinstance(items,list) or not 1<=len(items)<=100:raise ValueError("MERGE_SELECTION_LIMIT")
    seen=set()
    for item in items:
        if not isinstance(item,dict) or set(item)-{"kind","id","action","target_id","allow_duplicate","include_images"}:raise ValueError("MERGE_SELECTION")
        k,i=item.get("kind"),item.get("id")
        if k not in KINDS or not isinstance(i,str) or not i or len(i)>200 or (k,i) in seen:raise ValueError("MERGE_SELECTION")
        seen.add((k,i));action=item.get("action","CREATE" if k=="FEATURE" else "IMPORT")
        if action not in ({"CREATE","MERGE"} if k=="FEATURE" else {"IMPORT"}):raise ValueError("MERGE_ACTION")
        if item.get("target_id") is not None and (not isinstance(item["target_id"],str) or len(item["target_id"])>200):raise ValueError("MERGE_TARGET")
        if any(type(item.get(flag,False)) is not bool for flag in ("allow_duplicate","include_images")):raise ValueError("MERGE_SELECTION")
        yield {"kind":k,"id":i,"action":action,"target_id":item.get("target_id"),"allow_duplicate":item.get("allow_duplicate",False),"include_images":item.get("include_images",False)}

SAFE_INVENTORY_FIELDS={"description","role","publisher","license","lifecycle","package_manager","system_requirements","known_limitations","tags","dependency_class"}

def inventory_plan(c,rid,v,target):
    from . import project_inventory as pi
    if not target:return None
    source=json.loads(v["data"]);previous=row(c,"SELECT data FROM project_record_annotation WHERE root_id=? AND id=?",(rid,target["id"]))
    old=json.loads(previous["data"]) if previous else {};new={};conflicts=[]
    for k in sorted(SAFE_INVENTORY_FIELDS&source.keys()):
        val=source[k]
        try:
            if k=="tags":
                if not isinstance(val,list) or len(val)>100:continue
                val=[pi.safe_text(x,500) for x in val]
            elif k=="dependency_class":
                if val not in pi.CLASSES:continue
            else:val=pi.safe_text(val)
        except ValueError:continue
        if k=="tags":
            prior=old.get(k,[])
            if not isinstance(prior,list):continue
            val=list(dict.fromkeys(prior+val))[:100]
        elif k in old and old[k] not in ("",None,val):
            conflicts.append(k);continue
        if old.get(k)!=val:new[k]=val
    return {"additions":new,"preserved_conflicts":conflicts,"previous_digest":digest(old)}

def metadata_plan(c,rid,source_rid,v):
    from . import localized_metadata as lm
    if not v.get("source_basis_current") or v["language"] not in lm.LANGS:return None
    kind=v["target_kind"];ctx=v.get("source_context",{});target=None
    if kind=="asset":target=target_asset(c,rid,ctx)
    elif kind=="feature":
        ident=imported_feature(c,rid,source_rid,v["target_id"])
        if ident:target={"id":ident}
    elif kind=="inventory":
        target=row(c,"SELECT id FROM project_record WHERE root_id=? AND kind=? AND ecosystem=? AND scope=? AND name=? AND state='CURRENT'",(rid,ctx.get("kind"),ctx.get("ecosystem"),ctx.get("scope"),ctx.get("name")))
    # Capability translation requires a local semantic review, not a name match.
    if not target:return None
    try:
        _,original,basis,_=lm.target(c,rid,kind,target["id"])
        if original!=v["source_original"]:return None
        payload=lm.validate_locale(json.loads(v["payload"]))
        old=row(c,"SELECT id,payload FROM localized_metadata_event WHERE root_id=? AND target_kind=? AND target_id=? AND basis=? AND language=? ORDER BY rowid DESC LIMIT 1",(rid,kind,target["id"],basis,v["language"]))
        return {"id":target["id"],"kind":kind,"basis":basis,"language":v["language"],"payload":payload,"existing_id":old["id"] if old else None,"existing_matches":bool(old and json.loads(old["payload"])==payload)}
    except (ValueError,TypeError,KeyError):return None

def capability_plan(c,rid,v,generation):
    if v.get("semantic_state")!="CONFIRMED" or not generation or not v.get("component"):return None
    comp=v["component"];links=[];assets=[];seen=set()
    if not 1<=len(v["source_links"])<=8:return None
    for l in v["source_links"]:
        a=target_asset(c,rid,l)
        if not a or a["id"] in seen:return None
        info=row(c,"SELECT id,path,sha256,size,kind FROM asset WHERE root_id=? AND id=? AND status='present'",(rid,a["id"]))
        if not info or info["kind"]!="source" or info["size"] is None or info["size"]>2000000:return None
        try:ev=json.loads(l["evidence"])
        except (ValueError,TypeError):return None
        start,end=ev.get("start"),ev.get("end")
        if type(start) is not int or type(end) is not int or not 1<=start<=end or not l.get("purpose"):return None
        seen.add(a["id"]);assets.append({k:info[k] for k in ("id","path","sha256","size")})
        links.append({"asset_id":a["id"],"sha256":a["sha256"],"start":start,"end":end,"purpose":l["purpose"]})
    if v.get("parent_id"):return None # hierarchy must be mapped explicitly
    existing=row(c,"SELECT k.id,k.behavior,k.expected,k.semantic_state FROM capability k JOIN component co ON co.id=k.component_id AND co.root_id=k.root_id WHERE k.root_id=? AND co.name=? AND k.name=?",(rid,comp["name"],v["name"]))
    if existing and (existing["behavior"]!=v["behavior"] or existing["expected"]!=v["expected"]):return None
    payload={"component":comp["name"],"responsibility":comp["responsibility"],"name":v["name"],"behavior":v["behavior"],"expected":v["expected"],"confidence":"LOW","unknowns":"Imported historical semantic claim; exact source links remapped. Local review required; runtime behavior not inferred.","links":links}
    from . import semantics
    try:
        for k,n in (("component",100),("responsibility",1000),("name",160),("behavior",4000),("expected",2000),("confidence",20),("unknowns",2000)):semantics._text(payload,k,n)
        for l in links:semantics._text(l,"purpose",1000)
    except ValueError:return None
    return {"assets":assets,"payload":payload,"existing":existing}

def put_capability(s,rid,detail,generation,actor):
    from . import semantics
    plan=detail.get("capability_proposal")
    if not plan:return None,"REVIEW_REQUIRED"
    c=s.conn;bid=uid();pid=uid();payload=plan["payload"]
    try:semantics._validate(s,rid,{"assets":enc(plan["assets"])},payload)
    except (ValueError,OSError,UnicodeError):return None,"REVIEW_REQUIRED"
    c.execute("INSERT INTO analysis_batch(id,root_id,basis,assets,state,created_at,request_id) VALUES(?,?,?,?,?,?,NULL)",(bid,rid,generation,semantics._json(plan["assets"]),"SUBMITTED",now()))
    fingerprint=hashlib.sha256(semantics._json([rid,bid,generation,payload]).encode()).hexdigest()
    c.execute("INSERT INTO proposal VALUES(?,?,?,?,?,?,?,?,NULL,NULL)",(pid,bid,rid,fingerprint,actor,semantics._json(payload),"PROPOSED",now()))
    semantics._event(s,rid,"PROPOSED",pid,actor,{"basis":generation,"digest":fingerprint,"origin":"KNOWLEDGE_IMPORT"})
    return pid,"CAPABILITY_PROPOSED"

def plan(s,rid,sc,source_hash,source_rid,items):
    s.root(rid);c=s.conn
    sr=row(sc,"SELECT r.id,p.name,p.repo_identity FROM root r JOIN project p ON p.id=r.project_id WHERE r.id=?",(source_rid,))
    if not sr:raise ValueError("MERGE_SOURCE_SCOPE")
    dr=row(c,"SELECT r.id,p.name,p.repo_identity FROM root r JOIN project p ON p.id=r.project_id WHERE r.id=?",(rid,))
    generation=c.execute("SELECT max(revision) FROM generation WHERE root_id=?",(rid,)).fetchone()[0]
    selected=list(selections(items));records=[];image_bytes=0;payload_bytes=0;selected_features=[]
    feature_rows=[dict(r) for r in c.execute("SELECT id,title,original,revision,state FROM future_feature WHERE root_id=? ORDER BY id LIMIT 10001",(rid,))] if any(i["kind"]=="FEATURE" for i in selected) else []
    if len(feature_rows)>10000:raise ValueError("MERGE_TARGET_FEATURE_LIMIT")
    for item in selected:
        k,i=item["kind"],item["id"]
        if QUERIES[k][0] not in tables(sc):raise ValueError("MERGE_SOURCE_SCHEMA")
        v=entry(sc,source_rid,k,i,item["include_images"]);payload_bytes+=len(enc(v).encode("utf-8"))
        if payload_bytes>12_000_000:raise ValueError("MERGE_PAYLOAD_LIMIT")
        ph=digest(v)
        prior=row(c,"SELECT id,target_id,state FROM knowledge_import_event WHERE root_id=? AND source_root_id=? AND kind=? AND source_id=? AND payload_sha256=?",(rid,source_rid,k,i,ph))
        detail={"selection":item,"payload_sha256":ph,"state":"READY","target":None,"duplicates":[],"prior":prior}
        if prior:
            detail["state"]="ALREADY_IMPORTED";detail["target"]={"id":prior["target_id"]} if prior["target_id"] else None
        elif k=="FEATURE":
            dup=[r for r in feature_rows if r["state"]!="MERGED" and (ff.normalize(r["original"])==ff.normalize(v["original"]) or ff.normalize(r["title"])==ff.normalize(v["title"]))]
            detail["duplicates"]=[{x:r[x] for x in ("id","title","revision")} for r in dup]
            if item["action"]=="MERGE":
                target=next((r for r in feature_rows if r["id"]==item["target_id"] and r["state"] not in {"MERGED","REJECTED"}),None)
                if not target:detail["state"]="CONFLICT_TARGET_REQUIRED"
                else:detail["target"]={x:target[x] for x in ("id","title","revision")}
            elif dup and not item["allow_duplicate"]:detail["state"]="CONFLICT_DUPLICATE"
            elif not item["allow_duplicate"] and any(ff.normalize(v["original"])==x[0] or ff.normalize(v["title"])==x[1] for x in selected_features):
                detail["state"]="CONFLICT_DUPLICATE"
            if item["action"]=="CREATE":selected_features.append((ff.normalize(v["original"]),ff.normalize(v["title"])))
            image_bytes+=sum(x["size"] for x in v["images"])
        elif k in {"CATALOG","DEEP_REVIEW"}:
            a=target_asset(c,rid,v,item["target_id"]);detail["asset"]=a
            detail["target"]=a if k=="CATALOG" else deep_target(c,rid,v,a)
            if k=="DEEP_REVIEW" or a is None:detail["state"]="REVIEW_REQUIRED"
        elif k=="CAPABILITY":
            matches=c.execute("SELECT id,name,semantic_state FROM capability WHERE root_id=? AND name=? ORDER BY id LIMIT 2",(rid,v["name"])).fetchall()
            detail["target"]=dict(matches[0]) if len(matches)==1 else None
            detail["capability_proposal"]=capability_plan(c,rid,v,generation)
            detail["state"]="READY" if detail["capability_proposal"] else "REVIEW_REQUIRED"
        elif k=="INVENTORY":
            detail["target"]=row(c,"SELECT id,name,fingerprint FROM project_record WHERE root_id=? AND kind=? AND ecosystem=? AND scope=? AND name=? AND state='CURRENT'",(rid,v["kind"],v["ecosystem"],v["scope"],v["name"]))
            detail["inventory_merge"]=inventory_plan(c,rid,v,detail["target"])
            detail["state"]="READY" if detail["inventory_merge"] and detail["inventory_merge"]["additions"] else "REVIEW_REQUIRED"
        elif k=="METADATA":
            detail["target"]=metadata_plan(c,rid,source_rid,v)
            detail["state"]="READY" if detail["target"] and (not detail["target"]["existing_id"] or detail["target"]["existing_matches"]) else "REVIEW_REQUIRED"
        else:detail["state"]="REVIEW_REQUIRED"
        detail["label"]=v.get("title") or v.get("path") or v.get("name") or v.get("target_kind") or v.get("capability_name") or i
        records.append((detail,v))
    if image_bytes>20*1024*1024:raise ValueError("MERGE_IMAGE_LIMIT")
    result={"source_db_hash":source_hash,"source_root":sr,"target_root":dr,"target_generation":generation,"items":[d for d,_ in records],"image_bytes":image_bytes,"automatic_activation":False,"runtime_verification":"NOT_INFERRED","conflicts":sum(d["state"].startswith("CONFLICT") for d,_ in records)}
    result["confirmation"]=digest(result)
    return result,records

def preview(s,rid,path,source_root_id,items):
    with source(path) as (sc,h,db):
        result,_=plan(s,rid,sc,h,source_root_id,items)
        if backup.file_hash(db)!=h:raise ValueError("MERGE_SOURCE_CHANGED")
        return result

def imported_feature(c,rid,source_rid,source_id):
    r=row(c,"SELECT target_id FROM knowledge_import_event WHERE root_id=? AND source_root_id=? AND kind='FEATURE' AND source_id=? AND target_id IS NOT NULL ORDER BY rowid DESC LIMIT 1",(rid,source_rid,source_id))
    return r["target_id"] if r else None

def put_feature(c,rid,v,detail,source_hash,source_rid,actor):
    item=detail["selection"];stamp=now()
    original=ff.text(v["original"],True);title=ff.text(v["title"],True,240)
    priority=v["priority"] if v["priority"] in ff.PRIORITIES else "UNSPECIFIED"
    incoming=[ff.text(x["description"],True) for x in v["requirements"]]
    if item["action"]=="CREATE":
        ident=uid();number=c.execute("SELECT coalesce(max(number),0)+1 FROM future_feature WHERE root_id=?",(rid,)).fetchone()[0]
        requirements=[{"id":uid(),"description":x} for x in dict.fromkeys(incoming)]
        c.execute("INSERT INTO future_feature VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(ident,rid,number,original,title,ff.text(v["spec"]),ff.text(v["purpose"]),"IMPORT",ff.text("backup:"+source_hash+":"+source_rid+":"+v["id"]),priority,"IDEA",ff.text(v["execution_prompt"]),"",ff.js(requirements),stamp,stamp,1,None))
        rev=1;state="FEATURE_CREATED"
    else:
        ident=detail["target"]["id"];current=ff.row(c,rid,ident);requirements=current["requirements"];known={ff.normalize(x["description"]) for x in requirements}
        for text in incoming:
            if ff.normalize(text) not in known:requirements.append({"id":uid(),"description":text});known.add(ff.normalize(text))
        rev=current["revision"]+1
        c.execute("UPDATE future_feature SET requirements=?,revision=?,updated_at=? WHERE root_id=? AND id=?",(ff.js(requirements),rev,stamp,rid,ident))
        state="FEATURE_MERGED"
    ff.event(c,rid,ident,"KNOWLEDGE_IMPORTED",actor,rev,{"source_root_id":source_rid,"source_id":v["id"],"source_db_hash":source_hash,"source_state":v["state"],"source_revision":v["revision"],"runtime_state_transferred":False})
    return ident,state

def put_catalog(c,rid,v,detail,actor,generation):
    a=detail["target"]
    if not a:return None,"REVIEW_REQUIRED"
    category=catalog.clean(v["category"],100,"category");summary=catalog.clean(v["summary"],500,"summary")
    tags=json.dumps(catalog.terms(json.loads(v["tags"]),"tags"),ensure_ascii=False);aliases=json.dumps(catalog.terms(json.loads(v["aliases"]),"aliases"),ensure_ascii=False)
    limits=catalog.clean(v["limitations"],500,"limitations")
    if v["confidence"] not in {"LOW","MEDIUM","HIGH"}:raise ValueError("MERGE_CATALOG_CONFIDENCE")
    values=(rid,a["id"],a["sha256"],category,summary,tags,aliases,v["confidence"],limits)
    previous=row(c,"SELECT id,state FROM asset_annotation WHERE root_id=? AND asset_id=? AND sha256=? AND category=? AND summary=? AND tags=? AND aliases=? AND confidence=? AND limitations=? AND state IN ('PROPOSED','CONFIRMED') ORDER BY rowid DESC LIMIT 1",values)
    if previous:return previous["id"],"CATALOG_ALREADY_PRESENT"
    ident=uid()
    c.execute("INSERT INTO asset_annotation VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL)",(ident,rid,a["id"],a["sha256"],generation,category,summary,tags,aliases,v["confidence"],limits,"PROPOSED",actor,now()))
    return ident,"CATALOG_PROPOSED"

def copy_images(c,sc,rid,target,v):
    for m in v["images"]:
        img=row(sc,"SELECT * FROM feature_image WHERE root_id=? AND feature_id=? AND id=?",(v["root_id"],v["id"],m["id"]))
        if not img or len(img["content"])!=m["size"] or hashlib.sha256(img["content"]).hexdigest()!=m["sha256"]:raise ValueError("MERGE_IMAGE_HASH")
        c.execute("INSERT OR IGNORE INTO feature_image VALUES(?,?,?,?,?,?,?,?)",(uid(),target,rid,img["name"],img["mime"],img["sha256"],img["content"],now()))

def cyclic(c,source,target):
    seen=set();pending=[target]
    while pending:
        x=pending.pop()
        if x==source:return True
        if x in seen:continue
        seen.add(x)
        if len(seen)>10000:raise ValueError("MERGE_DEPENDENCY_LIMIT")
        pending.extend(r[0] for r in c.execute("SELECT depends_on FROM future_feature_dependency WHERE feature_id=?",(x,)))
    return False



def put_inventory(c,rid,v,detail):
    from . import project_inventory as pi
    target=detail.get("target");plan=detail.get("inventory_merge")
    if not target or not plan or not plan["additions"]:return None,"REVIEW_REQUIRED"
    old=row(c,"SELECT data FROM project_record_annotation WHERE root_id=? AND id=?",(rid,target["id"]))
    previous=json.loads(old["data"]) if old else {}
    if digest(previous)!=plan["previous_digest"]:raise ValueError("MERGE_PLAN_CHANGED")
    merged={**previous,**plan["additions"],"assertion":"AGENT_RECORDED_NOT_RUNTIME_VERIFIED"}
    c.execute("INSERT INTO project_record_annotation VALUES(?,?,?,?,?,?,?) ON CONFLICT(root_id,id) DO UPDATE SET data=excluded.data",(rid,target["id"],v["kind"],v["ecosystem"],v["scope"],v["name"],pi.canon(merged)))
    return target["id"],"INVENTORY_METADATA_MERGED"

def put_metadata(c,rid,v,detail,actor):
    target=detail.get("target")
    if not target or detail["state"]!="READY":return None,"REVIEW_REQUIRED"
    from . import localized_metadata as lm
    _,_,basis,_=lm.target(c,rid,target["kind"],target["id"])
    if basis!=target["basis"]:raise ValueError("MERGE_PLAN_CHANGED")
    existing=row(c,"SELECT id,payload FROM localized_metadata_event WHERE root_id=? AND target_kind=? AND target_id=? AND basis=? AND language=? ORDER BY rowid DESC LIMIT 1",(rid,target["kind"],target["id"],basis,target["language"]))
    if existing:
        if json.loads(existing["payload"])==target["payload"]:return existing["id"],"METADATA_ALREADY_PRESENT"
        return None,"REVIEW_REQUIRED"
    if target["existing_id"]:raise ValueError("MERGE_PLAN_CHANGED")
    ident=uid()
    c.execute("INSERT INTO localized_metadata_event VALUES(?,?,?,?,?,?,?,?,?)",(ident,rid,target["kind"],target["id"],basis,target["language"],lm.encode(target["payload"]),actor,now()))
    return ident,"METADATA_IMPORTED"

def apply(s,rid,path,source_root_id,items,confirmation):
    if not isinstance(confirmation,str) or len(confirmation)!=64:raise ValueError("MERGE_CONFIRMATION")
    c=s.conn;actor="owner-knowledge-import"
    with source(path) as (sc,h,db):
        c.execute("BEGIN IMMEDIATE")
        try:
            result,records=plan(s,rid,sc,h,source_root_id,items)
            if result["confirmation"]!=confirmation:raise ValueError("MERGE_PLAN_CHANGED")
            if result["conflicts"]:raise ValueError("MERGE_CONFLICTS")
            out=[];features={};inventory_changed=False
            for detail,v in records:
                item=detail["selection"];k=item["kind"];ident=item["id"]
                if detail["prior"]:
                    target=detail["prior"]["target_id"]
                    if k=="FEATURE" and target:features[ident]=target
                    out.append({"kind":k,"source_id":ident,"target_id":target,"state":"ALREADY_IMPORTED"});continue
                target=detail["target"]["id"] if detail["target"] else None;state="REVIEW_REQUIRED"
                if k=="FEATURE":
                    target,state=put_feature(c,rid,v,detail,h,source_root_id,actor);features[ident]=target
                    copy_images(c,sc,rid,target,v)
                elif k=="CATALOG":target,state=put_catalog(c,rid,v,detail,actor,result["target_generation"] or 0)
                elif k=="INVENTORY":
                    target,state=put_inventory(c,rid,v,detail);inventory_changed|=state=="INVENTORY_METADATA_MERGED"
                elif k=="METADATA":target,state=put_metadata(c,rid,v,detail,actor)
                elif k=="CAPABILITY":target,state=put_capability(s,rid,detail,result["target_generation"],actor)
                elif k in {"VERSION","EVIDENCE"}:target,state=None,"HISTORICAL_EVIDENCE_IMPORTED"
                event=uid()
                c.execute("INSERT INTO knowledge_import_event VALUES(?,?,?,?,?,?,?,?,?,?,?)",(event,rid,h,source_root_id,k,ident,detail["payload_sha256"],enc(v),target,state,now()))
                out.append({"id":event,"kind":k,"source_id":ident,"target_id":target,"state":state})
            links=[];unresolved=[]
            for detail,v in records:
                if detail["selection"]["kind"]!="FEATURE":continue
                target=features.get(v["id"])
                if not target:continue
                for dep in v["dependencies"]:
                    dest=features.get(dep) or imported_feature(c,rid,source_root_id,dep)
                    if not dest or not c.execute("SELECT 1 FROM future_feature WHERE root_id=? AND id=?",(rid,dest)).fetchone() or cyclic(c,target,dest):
                        unresolved.append({"source_id":v["id"],"depends_on":dep,"reason":"TARGET_MISSING_OR_CYCLE"});continue
                    inserted=c.execute("INSERT OR IGNORE INTO future_feature_dependency VALUES(?,?)",(target,dest)).rowcount
                    if inserted:
                        current=ff.row(c,rid,target);rev=current["revision"]+1
                        c.execute("UPDATE future_feature SET revision=?,updated_at=? WHERE root_id=? AND id=?",(rev,now(),rid,target))
                        ff.event(c,rid,target,"KNOWLEDGE_IMPORTED_DEPENDENCY",actor,rev,{"depends_on":dest,"source_root_id":source_root_id,"source_feature":v["id"],"source_dependency":dep})
                        links.append({"feature_id":target,"depends_on":dest})
            if inventory_changed:
                from . import project_inventory as pi
                pi.merge(s,rid,result["target_generation"] or 0)
            if backup.file_hash(db)!=h:raise ValueError("MERGE_SOURCE_CHANGED")
            c.commit()
            return {"state":"KNOWLEDGE_MERGED","items":out,"dependency_links":links,"unresolved_dependencies":unresolved,"automatic_activation":False,"runtime_verification":"NOT_INFERRED"}
        except BaseException:c.rollback();raise

def history(s,rid,limit=100,offset=0,detail_id=None):
    s.root(rid);c=s.conn;limit=min(200,max(1,int(limit)));offset=max(0,int(offset))
    if detail_id:
        r=row(c,"SELECT * FROM knowledge_import_event WHERE root_id=? AND id=?",(rid,detail_id))
        if not r:raise ValueError("MERGE_RECORD_OUTSIDE_TARGET")
        r["payload"]=json.loads(r["payload"]);return r
    items=[dict(r) for r in c.execute("SELECT id,source_db_hash,source_root_id,kind,source_id,payload_sha256,target_id,state,created_at FROM knowledge_import_event WHERE root_id=? ORDER BY rowid DESC LIMIT ? OFFSET ?",(rid,limit+1,offset))]
    return {"items":items[:limit],"next_cursor":offset+limit if len(items)>limit else None}

def deep_candidates(c,rid,unit):
    # The transferred record is a candidate even when the source hash matches.
    out=[]
    for r in c.execute("SELECT id,payload,source_root_id,created_at FROM knowledge_import_event WHERE root_id=? AND kind='DEEP_REVIEW' AND state='REVIEW_REQUIRED' AND (target_id=? OR json_extract(payload,'$.sha256')=?) ORDER BY rowid DESC LIMIT 101",(rid,unit["id"],unit["sha256"])):
        v=json.loads(r["payload"])
        if v.get("sha256")!=unit["sha256"] or any(v.get(k)!=unit[k] for k in ("fingerprint","kind","syntax_kind","name","start_line","end_line","start_col","end_col","branch_role")):continue
        out.append({"import_id":r["id"],"source_root_id":r["source_root_id"],"recorded_at":r["created_at"],"classification":v["classification"],"payload":json.loads(v["payload"]),"state":"REVIEW_REQUIRED","automatic_reuse":False})
        if len(out)>=20:break
    return out
