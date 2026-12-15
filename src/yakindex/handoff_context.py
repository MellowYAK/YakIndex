"""Canonical, bounded, root-scoped handoff. No source bytes, credentials or execution authority."""
import json,hashlib,re
from collections import Counter
from .workspace import now
from . import universal_workflow,ledger,graph
from .request_audit import current_request

SCHEMA="yakindex.project-handoff/4"
EXTRA_SECTIONS={"review_impact":"review_impact_list","deep_review":"review_units_list","localization":"metadata_list","graph_resolution":"graph_resolution_list"}
# SQL fragments are internal constants, never supplied by a client.
SECTIONS={
    "knowledge_imports":("SELECT id,kind,source_root_id,source_id,payload_sha256,target_id,state,created_at FROM knowledge_import_event WHERE root_id=? ORDER BY rowid DESC","knowledge_import_history"),
    "assets":("SELECT id,path,kind,sha256,size,status,revision FROM asset WHERE root_id=? ORDER BY path,id","files_list"),
    "components":("SELECT id,name,responsibility FROM component WHERE root_id=? ORDER BY name,id","capabilities_list"),
    "capabilities":("SELECT id,component_id,parent_id,name,behavior,expected,semantic_state FROM capability WHERE root_id=? ORDER BY name,id","capability_get"),
    "versions":("SELECT v.* FROM capability_version v JOIN capability k ON k.id=v.capability_id WHERE k.root_id=? ORDER BY v.rowid DESC","version_history"),
    "evidence":("SELECT e.id,e.version_id,e.trust,e.check_name,e.result,e.artifact_sha256,e.recorded_at,p.kind AS evidence_kind,p.commit_id FROM evidence e JOIN capability_version v ON v.id=e.version_id JOIN capability k ON k.id=v.capability_id LEFT JOIN evidence_provenance p ON p.evidence_id=e.id AND p.root_id=k.root_id WHERE k.root_id=? ORDER BY e.rowid DESC","evidence_search"),
    "defects":("SELECT d.* FROM defect d JOIN capability k ON k.id=d.capability_id WHERE k.root_id=? ORDER BY d.rowid DESC","version_history"),
    "repairs":("SELECT r.* FROM repair r JOIN defect d ON d.id=r.defect_id JOIN capability k ON k.id=d.capability_id WHERE k.root_id=? ORDER BY r.rowid DESC","version_history"),
    "dependencies":("SELECT id,kind,ecosystem,scope,name,fingerprint,state FROM project_record WHERE root_id=? ORDER BY kind,name,id","inventory_list"),
    "checkpoints":("SELECT id,version_id,label,kind,created_at FROM source_checkpoint WHERE root_id=? ORDER BY rowid DESC","checkpoint_compare"),
    "batches":("SELECT id,basis,state,created_at,lease_generation,lease_expires_at,heartbeat_at,attempt,request_id FROM analysis_batch WHERE root_id=? ORDER BY rowid DESC","analysis_list"),
    "proposals":("SELECT id,batch_id,state,created_at,reviewed_at FROM proposal WHERE root_id=? ORDER BY rowid DESC","analysis_list"),
    "jobs":("SELECT id,state,created_at,started_at,finished_at,lease_generation,lease_expires_at,heartbeat_at,attempt,request_id,basis_revision FROM index_job WHERE root_id=? ORDER BY rowid DESC","job_status"),
    "workflows":("SELECT id,initial_basis,job_id,created_at,finalized_at,final_basis FROM work_session WHERE root_id=? ORDER BY rowid DESC","work_audit"),
    "features":("SELECT id FROM future_feature WHERE root_id=? ORDER BY number,id","feature_get"),
    "changes":("SELECT h.asset_id,h.revision,h.path,h.sha256,h.status,h.event,h.observed_at FROM asset_history h JOIN asset a ON a.id=h.asset_id WHERE a.root_id=? ORDER BY h.revision DESC,h.asset_id","asset_history"),
    "source_links":("SELECT l.capability_id,l.asset_id,l.sha256,l.purpose,l.evidence FROM capability_asset l JOIN capability k ON k.id=l.capability_id JOIN asset a ON a.id=l.asset_id AND a.root_id=k.root_id WHERE k.root_id=? ORDER BY l.capability_id,l.asset_id","capability_get"),
    "feature_links":("SELECT l.* FROM future_feature_link l JOIN future_feature f ON f.id=l.feature_id WHERE f.root_id=? ORDER BY l.created_at,l.id","feature_get"),
    "feature_dependencies":("SELECT d.* FROM future_feature_dependency d JOIN future_feature f ON f.id=d.feature_id JOIN future_feature p ON p.id=d.depends_on AND p.root_id=f.root_id WHERE f.root_id=? ORDER BY d.feature_id,d.depends_on","feature_roadmap"),
    "decisions":("SELECT id,feature_id,kind,actor,revision,detail,created_at FROM future_feature_event WHERE root_id=? ORDER BY rowid DESC","feature_history"),
    "checkpoint_context":("SELECT x.* FROM checkpoint_context x JOIN source_checkpoint c ON c.id=x.checkpoint_id AND c.root_id=x.root_id WHERE x.root_id=? ORDER BY c.created_at DESC,c.id","checkpoint_compare"),
    "workflow_events":("SELECT e.* FROM work_session_event e JOIN work_session w ON w.id=e.session_id WHERE w.root_id=? ORDER BY e.rowid DESC","work_audit"),
    "images":("SELECT id,feature_id,name,mime,sha256,length(content) AS size,created_at FROM feature_image WHERE root_id=? ORDER BY rowid DESC","feature_image_read")
}
def safe_text(value):
    if not isinstance(value,str):return value
    # Do not serialize obvious credential-bearing strings. User content remains data,
    # not instructions. Never include raw config, request bodies or artifact contents.
    value=re.sub(r"(?i)(https?://)[^/\s@]+:[^/\s@]+@",r"\1[redacted]@",value)
    value=re.sub(r"(?i)\b(token|password|api[_-]?key|secret|authorization)\s*[:=]\s*[^\s,;]+",r"\1=[redacted]",value)
    value=re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+","Bearer [redacted]",value)
    return value
