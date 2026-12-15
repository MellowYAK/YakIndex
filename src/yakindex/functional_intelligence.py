"""Read-only functional coverage from the canonical indexed snapshot.

No model execution, source reads, new database or runtime certification.
"""
from collections import Counter
import json
from . import semantics, ledger

SOURCE_LIMIT=2_000_000

def report(s,rid,limit=8):
    s.root(rid)
    basis=semantics.revision(s,rid)
    c=s.conn
    limit=min(100,max(1,int(limit)))
    inventory=Counter()
    catalog=Counter()
    source=Counter()
    coverage=Counter()
    gaps=[]
    gap_count=0
    def gap(reason,asset,operation,role):
        nonlocal gap_count
        gap_count+=1
        if len(gaps)<limit:
            gaps.append({"reason":reason,"asset_id":asset["id"],"path":asset["path"],
                         "sha256":asset["sha256"],"priority":"P1" if reason in {"SOURCE_NOT_PRESENT","HASH_NOT_AVAILABLE","SOURCE_STALE"} else "P2","blocker":reason,"next_action":{"operation":operation,"required_role":role}})
    reviews=semantics.coverage_current(s,rid)
    linked={(r[0],r[1]) for r in c.execute(
        "SELECT l.asset_id,l.sha256 FROM capability_asset l JOIN capability k ON k.id=l.capability_id WHERE k.root_id=? AND k.semantic_state='CONFIRMED'",(rid,))}
    annotations={}
    for r in c.execute("SELECT asset_id,sha256,state FROM asset_annotation WHERE root_id=? AND state IN ('CONFIRMED','PROPOSED')",(rid,)):
        annotations.setdefault(r["asset_id"],set()).add((r["sha256"],r["state"]))
    for a in c.execute("SELECT * FROM asset WHERE root_id=? ORDER BY path",(rid,)):
        status=a["status"]
        inventory[status]+=1
        if status!="present":
            if a["kind"]=="source" and status not in {"deleted","excluded_aggregate"}:
                source["not_present"]+=1
                gap("SOURCE_NOT_PRESENT",a,"project_status","read")
            continue
        catalog["present"]+=1
        key=(a["id"],a["sha256"])
        states=annotations.get(a["id"],set())
        if not a["sha256"]:
            catalog["unhashed"]+=1
            gap("HASH_NOT_AVAILABLE",a,"work_prepare","write")
        elif (a["sha256"],"CONFIRMED") in states:
            catalog["confirmed_current"]+=1
        elif (a["sha256"],"PROPOSED") in states:
            catalog["proposed_current"]+=1
            gap("CATALOG_REVIEW_PENDING",a,"catalog_pending","review")
        elif any(x[1]=="CONFIRMED" for x in states):
            catalog["stale"]+=1
            gap("CATALOG_STALE",a,"catalog_plan","read")
        else:
            catalog["missing"]+=1
            gap("CATALOG_MISSING",a,"catalog_plan","read")
        if a["kind"]!="source":continue
        source["present"]+=1
        if key in linked:source["linked_confirmed_current"]+=1
        if not a["sha256"] or a["size"] is None:
            source["unhashed"]+=1
            continue
        if a["size"]>SOURCE_LIMIT:
            source["oversized"]+=1
            gap("SOURCE_REVIEW_SIZE_LIMIT",a,"project_status","read")
            continue
        source["eligible"]+=1
        review=reviews.get(key)
        state=review["state"] if review else "NOT_REVIEWED"
        # A once-approved review whose current confirmed links no longer
        # support its conclusion is not counted as completed.
        if state=="COMPLETE" and key not in linked:state="STALE"
        if state=="NO_CAPABILITY" and key in linked:state="STALE"
        coverage[state]+=1
        if state not in {"COMPLETE","NO_CAPABILITY"}:
            gap("SOURCE_"+state,a,"analysis_plan","read")
    pending_batches=c.execute("SELECT count(*) FROM analysis_batch WHERE root_id=? AND state IN ('PENDING','SUBMITTED')",(rid,)).fetchone()[0]
    pending_proposals=c.execute("SELECT count(*) FROM proposal WHERE root_id=? AND state='PROPOSED'",(rid,)).fetchone()[0]
    caps=Counter(r["semantic_state"] for r in c.execute(
        "SELECT semantic_state FROM capability WHERE root_id=?",(rid,)))
    evidence=Counter()
    for row in c.execute("SELECT v.id FROM capability_version v JOIN capability k ON k.id=v.capability_id WHERE k.root_id=? AND v.rowid=(SELECT max(w.rowid) FROM capability_version w WHERE w.capability_id=k.id)",(rid,)):
        evidence[ledger._state(c,row["id"])["verification"]]+=1
    observed=sum(v for k,v in inventory.items() if k!="deleted")
    for k in ("present","confirmed_current","proposed_current","stale","missing","unhashed"):catalog[k]+=0
    for k in ("present","eligible","unhashed","oversized","not_present","linked_confirmed_current"):source[k]+=0
    for k in ("COMPLETE","NO_CAPABILITY","PARTIAL","STALE","NOT_REVIEWED"):coverage[k]+=0
    reviewed=coverage["COMPLETE"]+coverage["NO_CAPABILITY"]
    from . import deep_review
    deep=deep_review.report(c,rid,limit)
    return {"deep_review":deep,"basis_revision":basis,"inventory":{"observed_records":observed,"by_status":dict(inventory),
              "historically_deleted":inventory["deleted"],"excluded_aggregate_is_not_file_count":True},
            "catalog":{"denominator":catalog["present"],"counts":dict(catalog)},
            "source":{"denominator_present":source["present"],"counts":dict(source)},
            "review":{"denominator_eligible":source["eligible"],"reviewed":reviewed,"counts":dict(coverage),
                      "all_present_sources_reviewed":bool(basis and source["present"]==reviewed and not source["not_present"])},
            "capabilities":dict(caps),"latest_version_verification":dict(evidence),
            "capabilities_without_version":max(0,sum(caps.values())-sum(evidence.values())),
            "gap_count":gap_count,"gaps":gaps,"all_catalogued":bool(basis and catalog["present"]==catalog["confirmed_current"]),"source_inventory_complete":not any(v for k,v in inventory.items() if k not in {"present","deleted","excluded_aggregate"}) ,"truncated":gap_count>len(gaps),
            "open_batches":pending_batches,"pending_proposals":pending_proposals,"runtime_evidence_gaps":sum(v for k,v in evidence.items() if k!="VERIFIED")+max(0,sum(caps.values())-sum(evidence.values())),"runtime_coverage":"NOT_INFERRED_FROM_SOURCE"}

