"""Read-only functional coverage from the canonical indexed snapshot.

No model execution, source reads, new database or runtime certification.
"""
from collections import Counter
from . import semantics, ledger

SOURCE_LIMIT=2_000_000

def report(s,rid,limit=8):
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
                         "sha256":asset["sha256"],"next_action":{"operation":operation,"required_role":role}})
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
    caps=Counter(r["semantic_state"] for r in c.execute(
        "SELECT semantic_state FROM capability WHERE root_id=?",(rid,)))
    evidence=Counter()
    for row in c.execute("SELECT v.id FROM capability_version v JOIN capability k ON k.id=v.capability_id WHERE k.root_id=? AND v.rowid=(SELECT max(w.rowid) FROM capability_version w WHERE w.capability_id=k.id)",(rid,)):
        evidence[ledger._state(c,row["id"])["verification"]]+=1
    observed=sum(v for k,v in inventory.items() if k!="deleted")
    reviewed=coverage["COMPLETE"]+coverage["NO_CAPABILITY"]
    return {"basis_revision":basis,"inventory":{"observed_records":observed,"by_status":dict(inventory),
              "historically_deleted":inventory["deleted"],"excluded_aggregate_is_not_file_count":True},
            "catalog":{"denominator":catalog["present"],"counts":dict(catalog)},
            "source":{"denominator_present":source["present"],"counts":dict(source)},
            "review":{"denominator_eligible":source["eligible"],"reviewed":reviewed,"counts":dict(coverage),
                      "all_present_sources_reviewed":bool(basis and source["present"]==reviewed and not source["not_present"])},
            "capabilities":dict(caps),"latest_version_verification":dict(evidence),
            "capabilities_without_version":max(0,sum(caps.values())-sum(evidence.values())),
            "gap_count":gap_count,"gaps":gaps,"truncated":gap_count>len(gaps),
            "runtime_coverage":"NOT_INFERRED_FROM_SOURCE"}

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
    return {"asset_id":aid,"basis_revision":semantics.revision(s,rid),"capabilities":caps,
            "symbols":symbols,"related_features":ideas,"symbol_scope":"FILE_CONTEXT_NOT_PROVEN_IMPLEMENTATION",
            "limit_per_collection":limit}