def sanitize(x):
    if isinstance(x,dict):return {k:sanitize(v) for k,v in x.items() if str(k).casefold() not in {"lease_owner","request_key","token","password","secret","api_key","credential","content","lease_token","claim_token","token_hash","authorization","access_token","refresh_token","client_secret"}}
    if isinstance(x,list):return [sanitize(v) for v in x]
    return safe_text(x)
def _digest_rows(c,rid,sql):
    h=hashlib.sha256()
    for row in c.execute(sql,(rid,)):
        h.update(json.dumps(dict(row),sort_keys=True,ensure_ascii=False,separators=(",",":"),default=str).encode("utf-8"))
        h.update(bytes([10]))
    return h.hexdigest()

def context_fingerprints(c,rid,basis,locale,role,expanded):
    """Hash retained metadata, including conservative dependencies of derived sections."""
    raw={k:_digest_rows(c,rid,sql) for k,(sql,_) in SECTIONS.items()}
    extra={
        "feature_data":"SELECT * FROM future_feature WHERE root_id=? ORDER BY rowid",
        "annotations":"SELECT * FROM asset_annotation WHERE root_id=? ORDER BY rowid",
        "proposal_data":"SELECT * FROM proposal WHERE root_id=? ORDER BY rowid",
        "coverage":"SELECT * FROM analysis_coverage WHERE root_id=? ORDER BY rowid",
        "profiles":"SELECT * FROM functional_profile WHERE root_id=? ORDER BY rowid",
        "inventory_annotations":"SELECT * FROM project_record_annotation WHERE root_id=? ORDER BY rowid",
        "reconciliation":"SELECT * FROM feature_reconciliation WHERE root_id=? ORDER BY rowid",
        "localization":"SELECT * FROM localized_metadata_event WHERE root_id=? ORDER BY rowid",
        "deep_snapshots":"SELECT * FROM deep_snapshot WHERE root_id=? ORDER BY rowid",
        "deep_heads":"SELECT * FROM deep_head WHERE root_id=? ORDER BY rowid",
        "version_events":"SELECT e.* FROM version_event e JOIN capability_version v ON v.id=e.version_id JOIN capability k ON k.id=v.capability_id WHERE k.root_id=? ORDER BY e.rowid",
        "workflow_features":"SELECT w.* FROM work_session_feature w JOIN work_session s ON s.id=w.session_id WHERE s.root_id=? ORDER BY w.session_id,w.feature_id",
        "evidence_provenance":"SELECT * FROM evidence_provenance WHERE root_id=? ORDER BY rowid",
        "graph_head":"SELECT * FROM graph_head WHERE root_id=?",
        "graph_attempt":"SELECT * FROM graph_attempt WHERE root_id=? ORDER BY revision",
        "deep_events":"SELECT e.* FROM deep_review_event e JOIN deep_unit u ON u.id=e.unit_id JOIN deep_snapshot d ON d.id=u.snapshot_id WHERE d.root_id=? ORDER BY e.rowid",
        "graph_edges":"SELECT ordinal,source,target,relation,data FROM graph_edge WHERE root_id=? ORDER BY ordinal",
        "review_impact":"SELECT * FROM deep_review_impact WHERE root_id=? ORDER BY asset_id",
        "impact_history":"SELECT * FROM deep_review_impact_history WHERE root_id=? ORDER BY revision,asset_id",
        "queue":"SELECT id,basis,actor,created_at,expires_at,state,lease_seconds FROM deep_review_batch WHERE root_id=? ORDER BY id",
        "root_identity":"SELECT r.*,p.name,p.repo_identity FROM root r JOIN project p ON p.id=r.project_id WHERE r.id=?",
    }
    for k,sql in extra.items():raw[k]=_digest_rows(c,rid,sql)
    dependencies={
        "features":("feature_data","feature_links","feature_dependencies","decisions","images","reconciliation","assets","capabilities","versions","version_events","localization"),
        "versions":("version_events","assets","changes"),
        "capabilities":("profiles","source_links","assets","localization"),
        "evidence":("evidence_provenance",),
        "deep_review":("deep_snapshots","deep_heads","deep_events","assets","review_impact","capabilities"),
        "localization":("feature_data","assets","annotations","capabilities","dependencies","profiles","localization"),
        "graph_resolution":("graph_head","graph_attempt","graph_edges","assets","dependencies"),
        "review_impact":("impact_history","deep_events","deep_heads","assets"),
        "workflows":("workflow_features","workflow_events"),
        "dependencies":("inventory_annotations",),
    }
    def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
    identity={"schema":SCHEMA,"root":rid,"locale":locale,"role":role,"expanded":expanded,"root_identity":raw["root_identity"]}
    sections={}
    for k in [*SECTIONS,*EXTRA_SECTIONS]:
        keys={k,*dependencies.get(k,())}
        sections[k]=digest({**identity,"section":k,"digests":{x:raw[x] for x in keys if x in raw}})
    return digest({**identity,"basis":basis,"digests":raw}),sections

