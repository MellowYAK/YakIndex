"""Source-bound external enrichment and local metadata search; no model runner."""
import json,re,unicodedata
from .functional_profiles import catalog as stored_profile
from .workspace import uid,now
from .semantics import revision

def clean(value,limit,name):
    if not isinstance(value,str) or not value.strip() or len(value)>limit:raise ValueError("Invalid "+name)
    return value.strip()
def terms(value,name):
    if not isinstance(value,list) or len(value)>16:raise ValueError("Invalid "+name)
    result=[]
    for v in value:
        v=clean(v,80,name)
        if v.casefold() not in {x.casefold() for x in result}:result.append(v)
    return result
def row_json(row):
    r=dict(row)
    for field in ("tags","aliases"):r[field]=json.loads(r[field])
    return r
def asset(s,rid,aid,digest):
    a=s.conn.execute("SELECT * FROM asset WHERE root_id=? AND id=? AND status='present' AND sha256=?",(rid,aid,digest)).fetchone()
    if not a:raise ValueError("Asset outside scope, unhashable or stale")
    return a
def plan(s,rid,limit=8):
    limit=min(20,max(1,int(limit)))
    c=s.conn
    base="FROM asset a WHERE a.root_id=? AND a.status='present' AND a.sha256 IS NOT NULL"
    pending=" AND NOT EXISTS(SELECT 1 FROM asset_annotation x WHERE x.root_id=a.root_id AND x.asset_id=a.id AND x.sha256=a.sha256 AND x.state IN ('CONFIRMED','PROPOSED'))"
    count=c.execute("SELECT count(*) "+base+pending,(rid,)).fetchone()[0]
    rows=[dict(r) for r in c.execute("SELECT a.id AS asset_id,a.path,a.kind,a.sha256,a.size "+base+pending+" ORDER BY a.path LIMIT ?",(rid,limit))]
    for a in rows:
        a["symbols"]=[r[0] for r in c.execute("SELECT label FROM graph_node WHERE root_id=? AND asset_id=? ORDER BY label LIMIT 12",(rid,a["asset_id"]))]
        a["capabilities"]=[r[0] for r in c.execute("SELECT cap.name FROM capability_asset l JOIN capability cap ON cap.id=l.capability_id WHERE cap.root_id=? AND l.asset_id=? AND l.sha256=? AND cap.semantic_state='CONFIRMED' ORDER BY cap.name LIMIT 12",(rid,a["asset_id"],a["sha256"]))]
    proposed=c.execute("SELECT count(*) FROM asset_annotation x JOIN asset a ON a.id=x.asset_id AND a.root_id=x.root_id WHERE x.root_id=? AND x.state='PROPOSED' AND a.status='present' AND a.sha256=x.sha256",(rid,)).fetchone()[0]
    from .functional_intelligence import report
    return {"coverage":report(s,rid,limit),"basis_revision":revision(s,rid),"pending_count":count,"pending_proposals":proposed,"items":rows,"instruction":"Read only needed source ranges or use observed metadata for non-text assets. Submit a short summary, category, tags and aliases; include limitations. No runtime proof."}
def submit(s,rid,basis,items,actor):
    if not isinstance(items,list) or not 1<=len(items)<=8:raise ValueError("Submit 1..8 annotations")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        if basis!=revision(s,rid):raise ValueError("STALE basis")
        output=[];seen=set()
        for item in items:
            if not isinstance(item,dict) or set(item)-{"profile"}!={"asset_id","sha256","category","summary","tags","aliases","confidence","limitations"}:raise ValueError("Invalid annotation fields")
            aid=item["asset_id"];digest=item["sha256"]
            if aid in seen:raise ValueError("Duplicate asset in batch")
            seen.add(aid);asset(s,rid,aid,digest)
            category=clean(item["category"],100,"category");summary=clean(item["summary"],500,"summary")
            tags=terms(item["tags"],"tags");aliases=terms(item["aliases"],"aliases")
            confidence=item["confidence"]
            if confidence not in {"LOW","MEDIUM","HIGH"}:raise ValueError("Invalid confidence")
            limitations=clean(item["limitations"],500,"limitations")
            tags_json=json.dumps(tags,ensure_ascii=False);aliases_json=json.dumps(aliases,ensure_ascii=False)
            values=(rid,aid,digest,category,summary,tags_json,aliases_json,confidence,limitations)
            previous=c.execute("SELECT id,state FROM asset_annotation WHERE root_id=? AND asset_id=? AND sha256=? AND category=? AND summary=? AND tags=? AND aliases=? AND confidence=? AND limitations=? AND state IN ('PROPOSED','CONFIRMED') ORDER BY rowid DESC LIMIT 1",values).fetchone()
            from .functional_profiles import validate,catalog as stored_profile,encode
            profile=validate(c,rid,item.get("profile"),{aid})
            if previous and stored_profile(c,previous["id"])==profile:output.append({**dict(previous),"duplicate":True});continue
            ident=uid()
            c.execute("INSERT INTO asset_annotation VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL)",(ident,rid,aid,digest,basis,category,summary,tags_json,aliases_json,confidence,limitations,"PROPOSED",actor,now()))
            if profile:c.execute("INSERT INTO catalog_profile VALUES(?,?)",(ident,encode(profile)))
            output.append({"id":ident,"state":"PROPOSED","duplicate":False})
        c.commit();return output
    except BaseException:c.rollback();raise
