"""Optional reviewed functional metadata, retaining immutable proposal provenance."""
import json
from .workspace import now

SCHEMA=(
    """CREATE TABLE functional_profile(capability_id TEXT NOT NULL REFERENCES capability(id), proposal_id TEXT PRIMARY KEY REFERENCES proposal(id), root_id TEXT NOT NULL REFERENCES root(id), basis INTEGER NOT NULL, payload TEXT NOT NULL, recorded_at TEXT NOT NULL)""",
    """CREATE INDEX functional_profile_cap ON functional_profile(root_id,capability_id,recorded_at)""",
    """CREATE TABLE catalog_profile(annotation_id TEXT PRIMARY KEY REFERENCES asset_annotation(id),payload TEXT NOT NULL)""",
)
TEXT=("human_name","description","role","entrypoint","configuration","permissions","runtime","limitations")
LIST=("tags","categories","activation_channels","related_capability_ids","dependency_ids","service_ids","symbol_ids")
REFS={"related_capability_ids":"capability","dependency_ids":"project_record","service_ids":"project_record","symbol_ids":"graph_node"}
CHANNELS={"GUI","CLI","API","MCP","SERVICE","LIBRARY","OTHER"}
def encode(v):return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(",",":"))
def validate(c,rid,value,asset_ids):
    if value is None:return {}
    if not isinstance(value,dict) or set(value)-set(TEXT+LIST+("aliases_by_language","localized")):raise ValueError("INVALID_FUNCTIONAL_PROFILE")
    for k in TEXT:
        if k in value and (not isinstance(value[k],str) or len(value[k])>4000):raise ValueError("INVALID_FUNCTIONAL_PROFILE")
    for k in LIST:
        if k not in value:continue
        items=value[k]
        if not isinstance(items,list) or len(items)>50 or any(not isinstance(x,str) or not x.strip() or len(x)>240 for x in items):raise ValueError("INVALID_FUNCTIONAL_PROFILE")
        if k=="activation_channels" and not set(items)<=CHANNELS:raise ValueError("INVALID_FUNCTIONAL_CHANNEL")
        table=REFS.get(k)
        if table:
            for ident in items:
                row=c.execute("SELECT * FROM "+table+" WHERE root_id=? AND id=?",(rid,ident)).fetchone()
                if row is None:raise ValueError("FUNCTIONAL_REFERENCE_OUTSIDE_SCOPE")
                if table=="project_record" and row["state"]!="CURRENT":raise ValueError("FUNCTIONAL_REFERENCE_STALE")
                if k=="service_ids" and row["kind"]!="service":raise ValueError("INVALID_SERVICE_REFERENCE")
                if table=="graph_node" and row["asset_id"] not in asset_ids:raise ValueError("FUNCTIONAL_SYMBOL_OUTSIDE_SOURCE")
    aliases=value.get("aliases_by_language",{})
    if not isinstance(aliases,dict) or len(aliases)>20:raise ValueError("INVALID_FUNCTIONAL_ALIASES")
    for k,v in aliases.items():
        if not isinstance(k,str) or len(k)>20 or not isinstance(v,list) or len(v)>20 or any(not isinstance(x,str) or len(x)>200 for x in v):raise ValueError("INVALID_FUNCTIONAL_ALIASES")
    if "localized" in value:
        from .deep_review import validate_locale,LANGS
        localized=value["localized"]
        if not isinstance(localized,dict) or not localized or not set(localized)<=LANGS:raise ValueError("INVALID_LOCALIZED_METADATA")
        for v in localized.values():validate_locale(v)
    if len(encode(value))>24000:raise ValueError("INVALID_FUNCTIONAL_PROFILE")
    return value

def record(c,rid,cid,pid,basis,data):
    profile={**(data.get("profile") or {}),"confidence":data["confidence"],"unknowns":data["unknowns"],"source_links":data["links"]}
    c.execute("INSERT INTO functional_profile VALUES(?,?,?,?,?,?)",(cid,pid,rid,basis,encode(profile),now()))

def capability(c,rid,cid):
    row=c.execute("SELECT * FROM functional_profile WHERE root_id=? AND capability_id=? ORDER BY rowid DESC LIMIT 1",(rid,cid)).fetchone()
    if not row:return {"state":"UNKNOWN","reason":"PROFILE_NOT_RECORDED","runtime_verification":"NOT_INFERRED"}
    result=json.loads(row["payload"])
    state=c.execute("SELECT semantic_state FROM capability WHERE root_id=? AND id=?",(rid,cid)).fetchone()
    for k in TEXT+LIST+("aliases_by_language",):result.setdefault(k,None)
    result.update(state="CURRENT" if state and state[0]=="CONFIRMED" else "STALE",proposal_id=row["proposal_id"],basis_revision=row["basis"],recorded_at=row["recorded_at"],runtime_verification="NOT_INFERRED")
    return result

def catalog(c,annotation_id):
    row=c.execute("SELECT payload FROM catalog_profile WHERE annotation_id=?",(annotation_id,)).fetchone()
    return json.loads(row[0]) if row else {}