def token(c,rid,basis):
    return context_fingerprints(c,rid,basis,"en","read",False)[0]
def version_identity(c,rid,kind):
    r=c.execute("""SELECT p.commit_id,p.observed_at,p.metadata,e.version_id FROM evidence_provenance p JOIN evidence e ON e.id=p.evidence_id WHERE p.root_id=? AND p.kind=? AND e.trust='LOCAL_OBSERVATION' ORDER BY p.rowid DESC LIMIT 1""",(rid,kind)).fetchone()
    if not r:return {"state":"NOT_OBSERVED_FOR_PROJECT"}
    data=json.loads(r["metadata"])
    return {"state":"LAST_RECORDED_OBSERVATION","commit_id":r["commit_id"],"observed_at":r["observed_at"],"version_id":r["version_id"],"version":data.get("version"),"current_activation_confirmed":False}
def page(s,rid,section,limit,offset,expanded):
    from . import future_features
    if section in EXTRA_SECTIONS:
        from . import deep_review,localized_metadata,graph_resolution,review_impact
        if section=="review_impact":data=review_impact.listing(s,rid,limit,offset)
        elif section=="deep_review":data=deep_review.listing(s,rid,pending=False,limit=limit,offset=offset)
        elif section=="localization":data=localized_metadata.listing(s,rid,pending=False,limit=limit,offset=offset)
        else:data=graph_resolution.listing(s,rid,limit=limit,offset=offset,unresolved=False)
        return {"items":sanitize(data["items"]),"next_cursor":data["next_cursor"],"more_operation":EXTRA_SECTIONS[section],"section":section}
    sql,operation=SECTIONS[section]
    c=s.conn
    rows=[dict(r) for r in c.execute(sql+" LIMIT ? OFFSET ?",(rid,limit+1,offset))]
    more=len(rows)>limit;rows=rows[:limit]
    if section=="features":
        out=[]
        for row in rows:
            f=future_features.get(s,rid,row["id"])
            if not expanded:
                f={k:f.get(k) for k in ("id","number","title","state","priority","requirements","implementation","images","decision","revision","merged_into")}
            elif expanded:
                f["history"]=future_features.history(s,rid,row["id"],limit=limit,offset=0)
            out.append(f)
        rows=out
    elif section=="versions":
        for v in rows:
            v["states"]=ledger._state(c,v["id"]);v["source_status"]=ledger.source_status(c,rid,v)
            v["source_basis"]=json.loads(v["source_basis"])
            if not expanded:
                for k in ("behavior","expected","changes","limitations"):v.pop(k,None)
    elif section in {"source_links","decisions","workflow_events"}:
        for item in rows:
            for k in ("evidence","detail","refs"):
                if k in item and isinstance(item[k],str):
                    try:item[k]=json.loads(item[k])
                    except (ValueError,TypeError):pass
    elif section=="capabilities" and expanded:
        from .functional_profiles import capability
        for item in rows:item["profile"]=capability(c,rid,item["id"])
    return {"items":sanitize(rows),"next_cursor":offset+limit if more else None,"more_operation":operation,"section":section}
