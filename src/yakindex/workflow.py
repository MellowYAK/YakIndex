"""Compact local work handoff. No model calls, new index or automatic semantic approval."""
import json
from . import semantics,catalog,graph,jobs

def audit(s,rid,limit=4):
    if not isinstance(limit,int) or not 1<=limit<=8:raise ValueError("limit must be 1..8")
    c=s.conn
    own_transaction=not c.in_transaction
    if own_transaction:c.execute("BEGIN")
    try:
        basis=semantics.revision(s,rid)
        st=s.status(rid)
        g=graph.status(c,rid)
        a=semantics.analysis_plan(s,rid,limit)
        t=catalog.plan(s,rid,limit)
        proposals=c.execute("SELECT count(*) FROM proposal p JOIN analysis_batch b ON b.id=p.batch_id WHERE p.root_id=? AND b.basis=? AND p.state='PROPOSED'",(rid,basis)).fetchone()[0]
        pending=[dict(r) for r in c.execute("SELECT p.id,p.batch_id FROM proposal p JOIN analysis_batch b ON b.id=p.batch_id WHERE p.root_id=? AND b.basis=? AND p.state='PROPOSED' ORDER BY p.created_at LIMIT ?",(rid,basis,limit))]
        ann=[dict(x) for x in c.execute("SELECT x.id,x.asset_id,a.path FROM asset_annotation x JOIN asset a ON a.id=x.asset_id AND a.root_id=x.root_id WHERE x.root_id=? AND x.state='PROPOSED' AND a.status='present' AND a.sha256=x.sha256 ORDER BY x.rowid LIMIT ?",(rid,limit))]
        # Count current annotation proposals by asset, not multiple alternative descriptions.
        proposed_assets=c.execute("SELECT count(DISTINCT x.asset_id) FROM asset_annotation x JOIN asset a ON a.id=x.asset_id AND a.root_id=x.root_id WHERE x.root_id=? AND x.state='PROPOSED' AND a.status='present' AND a.sha256=x.sha256",(rid,)).fetchone()[0]
        head=g["head"];last=g["last_attempt"]
        current=bool(basis and head and last and last["revision"]==basis and last["state"] in {"published","unchanged"} and last["detail"].get("graph_revision")==head["revision"])
        published=c.execute("SELECT detail FROM graph_attempt WHERE root_id=? AND revision=? AND state='published'",(rid,head["revision"])).fetchone() if head else None
        detail=json.loads(published[0]) if published else {}
        inventory=st["inventory"]
        uncertain={k:v for k,v in inventory.items() if k not in {"present","deleted","excluded_aggregate"} and v}
        oversized=c.execute("SELECT count(*) FROM asset WHERE root_id=? AND status='present' AND kind='source' AND (size>2000000 OR sha256 IS NULL)",(rid,)).fetchone()[0]
        semantic={"eligible_sources":a["eligible_source_count"],"unlinked_current_hashes":a["unlinked_current_hash_count"],"coverage_pending":a["pending_review_count"],"functional_proposals":proposals,"catalog_missing":t["pending_count"],"catalog_proposals":t["pending_proposals"],"catalog_assets_awaiting_review":proposed_assets}
        batches=[dict(r) for r in c.execute("SELECT id,basis,state,created_at,assets,lease_generation,lease_expires_at,heartbeat_at,attempt,request_id FROM analysis_batch WHERE root_id=? AND basis=? AND state IN ('PENDING','SUBMITTED') ORDER BY created_at LIMIT ?",(rid,basis,limit))]
        for row in batches:row["assets"]=json.loads(row["assets"])
        semantic["open_batches"]=c.execute("SELECT count(*) FROM analysis_batch WHERE root_id=? AND basis=? AND state IN ('PENDING','SUBMITTED')",(rid,basis)).fetchone()[0]
        semantic["stale_capabilities"]=c.execute("SELECT count(*) FROM capability WHERE root_id=? AND semantic_state='STALE'",(rid,)).fetchone()[0]
        semantic["coverage_reviewed"]=a["eligible_source_count"]-a["pending_review_count"]
        semantic["source_total"]=c.execute("SELECT count(*) FROM asset WHERE root_id=? AND status='present' AND kind='source'",(rid,)).fetchone()[0]
        semantic["catalog_total"]=c.execute("SELECT count(*) FROM asset WHERE root_id=? AND status='present'",(rid,)).fetchone()[0]
        semantic["catalog_confirmed_current"]=c.execute("SELECT count(DISTINCT a.id) FROM asset a JOIN asset_annotation x ON x.asset_id=a.id AND x.root_id=a.root_id AND x.sha256=a.sha256 WHERE a.root_id=? AND a.status='present' AND x.state='CONFIRMED'",(rid,)).fetchone()[0]
        semantic["linked_confirmed_current"]=c.execute("SELECT count(DISTINCT a.id) FROM asset a JOIN capability_asset l ON l.asset_id=a.id AND l.sha256=a.sha256 JOIN capability cap ON cap.id=l.capability_id AND cap.root_id=a.root_id WHERE a.root_id=? AND a.status='present' AND a.kind='source' AND cap.semantic_state='CONFIRMED'",(rid,)).fetchone()[0]
        gaps=any(semantic[k] for k in ("coverage_pending","functional_proposals","catalog_missing","catalog_proposals","open_batches","stale_capabilities"))
        result={"basis_revision":basis,"technical":{"graph_current":current,"graph_revision":head["revision"] if head else None,"inventory":inventory,"uncertain_assets":uncertain,"oversized_or_unhashed_sources":oversized,"unknown_graph_endpoints":detail.get("unknown_endpoints"),"graph_resolution":{k:detail.get(k) for k in ("resolver","original_missing_endpoint_occurrences","resolved_endpoint_occurrences","unresolved_edge_count","unresolved_distinct_endpoints","resolution_reasons")},"skipped_graph_sources":detail.get("skipped_sources"),"latest_job":None},"semantic":semantic,"next":{"functional_review":pending,"catalog_review":ann,"functional_candidates":[{k:x[k] for k in ("asset_id","path","sha256","reason","coverage","delta")} for x in a["items"]],"catalog_candidates":[{k:x[k] for k in ("asset_id","path","sha256","kind")} for x in t["items"]]},"state":"TECHNICAL_REFRESH_REQUIRED" if not current else "SEMANTIC_WORK_PENDING" if gaps else "INDEXED_SCOPE_REVIEWED_WITH_LIMITATIONS" if uncertain or oversized or detail.get("unknown_endpoints") or detail.get("skipped_sources") or not published else "INDEXED_SCOPE_REVIEWED","instructions":"Review existing proposals before re-reading source. Use analysis_plan/analysis_next and catalog_plan for bounded context; read only needed hash-bound ranges. Submit names, descriptions, tags and functional links; authorized review and coverage are separate. Audit again after work. Static links and semantic review are not runtime proof. No AI runs on the server."}
        from . import project_inventory
        manifest=project_inventory.manifest(s,rid,limit=1,include_usage=False)
        result["inventory_manifest"]={k:manifest[k] for k in ("record_count","gap_count","complete","status","evidence_summary")}
        result["technical"]["last_scan"]=(st.get("generation") or {}).get("scanned_at")
        result["technical"]["snapshot_only"]=True
        j=jobs.latest(c,rid)
        if j:
            result["technical"]["latest_job"]={k:j.get(k) for k in ("id","state","created_at","started_at","finished_at","queue_wait_ms","execution_ms","lease_generation","lease_expires_at","heartbeat_at","attempt","request_id","lease_state")}
            if j["state"] in {"QUEUED","RUNNING","UNCONFIRMED","FAILED","PARTIAL"}:
                result["state"]="TECHNICAL_JOB_"+j["state"]
        if result["state"]=="INDEXED_SCOPE_REVIEWED" and manifest["gap_count"]:
            result["state"]="INDEXED_SCOPE_REVIEWED_WITH_LIMITATIONS"
        result["next"]["open_batches"]=batches
        if j and j["state"] in {"QUEUED","RUNNING"}:
            action={"operation":"job_status","arguments":{"root_id":rid,"job_id":j["id"]},"required_role":"read"}
        elif j and j["state"] in {"FAILED","UNCONFIRMED","PARTIAL"}:
            action={"operation":"job_status","arguments":{"root_id":rid,"job_id":j["id"]},"required_role":"read","reason":"TECHNICAL_JOB_REQUIRES_INSPECTION"}
        elif not current:
            action={"operation":"work_prepare","arguments":{"root_id":rid},"required_role":"write"}
        elif pending:
            action={"operation":"analysis_list","arguments":{"root_id":rid},"required_role":"read","reason":"REVIEW_EXISTING_PROPOSALS"}
        elif ann:
            action={"operation":"catalog_pending","arguments":{"root_id":rid},"required_role":"read","reason":"REVIEW_EXISTING_ANNOTATIONS"}
        elif batches:
            action={"operation":"analysis_next" if batches[0]["state"]=="PENDING" else "analysis_list","arguments":{"root_id":rid,**({"max_files":max(1,len(batches[0]["assets"])),"batch_id":batches[0]["id"]} if batches[0]["state"]=="PENDING" else {})},"required_role":"write" if batches[0]["state"]=="PENDING" else "read","reason":"RESUME_EXISTING_BATCH"}
        elif a["pending_review_count"]:
            action={"operation":"analysis_plan","arguments":{"root_id":rid},"required_role":"read"}
        elif t["pending_count"]:
            action={"operation":"catalog_plan","arguments":{"root_id":rid},"required_role":"read"}
        else:action=None
        from . import deep_review,review_queue
        result["review_queue"]=review_queue.status(s,rid)
        deep=deep_review.report(c,rid,limit)
        result["deep_review"]=deep
        if not deep["all_complete"] and deep["files"]:
            if result["state"] in {"INDEXED_SCOPE_REVIEWED","INDEXED_SCOPE_REVIEWED_WITH_LIMITATIONS"}:result["state"]="SEMANTIC_WORK_PENDING"
            if not action or action["operation"]=="analysis_plan":
                if deep["units"]>deep["reviewed"]:
                    action={"operation":"review_queue_status","arguments":{"root_id":rid},"required_role":"read","reason":"DEEP_REVIEW_REQUIRED"}
                elif deep["by_file_state"].get("NOT_SCANNED"):
                    action={"operation":"work_prepare","arguments":{"root_id":rid},"required_role":"write","reason":"DEEP_REVIEW_REQUIRED"}
                else:
                    action={"operation":"work_audit","arguments":{"root_id":rid},"required_role":"read","reason":"DEEP_PARSER_GAPS"}
        from . import localized_metadata
        localization=localized_metadata.summary(s,rid,limit)
        result["localization"]=localization
        if localization["preferred_language_missing"] and not action:
            action={"operation":"metadata_list","arguments":{"root_id":rid,"locale":localization["preferred_language"]},"required_role":"read","reason":"TRANSLATION_REQUIRED"}
            if result["state"] in {"INDEXED_SCOPE_REVIEWED","INDEXED_SCOPE_REVIEWED_WITH_LIMITATIONS"}:result["state"]="LOCALIZATION_WORK_PENDING"
        result["next_action"]=action
        result["project_brain"]={"counts":{r[0]:r[1] for r in c.execute("SELECT state,count(*) FROM future_feature WHERE root_id=? GROUP BY state",(rid,))},"roadmap_operation":"feature_roadmap","search_operation":"feature_search","development_authorized_by_saved_idea":False}
        result["functional_coverage"]=t["coverage"]
        cov=result["functional_coverage"]
        if result["state"]=="INDEXED_SCOPE_REVIEWED" and (cov["gap_count"] or cov["open_batches"] or cov["pending_proposals"] or not cov["review"]["all_present_sources_reviewed"] or not cov["all_catalogued"]):
            result["state"]="SEMANTIC_WORK_PENDING"
        if result["next_action"] is None and cov["gaps"]:
            result["next_action"]={**cov["gaps"][0]["next_action"],"reason":cov["gaps"][0]["reason"]}
        result["recovery"]=st["recovery"]
        if own_transaction:c.commit()
        return result
    except BaseException:
        if own_transaction:c.rollback()
        raise

def prepare(s,rid,limit=4,request_key=None,defer=False,job_id=None):
    if not isinstance(limit,int) or not 1<=limit<=8:raise ValueError("limit must be 1..8")
    j=jobs.refresh(s,rid,defer=defer,job_id=job_id,request_key=request_key)
    result={"job_id":j["id"],"job_state":j["state"],"audit":None}
    if j["state"] in {"COMPLETE","PARTIAL"}:
        result["local_work"]={k:j["result"].get(k) for k in ("revision","counts","observed","hash_stats","dependency_stats","recovery","graph","semantic_delta","feature_reconciliation")}
        result["audit"]=audit(s,rid,limit)
        result["job_matches_audit_revision"]=j["result"].get("revision")==result["audit"]["basis_revision"]
    elif j["state"]=="FAILED":result["error"]=j["result"].get("error")
    return result
