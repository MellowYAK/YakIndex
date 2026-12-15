"""Root-scoped, source-bound multilingual metadata, without overwriting originals."""
import hashlib,json,unicodedata
from pathlib import PurePosixPath
from functools import lru_cache
from . import preferences
from .deep_review import validate_locale,LANGS
from .workspace import uid,now

SCHEMA=(
    "CREATE TABLE localized_metadata_event(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),target_kind TEXT NOT NULL,target_id TEXT NOT NULL,basis TEXT NOT NULL,language TEXT NOT NULL,payload TEXT NOT NULL,actor TEXT NOT NULL,recorded_at TEXT NOT NULL)",
    "CREATE INDEX localized_metadata_target ON localized_metadata_event(root_id,target_kind,target_id,basis,language)",
)
KINDS={"asset","capability","feature","inventory"}
def encode(v):return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(",",":"))
def normal(v):return unicodedata.normalize("NFKC",str(v)).casefold()
def digest(v):return hashlib.sha256(encode(v).encode("utf-8")).hexdigest()
@lru_cache(maxsize=1)
def dictionaries():return preferences.dictionaries()
def tr(lang,key,**args):
    d=dictionaries();value=d.get(lang,{}).get(key) or d.get("en",{}).get(key) or key
    try:return value.format(**args)
    except (KeyError,ValueError):return value

def target(c,rid,kind,ident):
    if kind not in KINDS:raise ValueError("INVALID_METADATA_TARGET")
    profile={}
    if kind=="asset":
        row=c.execute("SELECT id,path,kind,sha256,status FROM asset WHERE root_id=? AND id=? AND status='present'",(rid,ident)).fetchone()
        if not row:raise ValueError("Metadata target outside scope")
        ctx=dict(row)
        ann=c.execute("SELECT x.id,x.summary,x.tags,x.aliases,x.category,p.payload FROM asset_annotation x LEFT JOIN catalog_profile p ON p.annotation_id=x.id WHERE x.root_id=? AND x.asset_id=? AND x.sha256=? AND x.state='CONFIRMED' ORDER BY x.rowid DESC LIMIT 1",(rid,ident,row["sha256"])).fetchone()
        profile=json.loads(ann["payload"] or "{}") if ann else {}
        original={"title":profile.get("human_name") or PurePosixPath(row["path"]).name,"description":ann["summary"] if ann else "","tags":json.loads(ann["tags"]) if ann else [],"aliases":json.loads(ann["aliases"]) if ann else []}
        stamp=[ctx,dict(ann) if ann else None]
    elif kind=="capability":
        row=c.execute("SELECT id,name,behavior,expected,semantic_state FROM capability WHERE root_id=? AND id=?",(rid,ident)).fetchone()
        if not row:raise ValueError("Metadata target outside scope")
        ctx=dict(row)
        pr=c.execute("SELECT proposal_id,payload FROM functional_profile WHERE root_id=? AND capability_id=? ORDER BY rowid DESC LIMIT 1",(rid,ident)).fetchone()
        profile=json.loads(pr["payload"]) if pr and row["semantic_state"]=="CONFIRMED" else {}
        ctx["source_links"]=[dict(x) for x in c.execute("SELECT l.asset_id,l.sha256,l.purpose,a.path,a.sha256 AS current_hash,a.status FROM capability_asset l JOIN asset a ON a.id=l.asset_id AND a.root_id=? WHERE l.capability_id=? ORDER BY l.asset_id",(rid,ident))]
        original={"title":profile.get("human_name") or row["name"],"description":profile.get("description") or row["behavior"],"tags":profile.get("tags") or [],"aliases":[]}
        stamp=[ctx,dict(pr) if pr else None]
    elif kind=="feature":
        row=c.execute("SELECT * FROM future_feature WHERE root_id=? AND id=?",(rid,ident)).fetchone()
        if not row:raise ValueError("Metadata target outside scope")
        v=dict(row);ctx={"id":ident}
        original={"title":v["title"],"description":v.get("purpose") or v.get("spec") or v["original"],"tags":[],"aliases":[]}
        stamp={k:v.get(k) for k in ("title","original","spec","purpose","requirements")}
    else:
        row=c.execute("SELECT id,kind,ecosystem,name,scope,fingerprint,payload,state FROM project_record WHERE root_id=? AND id=? AND state='CURRENT'",(rid,ident)).fetchone()
        if not row:raise ValueError("Metadata target outside scope")
        ctx={k:row[k] for k in ("id","kind","ecosystem","name","scope","fingerprint")}
        p=json.loads(row["payload"]);ann=p.get("annotation") or {}
        ctx["observations"]=len(p.get("observations",[]))
        original={"title":row["name"],"description":ann.get("description",""),"tags":ann.get("tags",[]),"aliases":[]}
        stamp=[ctx,original]
    return ctx,original,digest(stamp),profile