def asset_context(s,rid,aid,limit=20):
    s.root(rid)
    c=s.conn;limit=min(100,max(1,int(limit)))
    a=c.execute("SELECT id,path,sha256,status FROM asset WHERE root_id=? AND id=?",(rid,aid)).fetchone()
    if not a:raise ValueError("Asset outside scope")
    caps=[dict(r) for r in c.execute(
        """SELECT k.id,k.name,k.behavior,k.expected,k.semantic_state,co.name AS component,l.purpose,l.evidence,l.sha256 AS mapped_hash
        FROM capability_asset l JOIN capability k ON k.id=l.capability_id
        JOIN component co ON co.id=k.component_id
        WHERE k.root_id=? AND l.asset_id=? ORDER BY k.name LIMIT ?""",(rid,aid,limit))]
    for cap in caps:
        cap["freshness"]="CURRENT" if a["status"]=="present" and cap["mapped_hash"]==a["sha256"] and cap["semantic_state"]=="CONFIRMED" else "REVIEW_REQUIRED"
    symbols=[dict(r) for r in c.execute(
        "SELECT id,label,source_file FROM graph_node WHERE root_id=? AND asset_id=? ORDER BY id LIMIT ?",(rid,aid,limit))]
    ideas=[dict(r) for r in c.execute(
        """SELECT DISTINCT f.id,f.number,f.title,f.state,l.requirement_id,l.kind,l.sha256
        FROM future_feature f JOIN future_feature_link l ON l.feature_id=f.id
        WHERE f.root_id=? AND ((l.kind='ASSET' AND l.target_id=?) OR
        (l.kind='CAPABILITY' AND l.target_id IN (SELECT capability_id FROM capability_asset WHERE asset_id=?)))
        ORDER BY f.number LIMIT ?""",(rid,aid,aid,limit))]
    from .semantic_delta import context
    dependencies=[]
    for row in c.execute("SELECT id,name,kind,payload,state FROM project_record WHERE root_id=?",(rid,)):
        record=json.loads(row["payload"]);ann=record.get("annotation") or {}
        if aid in ann.get("asset_ids",[]) or any(o.get("path")==a["path"] for o in record.get("observations",[]) if isinstance(o,dict)) or set(ann.get("capability_ids",[]))&{k["id"] for k in caps}:
            dependencies.append({"id":row["id"],"name":row["name"],"kind":row["kind"],"state":row["state"],"provenance":"RECORDED_OR_MANIFEST_REFERENCE"})
            if len(dependencies)>=limit:break
    return {"dependencies":dependencies,"asset_id":aid,"basis_revision":semantics.revision(s,rid),"capabilities":caps,
            "delta":context(c,rid,aid,a["sha256"],a["path"]),
            "source_anchor":{"asset_id":aid,"path":a["path"],"sha256":a["sha256"]},
            "symbols":symbols,"related_features":ideas,"symbol_scope":"FILE_CONTEXT_NOT_PROVEN_IMPLEMENTATION",
            "limit_per_collection":limit}