def metrics(s,rid):
    c=s.conn
    request=[dict(r) for r in c.execute("""SELECT channel,state,count(*) AS count,coalesce(sum(duration_ms),0) AS duration_ms,coalesce(sum(response_json_bytes),0) AS response_json_bytes,coalesce(sum(source_read_bytes),0) AS source_read_bytes FROM request_audit WHERE root_id=? AND operation NOT IN ('feature_handoff','project_overview') GROUP BY channel,state ORDER BY channel,state""",(rid,))]
    latest=c.execute("SELECT result FROM index_job WHERE root_id=? AND state IN ('COMPLETE','PARTIAL') ORDER BY rowid DESC LIMIT 1",(rid,)).fetchone()
    try:scan=json.loads(latest[0]) if latest and latest[0] else {}
    except (ValueError,TypeError):scan={}
    jobs=[dict(r) for r in c.execute("SELECT state,count(*) AS count FROM index_job WHERE root_id=? GROUP BY state",(rid,))]
    return {"request_counts":request,"jobs":jobs,"latest_scan":{k:scan.get(k) for k in ("observed","counts","hash_stats","dependency_stats","semantic_delta","graph")},"batches":c.execute("SELECT count(*) FROM analysis_batch WHERE root_id=?",(rid,)).fetchone()[0],"proposals":c.execute("SELECT count(*) FROM proposal WHERE root_id=?",(rid,)).fetchone()[0],"scope":"RETAINED_METADATA_ONLY","response_measurement":"SERIALIZED_JSON_BYTES_NOT_WIRE_BYTES","source_measurement":"EXPLICIT_FILE_READ_BYTES","token_telemetry":"NOT_OBSERVED"}