def review(s,rid,ids,decision,actor):
    if decision not in {"CONFIRM","REJECT"} or not isinstance(ids,list) or not 1<=len(ids)<=8 or len(set(ids))!=len(ids):raise ValueError("Invalid annotation review")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        output=[]
        for ident in ids:
            r=c.execute("SELECT * FROM asset_annotation WHERE id=? AND root_id=? AND state='PROPOSED'",(ident,rid)).fetchone()
            if not r:raise ValueError("Annotation unavailable")
            a=asset(s,rid,r["asset_id"],r["sha256"]) if decision=="CONFIRM" else None
            # For supported text assets, verify exact current bytes through the existing reader.
            if a is not None and a["kind"] in {"source","configuration","document"} and a["size"]<=2000000:
                try:s.file_read(rid,a["id"],1,1)
                except UnicodeError:pass # inventory hash remains the observed binary basis
            state="CONFIRMED" if decision=="CONFIRM" else "REJECTED"
            c.execute("UPDATE asset_annotation SET state=?,reviewer=?,reviewed_at=? WHERE id=?",(state,actor,now(),ident))
            if state=="CONFIRMED":
                from .functional_profiles import validate,catalog as stored_profile
                profile=validate(c,rid,stored_profile(c,ident),{r["asset_id"]})
                aliases=[v for vals in profile.get("aliases_by_language",{}).values() for v in vals]
                c.execute("INSERT INTO annotation_search VALUES(?,?,?,?,?,?)",(ident,rid,r["category"],r["summary"]," ".join(json.loads(r["tags"]))," ".join(json.loads(r["aliases"])+aliases+[profile.get("human_name",""),profile.get("description",""),profile.get("role","")])))
            output.append({"id":ident,"state":state})
        c.commit();return output
    except BaseException:c.rollback();raise
def detail(s,rid,aid,limit=20):
    a=s.conn.execute("SELECT id,path,kind,size,sha256,status FROM asset WHERE id=? AND root_id=?",(aid,rid)).fetchone()
    if not a:raise ValueError("Asset outside scope")
    rows=[]
    for r in s.conn.execute("SELECT * FROM asset_annotation WHERE root_id=? AND asset_id=? ORDER BY rowid DESC LIMIT ?",(rid,aid,min(50,max(1,int(limit))))):
        x=row_json(r);x["profile"]=stored_profile(s.conn,r["id"]);x["freshness"]="CURRENT" if a["status"]=="present" and a["sha256"]==r["sha256"] else "STALE";rows.append(x)
    from .functional_intelligence import asset_context
    from .localized_metadata import present
    return {"asset":dict(a),"annotations":rows,"localized":present(s,rid,"asset",aid) if a["status"]=="present" else {},"functional_context":asset_context(s,rid,aid,limit)}
def pending(s,rid,limit=20):
    rows=[]
    for r in s.conn.execute("SELECT x.*,a.path,a.sha256 AS current_hash,a.status AS asset_status FROM asset_annotation x JOIN asset a ON a.id=x.asset_id AND a.root_id=x.root_id WHERE x.root_id=? AND x.state='PROPOSED' ORDER BY x.rowid DESC LIMIT ?",(rid,min(50,max(1,int(limit))))):
        x=row_json(r);x["profile"]=stored_profile(s.conn,r["id"]);x["freshness"]="CURRENT" if x["sha256"]==x["current_hash"] and x["asset_status"]=="present" else "STALE";rows.append(x)
    return rows
