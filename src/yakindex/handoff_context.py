"""Compact project-scoped handoff context. Read-only; not a backup or authorization."""
from . import functional_intelligence, jobs, graph
from .workspace import now

def snapshot(s,rid,limit=50):
    s.root(rid)
    limit=min(200,max(1,int(limit)))
    c=s.conn
    def page(sql,params,operation):
        rows=[dict(x) for x in c.execute(sql+" LIMIT ?",(*params,limit+1))]
        return {"items":rows[:limit],"truncated":len(rows)>limit,"more_operation":operation}
    # Every query scopes the data to the selected root. No grant tokens,
    # config values, raw request payloads, source content or evidence bytes.
    result={"schema":"yakindex.handoff-context/1","generated_at":now(),
            "snapshot_only":True,"execution_authorized":False,"is_backup":False,
            "root":dict(s.root(rid)),"coverage":functional_intelligence.report(s,rid,8)}
    root=result["root"]
    project=c.execute("SELECT id,name FROM project WHERE id=?",(root["project_id"],)).fetchone()
    result["project"]=dict(project) if project else None
    g=c.execute("SELECT revision,commit_id,branch,scanned_at FROM generation WHERE root_id=? ORDER BY revision DESC LIMIT 1",(rid,)).fetchone()
    result["source_identity"]=dict(g) if g else None
    result["installed_identity"]={"state":"NOT_OBSERVED_FOR_PROJECT"}
    result["active_identity"]={"state":"NOT_OBSERVED_FOR_PROJECT"}
    result["graph"]=graph.status(c,rid)
    result["assets"]=page("SELECT id,path,kind,sha256,size,status,revision FROM asset WHERE root_id=? ORDER BY path",(rid,),"files_list")
    result["components"]=page("SELECT id,name,responsibility FROM component WHERE root_id=? ORDER BY name",(rid,),"capabilities_list")
    result["capabilities"]=page("SELECT id,component_id,parent_id,name,behavior,expected,semantic_state FROM capability WHERE root_id=? ORDER BY name",(rid,),"capabilities_list")
    result["versions"]=page("SELECT v.id,v.capability_id,v.human_version,v.basis,v.commit_id,v.created_at FROM capability_version v JOIN capability k ON k.id=v.capability_id WHERE k.root_id=? ORDER BY v.rowid DESC",(rid,),"version_history")
    result["evidence"]=page("SELECT e.id,e.version_id,e.trust,e.check_name,e.result,e.artifact_sha256,e.recorded_at FROM evidence e JOIN capability_version v ON v.id=e.version_id JOIN capability k ON k.id=v.capability_id WHERE k.root_id=? ORDER BY e.rowid DESC",(rid,),"version_history")
    result["defects"]=page("SELECT d.id,d.capability_id,d.version_id,d.evidence_id,d.created_at FROM defect d JOIN capability k ON k.id=d.capability_id WHERE k.root_id=? ORDER BY d.rowid DESC",(rid,),"version_history")
    result["repairs"]=page("SELECT r.id,r.defect_id,r.fix_version_id,r.evidence_id,r.created_at FROM repair r JOIN defect d ON d.id=r.defect_id JOIN capability k ON k.id=d.capability_id WHERE k.root_id=? ORDER BY r.rowid DESC",(rid,),"version_history")
    result["dependencies"]=page("SELECT id,kind,ecosystem,scope,name,fingerprint,state FROM project_record WHERE root_id=? ORDER BY kind,name",(rid,),"installation_manifest")
    result["checkpoints"]=page("SELECT id,version_id,kind,created_at FROM source_checkpoint WHERE root_id=? ORDER BY rowid DESC",(rid,),"checkpoints_list")
    result["batches"]=page("SELECT id,basis,state,created_at FROM analysis_batch WHERE root_id=? AND state IN ('PENDING','SUBMITTED') ORDER BY created_at",(rid,),"analysis_list")
    result["proposals"]=page("SELECT id,batch_id,state,created_at FROM proposal WHERE root_id=? AND state='PROPOSED' ORDER BY created_at",(rid,),"analysis_list")
    recent=jobs.list_jobs(s,rid,limit=min(100,limit))
    # Exclude request_key, lease_owner, raw error text and arbitrary results.
    job_keys=("id","state","created_at","started_at","finished_at","queue_wait_ms","execution_ms","lease_generation","lease_expires_at","heartbeat_at","attempt","request_id")
    result["jobs"]={"items":[{k:j[k] for k in job_keys if k in j} for j in recent["items"]],"next_cursor":recent["next_cursor"],"more_operation":"job_list"}
    result["request_metrics"]={"counts_by_channel_state":[dict(r) for r in c.execute(
        "SELECT channel,state,count(*) AS count,sum(duration_ms) AS recorded_duration_ms FROM request_audit WHERE root_id=? GROUP BY channel,state ORDER BY channel,state",(rid,))],
        "scope":"RETAINED_REQUESTS_ONLY","token_telemetry":"NOT_OBSERVED","wire_bytes":"NOT_OBSERVED"}
    result["next_action"]={"operation":"work_audit","arguments":{"root_id":rid},"required_role":"read"}
    result["recovery"]=s.status(rid)["recovery"]
    return result