def generated(c,rid,kind,ctx,original,lang,counts):
    if kind=="asset":
        label=tr(lang,"metadataKind_"+ctx["kind"])
        title=tr(lang,"metadataFileTitle",kind=label,name=PurePosixPath(ctx["path"]).name)
        tags=[label];suffix=PurePosixPath(ctx["path"]).suffix.lstrip(".")
        if suffix:tags.append(suffix)
        if counts:
            description=tr(lang,"metadataSourceDescription",path=ctx["path"],functions=counts.get("FUNCTION",0),branches=counts.get("BRANCH",0),units=sum(counts.values()))
            tags.extend(tr(lang,"deepKind_"+k) for k,v in counts.items() if v and k in {"FUNCTION","CLASS","BRANCH","IMPORT","CALL","MANUAL_RANGE"})
        else:description=tr(lang,"metadataFileDescription",path=ctx["path"],kind=label)
    elif kind=="capability":
        title=tr(lang,"metadataCapabilityTitle",name=original["title"])
        description=tr(lang,"metadataCapabilityDescription",links=len(ctx["source_links"]))
        tags=[tr(lang,"metadataKind_capability")]
    elif kind=="inventory":
        label=tr(lang,"metadataKind_"+ctx["kind"])
        title=tr(lang,"metadataFileTitle",kind=label,name=ctx["name"])
        description=tr(lang,"metadataInventoryDescription",name=ctx["name"],ecosystem=ctx["ecosystem"],count=ctx["observations"])
        tags=[label,ctx["ecosystem"]]
    else:
        # User-authored idea text is not replaced by an invented translation.
        return {**original,"state":"TRANSLATION_REQUIRED"}
    return {"title":title,"description":description,"tags":list(dict.fromkeys(tags)),"aliases":[],"state":"GENERATED_STRUCTURAL"}

def reviewed(c,rid,kind,ident,basis,profile):
    out={}
    for lang,v in (profile.get("localized") or {}).items():
        if lang in LANGS and isinstance(v,dict):out[lang]={**v,"state":"REVIEWED","provenance":"CONFIRMED_PROFILE"}
    for row in c.execute("SELECT language,payload,id,actor,recorded_at FROM localized_metadata_event WHERE root_id=? AND target_kind=? AND target_id=? AND basis=? ORDER BY rowid",(rid,kind,ident,basis)):
        out[row["language"]]={**json.loads(row["payload"]),"state":"REVIEWED","provenance":"LOCALIZED_METADATA_EVENT","review_id":row["id"],"actor":row["actor"],"recorded_at":row["recorded_at"]}
    return out

def get(c,rid,kind,ident,preferred="en"):
    ctx,original,basis,profile=target(c,rid,kind,ident)
    counts={}
    if kind=="asset" and ctx["kind"]=="source":
        counts={r["kind"]:r["n"] for r in c.execute("SELECT u.kind,count(*) AS n FROM deep_head h JOIN deep_snapshot d ON d.id=h.snapshot_id JOIN deep_unit u ON u.snapshot_id=d.id WHERE h.root_id=? AND h.asset_id=? AND d.sha256=? AND d.path=? GROUP BY u.kind",(rid,ident,ctx["sha256"],ctx["path"]))}
    loc=reviewed(c,rid,kind,ident,basis,profile)
    missing=sorted(LANGS-set(loc))
    for lang in missing:
        if original["description"]:
            loc[lang]={**original,"state":"TRANSLATION_REQUIRED","provenance":"ORIGINAL_SEMANTIC_CONTENT"}
        else:loc[lang]=generated(c,rid,kind,ctx,original,lang,counts)
    return {"target_kind":kind,"target_id":ident,"basis":basis,"original":original,"context":ctx,"localized":loc,"missing_languages":missing,"preferred_language":preferred if preferred in LANGS else "en"}