def snapshot(s,rid,role="read",limit=20,offset=0,section=None,expanded=False,expected_revision=None,expected_token=None,known_sections=None,summary_only=False):
    root=dict(s.root(rid));c=s.conn;limit=min(100,max(1,int(limit)));offset=max(0,int(offset))
    if section is not None and section not in SECTIONS and section not in EXTRA_SECTIONS:raise ValueError("Invalid handoff section")
    if not section and offset:raise ValueError("Pagination requires section")
    if offset and (expected_revision is None or not expected_token):raise ValueError("HANDOFF_CONTEXT_REQUIRED")
    if type(summary_only) is not bool or (offset and (summary_only or known_sections is not None)):raise ValueError("HANDOFF_INVALID_CONTEXT_MODE")
    if known_sections is not None:
        if not isinstance(known_sections,dict) or set(known_sections)-set(SECTIONS)-set(EXTRA_SECTIONS) or any(not isinstance(v,str) or not re.fullmatch(r"[0-9a-f]{64}",v) for v in known_sections.values()):raise ValueError("HANDOFF_INVALID_SECTION_FINGERPRINT")
    own_transaction=not c.in_transaction
    if own_transaction:c.execute("BEGIN")
    try:
        audit=universal_workflow.status(s,rid,role,limit=4);basis=audit["basis_revision"]
        if expected_revision is not None and expected_revision!=basis:raise ValueError("STALE handoff revision")
        from .preferences import language
        stamp,section_tokens=context_fingerprints(c,rid,basis,language(s.db),role,expanded)
        if expected_token is not None and expected_token!=stamp:raise ValueError("STALE handoff context")
        g=c.execute("SELECT revision,commit_id,branch,scanned_at FROM generation WHERE root_id=? ORDER BY revision DESC LIMIT 1",(rid,)).fetchone()
        project=c.execute("SELECT id,name,repo_identity FROM project WHERE id=?",(root["project_id"],)).fetchone()
        result={"schema":SCHEMA,"generated_at":now(),"snapshot_only":True,"is_backup":False,"execution_authorized":False,"root":root,"project":dict(project),"source_identity":dict(g) if g else None,"installed_identity":version_identity(c,rid,"DEPLOYMENT"),"active_identity":version_identity(c,rid,"ACTIVATION"),"basis_revision":basis,"basis_token":stamp,"role":role,"scope":[rid],"workflow_id":audit["workflow_id"],"state":audit["state"],"blocker":audit["blocker"],"next_action":audit["next_action"],"can_continue":audit["can_continue"],"coverage":audit["functional_coverage"],"technical":audit["technical"],"recovery":audit["recovery"],"brain_counts":audit["project_brain"]["counts"],"ledger_gaps":audit["ledger_gaps"],"inventory_manifest":audit["inventory_manifest"],"metrics":metrics(s,rid),"image_bytes_included":False,"evidence_bytes_included":False,"request_id":current_request.get()}
        from .onboarding import instructions
        result["agent_protocol"]=instructions() if not summary_only else None
        result["purpose"]=None
        result["deep_review"]=audit["deep_review"]
        result["review_queue"]=audit["review_queue"]
        result["localization"]=audit["localization"]
        result["graph_resolution"]=graph.resolution_summary(c,rid)
        result["architecture"]={"components_are_recorded_mappings":True,"graph":graph.status(c,rid)}
        folders=Counter()
        for row in c.execute("SELECT path FROM asset WHERE root_id=? AND status='present'",(rid,)):
            folders[row[0].rsplit("/",1)[0] if "/" in row[0] else "."]+=1
        result["folders"]={"items":[{"path":p,"files":n} for p,n in sorted(folders.items())[:limit]],"total":len(folders)}
        selected=[section] if section else [*SECTIONS,*EXTRA_SECTIONS]
        changed=[k for k in selected if known_sections is None or known_sections.get(k)!=section_tokens[k]]
        result["section_tokens"]=section_tokens
        result["changed_sections"]=changed
        result["unchanged_sections"]=[k for k in selected if k not in changed]
        result["context_mode"]="SUMMARY_ONLY" if summary_only else "CHANGED_SECTIONS" if known_sections is not None else "FULL_PAGE"
        result["sections"]={} if summary_only else {k:page(s,rid,k,limit,offset if section else 0,expanded) for k in changed}
        result["continuation"]={"basis_revision":basis,"basis_token":stamp,"workflow_id":audit["workflow_id"],"next_action":audit["next_action"],"execution_authorized":False}
        if own_transaction:c.commit()
        return sanitize(result)
    except BaseException:
        if own_transaction:c.rollback()
        raise

def markdown(doc):
    # Render the exact same canonical data, including machine keys and refs.
    lines=["# YakIndex HANDOFF","","> Data snapshot only. Not a backup or authorization to execute.",""]
    for key,value in doc.items():
        if key=="sections":continue
        lines.extend(["## "+key,"","~~~~json",json.dumps(value,ensure_ascii=False,indent=2),"~~~~",""])
    for key,value in doc["sections"].items():
        lines.extend(["## "+key,"","~~~~json",json.dumps(value,ensure_ascii=False,indent=2),"~~~~",""])
    return "\n".join(lines)