def capability_context(s,rid,cid,limit=20):
    cap=semantics.capability(s,rid,cid)
    c=s.conn;limit=min(100,max(1,int(limit)))
    anchors=[]
    for link in cap["links"][:limit]:
        a=c.execute("SELECT id,path,sha256,status FROM asset WHERE root_id=? AND id=?",(rid,link["asset_id"])).fetchone()
        if a:
            evidence=link.get("evidence")
            if isinstance(evidence,str):evidence=json.loads(evidence)
            anchors.append({"asset_id":a["id"],"path":a["path"],"sha256":link["sha256"],"current_sha256":a["sha256"],"purpose":link["purpose"],"anchor":evidence,"freshness":"CURRENT" if a["status"]=="present" and a["sha256"]==link["sha256"] and cap["semantic_state"]=="CONFIRMED" else "REVIEW_REQUIRED"})
    ideas=[dict(r) for r in c.execute("""SELECT DISTINCT f.id,f.number,f.title,f.state,l.requirement_id FROM future_feature f JOIN future_feature_link l ON l.feature_id=f.id WHERE f.root_id=? AND l.kind='CAPABILITY' AND l.target_id=? ORDER BY f.number LIMIT ?""",(rid,cid,limit))]
    children=[dict(r) for r in c.execute("SELECT id,name,semantic_state FROM capability WHERE root_id=? AND parent_id=? ORDER BY name LIMIT ?",(rid,cid,limit))]
    versions=[dict(r) for r in c.execute("SELECT id,human_version,basis,created_at FROM capability_version WHERE capability_id=? ORDER BY rowid",(cid,))]
    first=versions[0] if versions else None
    from .functional_profiles import capability as profile
    pr=profile(c,rid,cid)
    dependencies=[]
    for k in ("dependency_ids","service_ids"):
        for ident in pr.get(k) or []:
            row=c.execute("SELECT id,kind,name,state FROM project_record WHERE root_id=? AND id=?",(rid,ident)).fetchone()
            dependencies.append(dict(row) if row else {"id":ident,"state":"UNKNOWN"})
    return {"profile":pr,"dependencies":dependencies,"first_recorded_version":first,"introduced_version":None,"capability_id":cid,"basis_revision":semantics.revision(s,rid),"anchors":anchors,"children":children,"related_features":ideas,"runtime_verification":"NOT_INFERRED_FROM_SOURCE","truncated":len(cap["links"])>limit}
