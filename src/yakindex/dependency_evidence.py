"""Conservative evidence assessment; package metadata is not runtime verification."""
from collections import defaultdict
import json
from packaging.specifiers import SpecifierSet, InvalidSpecifier
from packaging.version import Version, InvalidVersion

MAX_USAGE_ROWS=50000
MAX_USAGE_PER_RECORD=20

def python_constraints(required, versions, conditional):
    if not required:return "NOT_RECORDED"
    if not versions:return "NOT_OBSERVED"
    if conditional or len(versions)!=1:return "MULTIPLE_VERSION_CONTEXTS"
    try:
        v=Version(versions[0])
        specs=[SpecifierSet(s) for s in required]
        return "MATCHES_DECLARED_CONSTRAINTS" if all(s.contains(v) for s in specs) else "OUTSIDE_DECLARED_CONSTRAINTS"
    except (InvalidVersion,InvalidSpecifier,ValueError):
        return "UNSUPPORTED_CONSTRAINTS"

def exact_conflict(required):
    # PEP 440 equality normalizes trailing zeros; public and matching local
    # versions can overlap, so do not flag those as contradictory.
    try:
        vs=[Version(s.version) for v in required for s in SpecifierSet(v) if s.operator=="==" and "*" not in s.version]
        return len({Version(v.public) for v in vs})>1 or len({v.local for v in vs if v.local is not None})>1
    except (InvalidVersion,InvalidSpecifier,ValueError):
        return False

def assessments(eco,required,locked,installed,conditional):
    result={"installed_constraints":"NOT_RECORDED" if not required else "NOT_OBSERVED" if not installed else "UNSUPPORTED_CONSTRAINTS",
            "locked_constraints":"NOT_RECORDED" if not required else "NOT_OBSERVED" if not locked else "UNSUPPORTED_CONSTRAINTS",
            "lock_comparison":"NOT_RECORDED" if not locked else "NOT_OBSERVED" if not installed else "MULTIPLE_VERSION_CONTEXTS" if conditional or len(locked)!=1 or len(installed)!=1 else "TEXTUAL_MATCH" if locked==installed else "LOCK_VERSION_DIFFERS",
            "runtime_compatibility":"UNKNOWN","method":"TEXTUAL_METADATA_ONLY"}
    if eco=="python":
        result["method"]="PEP440_SPECIFIER_COMPARISON"
        result["exact_conflict"]=not conditional and exact_conflict(required)
        result["installed_constraints"]=python_constraints(required,installed,conditional)
        result["locked_constraints"]=python_constraints(required,locked,conditional)
        if locked and installed and not conditional and len(locked)==len(installed)==1:
            try:
                result["lock_comparison"]="NORMALIZED_MATCH" if Version(locked[0])==Version(installed[0]) else "LOCK_VERSION_DIFFERS"
            except InvalidVersion:
                result["lock_comparison"]="UNSUPPORTED_CONSTRAINTS"
    elif conditional or len(installed)>1 or len(locked)>1:
        for k in ("installed_constraints","locked_constraints"):
            if result[k]=="UNSUPPORTED_CONSTRAINTS":result[k]="MULTIPLE_VERSION_CONTEXTS"
    return result

def usage(c,rid,selected_ids):
    """Read explicit graph-to-manifest references only from the current source basis."""
    from .graph import ENGINE
    g=c.execute("SELECT revision FROM generation WHERE root_id=? ORDER BY revision DESC LIMIT 1",(rid,)).fetchone()
    h=c.execute("SELECT revision,engine FROM graph_head WHERE root_id=?",(rid,)).fetchone()
    last=c.execute("SELECT revision,state,detail FROM graph_attempt WHERE root_id=? ORDER BY revision DESC LIMIT 1",(rid,)).fetchone()
    if not g or not h or not last:return {"state":"NOT_OBSERVED","items":{},"truncated":False}
    detail=json.loads(last["detail"])
    if h["engine"]!=ENGINE or last["revision"]!=g["revision"] or last["state"] not in {"published","unchanged"} or detail.get("graph_revision")!=h["revision"]:
        return {"state":"STALE_GRAPH_BASIS","items":{},"truncated":False}
    if not selected_ids:return {"state":"STATIC_REFERENCE_EVIDENCE","items":{},"truncated":False}
    rows=c.execute("""SELECT e.ordinal,e.relation,e.data,a.id AS asset_id,a.path,a.sha256,j.value AS record_id
        FROM graph_edge e JOIN graph_node n ON n.root_id=e.root_id AND n.id=e.source
        JOIN asset a ON a.root_id=n.root_id AND a.id=n.asset_id AND a.status='present'
        JOIN json_each(e.data,'$.resolution.target.evidence.dependency_ids') j
        JOIN project_record p ON p.root_id=e.root_id AND p.id=j.value AND p.kind='dependency' AND p.state='CURRENT'
        WHERE e.root_id=? ORDER BY e.ordinal,j.value LIMIT ?""",(rid,MAX_USAGE_ROWS+1)).fetchall()
    out=defaultdict(lambda:{"references":[],"reference_count":0})
    knowledge_cache={}
    from .review_impact import linked_knowledge
    for r in rows[:MAX_USAGE_ROWS]:
        if r["record_id"] not in selected_ids:continue
        group=out[r["record_id"]];group["reference_count"]+=1
        if len(group["references"])>=MAX_USAGE_PER_RECORD:continue
        target=json.loads(r["data"])["resolution"]["target"]
        e=target.get("evidence",{});line=e.get("call_line") or e.get("start")
        if not isinstance(line,int) or line<1:line=None
        units=[]
        if line:
            units=[dict(x) for x in c.execute("""SELECT u.id,u.kind,u.name,u.start_line,u.end_line
                FROM deep_head h JOIN deep_snapshot s ON s.id=h.snapshot_id JOIN deep_unit u ON u.snapshot_id=s.id
                WHERE h.root_id=? AND h.asset_id=? AND s.sha256=? AND s.path=? AND u.start_line<=? AND u.end_line>=?
                AND u.kind IN ('FUNCTION','BRANCH','IMPORT','CALL','DECISION') ORDER BY u.end_line-u.start_line,u.ordinal LIMIT 8""",(rid,r["asset_id"],r["sha256"],r["path"],line,line))]
        if r["asset_id"] not in knowledge_cache:knowledge_cache[r["asset_id"]]=linked_knowledge(c,rid,r["asset_id"])
        group["references"].append({"graph_revision":h["revision"],"edge_ordinal":r["ordinal"],"relation":r["relation"],"reason":target.get("reason"),"asset_id":r["asset_id"],"path":r["path"],"sha256":r["sha256"],"line":line,"module":e.get("module"),"candidate_record_count":len(e.get("dependency_ids",[])),"units":units,"knowledge_links":knowledge_cache[r["asset_id"]],"runtime_verification":"NOT_INFERRED"})
    for group in out.values():group["truncated"]=group["reference_count"]>len(group["references"])
    return {"state":"STATIC_REFERENCE_EVIDENCE","graph_revision":h["revision"],"items":dict(out),"truncated":len(rows)>MAX_USAGE_ROWS,"scope":"STATIC_REFERENCES_ONLY"}