def search(s,rid,query="",category="",tag="",include_stale=False,limit=20):
    if not isinstance(query,str) or len(query)>300:raise ValueError("Invalid query")
    if not isinstance(category,str) or not isinstance(tag,str) or len(category)>100 or len(tag)>80:raise ValueError("Invalid filter")
    normalize=lambda v:unicodedata.normalize("NFKC",str(v or "")).casefold()
    words=list(dict.fromkeys(re.findall(r"[^\W_]+",normalize(query),re.UNICODE)))[:12]
    limit=min(50,max(1,int(limit)))
    c=s.conn
    # Latest confirmed description for each asset; older versions remain in detail history.
    sql="""SELECT x.*,a.path,a.kind,a.sha256 AS current_hash,a.status AS asset_status FROM asset_annotation x JOIN asset a ON a.id=x.asset_id AND a.root_id=x.root_id WHERE x.root_id=? AND x.state='CONFIRMED' AND x.rowid=(SELECT max(y.rowid) FROM asset_annotation y WHERE y.asset_id=x.asset_id AND y.root_id=x.root_id AND y.state='CONFIRMED')"""
    if not include_stale:sql+=" AND a.status='present' AND a.sha256=x.sha256"
    from .localized_metadata import present as localized
    candidates={};current_confirmed=set()
    if words:
        match=" OR ".join('"'+w+'"*' for w in words)
        ranked={r["annotation_id"]:i for i,r in enumerate(c.execute("SELECT annotation_id FROM annotation_search WHERE annotation_search MATCH ? AND root_id=? ORDER BY bm25(annotation_search)",(match,rid)))}
    else:ranked={}
    for r in c.execute(sql,(rid,)):
        x=row_json(r)
        pr=stored_profile(c,x["id"])
        loc=localized(s,rid,"asset",x["asset_id"]) if x["asset_status"]=="present" else {}
        if x["asset_status"]=="present" and x["current_hash"]==x["sha256"]:current_confirmed.add(x["asset_id"])
        localized_tags=[v for item in loc.values() for v in item.get("tags",[])]
        if category and normalize(category) not in {normalize(v) for v in [x["category"]]+pr.get("categories",[])+localized_tags}:continue
        if tag and normalize(tag) not in {normalize(v) for v in x["tags"]+pr.get("tags",[])+localized_tags}:continue
        if words and x["id"] not in ranked and not any(w in normalize(json.dumps([x["path"],x["summary"],x["tags"],x["aliases"],pr,loc],ensure_ascii=False)) for w in words):continue
        candidates[x["asset_id"]]=(ranked.get(x["id"],100000),{"asset_id":x["asset_id"],"path":x["path"],"kind":x["kind"],"sha256":x["current_hash"],"annotation_sha256":x["sha256"],"profile":pr,"localized":loc,"category":x["category"],"summary":x["summary"],"tags":x["tags"],"aliases":x["aliases"],"confidence":x["confidence"],"limitations":x["limitations"],"freshness":"CURRENT" if x["asset_status"]=="present" and x["current_hash"]==x["sha256"] else "STALE","match_type":"SEMANTIC_METADATA","reviewed_at":x["reviewed_at"]})
    # Existing structural index and confirmed capability names provide fallback before enrichment.
    if words and not category and not tag:
        from .graph import search as symbol_search
        ids=set()
        for w in words:
            ids.update(r["asset_id"] for r in symbol_search(c,rid,w,limit) if r["asset_id"])
            pattern="%"+w+"%"
            ids.update(r[0] for r in c.execute("SELECT DISTINCT l.asset_id FROM capability_asset l JOIN capability cap ON cap.id=l.capability_id JOIN component co ON co.id=cap.component_id JOIN asset a ON a.id=l.asset_id WHERE cap.root_id=? AND cap.semantic_state='CONFIRMED' AND a.sha256=l.sha256 AND (cap.name LIKE ? OR cap.behavior LIKE ? OR co.name LIKE ? OR co.responsibility LIKE ?) LIMIT ?",(rid,pattern,pattern,pattern,pattern,limit)))
            ids.update(r[0] for r in c.execute("SELECT id FROM asset WHERE root_id=? AND status='present' AND sha256 IS NOT NULL AND lower(path) LIKE ? ORDER BY path LIMIT ?",(rid,pattern,limit)))
        for aid in sorted(ids):
            if aid in candidates:continue
            a=c.execute("SELECT id,path,kind,sha256 FROM asset WHERE root_id=? AND id=? AND status='present'",(rid,aid)).fetchone()
            if a:candidates[aid]=(200000,{"asset_id":aid,"path":a["path"],"kind":a["kind"],"sha256":a["sha256"],"summary":None,"category":None,"tags":[],"freshness":"STRUCTURAL_ONLY","match_type":"PATH_SYMBOL_OR_CAPABILITY"})
    # Structural metadata is visible and searchable before semantic review.
    for asset_row in c.execute("SELECT id,path,kind,sha256 FROM asset WHERE root_id=? AND status='present' AND sha256 IS NOT NULL ORDER BY path",(rid,)):
        aid=asset_row["id"]
        if aid in current_confirmed:continue
        loc=localized(s,rid,"asset",aid)
        local_tags={normalize(v) for item in loc.values() for v in item.get("tags",[])}
        if category and normalize(category) not in local_tags|{normalize(asset_row["kind"])}:continue
        if tag and normalize(tag) not in local_tags:continue
        if words and aid not in candidates and not any(w in normalize(json.dumps([asset_row["path"],loc],ensure_ascii=False)) for w in words):continue
        previous=candidates.get(aid)
        if previous:previous[1]["localized"]=loc
        else:candidates[aid]=(300000,{"asset_id":aid,"path":asset_row["path"],"kind":asset_row["kind"],"sha256":asset_row["sha256"],"summary":None,"category":asset_row["kind"],"tags":[],"localized":loc,"freshness":"STRUCTURAL_ONLY","match_type":"GENERATED_STRUCTURAL"})
    from .inventory import language
    result=[{**x[1],"language":language(x[1]["path"]) if x[1]["kind"]=="source" else None} for x in sorted(candidates.values(),key=lambda x:(x[0],x[1]["path"]))]
    return {"items":result[:limit],"total":len(result),"truncated":len(result)>limit,"scope":"indexed root","mode":"LOCAL_KEYWORD_METADATA","limitations":"Lexical search, not vector similarity. Results are source mappings, not runtime verification."}
