"""Conservative evidence assessment; package metadata is not runtime verification."""
from collections import defaultdict
import json,re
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

# Deliberately bounded stable SemVer ranges. Unsupported prerelease, build,
# aliases, git and workspace specs are unknown, never a negative result.
def stable_version(value):
    m=re.fullmatch(r"v?(0|[1-9][0-9]{0,8})[.](0|[1-9][0-9]{0,8})[.](0|[1-9][0-9]{0,8})",value)
    if not m:return None
    return tuple(int(x) for x in m.groups())

def stable_range(spec,eco):
    def partial(text):
        if text in {"*","x","X"}:return (0,0,0),0
        pieces=text.removeprefix("v").split(".")
        if len(pieces)>3:return None
        values=[];wild=False
        for part in pieces:
            if part in {"x","X","*"}:wild=True;continue
            if wild or not re.fullmatch(r"0|[1-9][0-9]{0,8}",part):return None
            values.append(int(part))
        return tuple(values+[0]*(3-len(values))),len(values)
    def upper(v,n):
        return tuple(v[i]+1 if i==n-1 else v[i] if i<n-1 else 0 for i in range(3))
    def item(op,v,n):
        if op in {">",">=","<","<=","="}:
            if n!=3:return None
            return [(op,v)]
        if n==0:return [] if not op else None
        if op=="^" or (eco=="cargo" and not op and n==3):
            i=next((i for i,x in enumerate(v) if x),n-1)
            return [(">=",v),("<",upper(v,i+1))]
        if op=="~":
            return [(">=",v),("<",upper(v,min(n,2)))]
        if not op:
            if n==3:return [("=",v)]
            if eco=="cargo":return None
            return [(">=",v),("<",upper(v,n))]
        return None
    if eco=="cargo" and "||" in spec:return None
    branches=[]
    for branch in spec.split("||"):
        branch=branch.strip()
        if not branch:return None
        if eco=="npm" and (m:=re.fullmatch(r"(\S+)\s+-\s+(\S+)",branch)):
            a,b=partial(m[1]),partial(m[2])
            if not a or not b or not a[1] or not b[1]:return None
            branches.append([(">=",a[0]),("<=",b[0])] if b[1]==3 else [(">=",a[0]),("<",upper(*b))]);continue
        if eco=="npm" and "," in branch:return None
        branch=re.sub(r"(>=|<=|>|<|=|\^|~)\s+",r"\1",branch)
        parts=branch.replace(","," ").split()
        if eco=="cargo" and (branch.count(",")!=len(parts)-1 or any(not x.strip() for x in branch.split(","))):return None
        checks=[]
        for part in parts:
            m=re.fullmatch(r"(>=|<=|>|<|=|\^|~)?(.+)",part)
            parsed=partial(m[2]) if m else None
            if parsed is None:return None
            # Cargo bare partials use caret, while wildcard ranges are npm-only
            # here rather than guessing the semantics of a mixed expression.
            op=m[1] or ""
            if eco=="cargo" and not op and parsed[1]<3 and not any(x in part for x in "*xX"):op="^"
            if eco=="cargo" and any(x in part for x in "*xX"):return None
            comparisons=item(op,*parsed)
            if comparisons is None:return None
            checks.extend(comparisons)
        branches.append(checks)
    return branches

def semver_constraints(required,versions,conditional,eco):
    if not required:return "NOT_RECORDED"
    if not versions:return "NOT_OBSERVED"
    if conditional or len(versions)!=1:return "MULTIPLE_VERSION_CONTEXTS"
    v=stable_version(versions[0])
    ranges=[stable_range(s,eco) for s in required]
    if v is None or any(r is None for r in ranges):return "UNSUPPORTED_CONSTRAINTS"
    def check(op,b):
        return {">":v>b,">=":v>=b,"<":v<b,"<=":v<=b,"=":v==b}[op]
    return "MATCHES_DECLARED_CONSTRAINTS" if all(any(all(check(op,b) for op,b in branch) for branch in r) for r in ranges) else "OUTSIDE_DECLARED_CONSTRAINTS"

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
    elif eco in {"npm","cargo"}:
        result["method"]="STABLE_SEMVER_SUBSET"
        result["installed_constraints"]=semver_constraints(required,installed,conditional,eco)
        result["locked_constraints"]=semver_constraints(required,locked,conditional,eco)
        if not conditional and len(locked)==len(installed)==1:
            a,b=stable_version(locked[0]),stable_version(installed[0])
            if a is not None and b is not None:result["lock_comparison"]="NORMALIZED_MATCH" if a==b else "LOCK_VERSION_DIFFERS"
    elif conditional or len(installed)>1 or len(locked)>1:
        for k in ("installed_constraints","locked_constraints"):
            if result[k]=="UNSUPPORTED_CONSTRAINTS":result[k]="MULTIPLE_VERSION_CONTEXTS"
    return result

def recorded_release_evidence(c,rid):
    """Historical, root-bound trusted release observations; not a live process check."""
    from .ledger import source_status
    raw=c.execute("""SELECT p.evidence_id,p.kind,p.observed_at,p.commit_id,p.metadata,v.*
        FROM evidence_provenance p JOIN evidence e ON e.id=p.evidence_id
        JOIN capability_version v ON v.id=e.version_id
        JOIN capability k ON k.id=v.capability_id AND k.root_id=p.root_id
        WHERE p.root_id=? AND e.trust='LOCAL_OBSERVATION' AND e.result='OBSERVED'
        AND p.kind IN ('BUILD','DEPLOYMENT','ACTIVATION') ORDER BY p.rowid DESC LIMIT 1001""",(rid,)).fetchall()
    by_cap=defaultdict(list);by_version=defaultdict(list);latest={}
    for row in raw[:1000]:
        d=dict(row);m=json.loads(d["metadata"])
        if d["commit_id"]!=m.get("source_commit") or not isinstance(m.get("version"),str):continue
        record={"evidence_id":d["evidence_id"],"kind":d["kind"],"observed_at":d["observed_at"],
            "version":m["version"],"source_commit":d["commit_id"],"capability_id":d["capability_id"],
            "version_id":d["id"],"source_state":source_status(c,rid,d)["state"],
            "trust":"LOCAL_OBSERVATION","current_activation_confirmed":False}
        latest.setdefault(d["kind"],record)
        if len(by_cap[d["capability_id"]])<20:by_cap[d["capability_id"]].append(record)
        if len(by_version[m["version"]])<20:by_version[m["version"]].append(record)
    return {"by_cap":by_cap,"by_version":by_version,"latest":latest,"truncated":len(raw)>1000}

def record_release_links(record,observed):
    # Capability links are explicit user assertions; the linked evidence itself
    # remains local observation. Never imply that a dependency was active.
    links={}
    for cid in record["annotation"].get("capability_ids",[]):
        for r in observed["by_cap"].get(cid,[]):links[r["evidence_id"]]=r
    if record["kind"]=="version" and record["ecosystem"]=="product":
        for r in observed["by_version"].get(record["name"],[]):links[r["evidence_id"]]=r
    items=sorted(links.values(),key=lambda r:r["observed_at"],reverse=True)
    return {"items":items[:20],"truncated":observed["truncated"] or len(items)>20,
        "state":"LAST_RECORDED_OBSERVATION" if items else "NOT_OBSERVED","current_activation_confirmed":False}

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