def present(s,rid,kind,ident):return get(s.conn,rid,kind,ident,preferences.language(s.db))["localized"]

def put(s,rid,kind,ident,expected_basis,localized,actor):
    if not isinstance(localized,dict) or not localized or not set(localized)<=LANGS or not isinstance(actor,str) or not actor.strip() or len(actor)>160:raise ValueError("INVALID_LOCALIZED_METADATA")
    payload={k:validate_locale(v) for k,v in localized.items()}
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        ctx,_,basis,_=target(c,rid,kind,ident)
        if expected_basis!=basis:raise ValueError("STALE metadata basis")
        if kind=="capability" and ctx["semantic_state"]!="CONFIRMED":raise ValueError("STALE capability")
        for lang,v in payload.items():c.execute("INSERT INTO localized_metadata_event VALUES(?,?,?,?,?,?,?,?,?)",(uid(),rid,kind,ident,basis,lang,encode(v),actor,now()))
        c.commit()
        return get(c,rid,kind,ident,preferences.language(s.db))
    except BaseException:c.rollback();raise

TARGETS="""SELECT 'asset' AS kind,id FROM asset WHERE root_id=? AND status='present' AND sha256 IS NOT NULL
UNION ALL SELECT 'capability',id FROM capability WHERE root_id=? AND semantic_state='CONFIRMED'
UNION ALL SELECT 'feature',id FROM future_feature WHERE root_id=? AND state<>'MERGED'
UNION ALL SELECT 'inventory',id FROM project_record WHERE root_id=? AND state='CURRENT'"""
def listing(s,rid,kind=None,locale=None,pending=True,limit=50,offset=0):
    s.root(rid);locale=locale or preferences.language(s.db)
    if locale not in LANGS or (kind is not None and kind not in KINDS):raise ValueError("INVALID_METADATA_TARGET")
    limit=min(200,max(1,int(limit)));offset=max(0,int(offset));c=s.conn;sql=TARGETS;args=[rid]*4
    if kind is not None:sql="SELECT * FROM ("+sql+") WHERE kind=?";args.append(kind)
    total=c.execute("SELECT count(*) FROM ("+sql+")",args).fetchone()[0]
    rows=c.execute(sql+" ORDER BY kind,id LIMIT ? OFFSET ?",(*args,limit,offset)).fetchall()
    items=[]
    for r in rows:
        v=get(c,rid,r["kind"],r["id"],locale)
        if not pending or locale in v["missing_languages"]:items.append(v)
    return {"preferred_language":locale,"items":items,"total_targets":total,"next_cursor":offset+len(rows) if offset+len(rows)<total else None,"page_filtered":pending,"runtime_verification":"NOT_INFERRED"}

def summary(s,rid,limit=8):
    locale=preferences.language(s.db);c=s.conn;total=0;missing={l:0 for l in LANGS};gaps=[]
    for r in c.execute(TARGETS+" ORDER BY kind,id",(rid,rid,rid,rid)):
        kind=r["kind"];ident=r["id"];_,original,basis,profile=target(c,rid,kind,ident);total+=1
        loc=reviewed(c,rid,kind,ident,basis,profile)
        for lang in LANGS-set(loc):missing[lang]+=1
        if locale not in loc and len(gaps)<limit:gaps.append({"target_kind":kind,"target_id":ident,"basis":basis,"title":original["title"],"language":locale})
    return {"preferred_language":locale,"total_targets":total,"missing_by_language":missing,"preferred_language_missing":missing[locale],"gaps":gaps,"runtime_verification":"NOT_INFERRED"}
