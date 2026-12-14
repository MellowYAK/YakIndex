"""Read-only dependency hints for a restore plan.

Historical bytes and current static edges are different evidence classes.
Never treat absent edges, missing mappings or a matching hash as verified
runtime dependencies.
"""
def related_capabilities(c,rid,path):
    return [r[0] for r in c.execute("""
        SELECT v.capability_id FROM source_checkpoint p
          JOIN capability_version v ON v.id=p.version_id
          JOIN checkpoint_file f ON f.checkpoint_id=p.id
         WHERE p.root_id=? AND f.path=?
        UNION
        SELECT k.id FROM capability k JOIN capability_asset l ON l.capability_id=k.id
          JOIN asset a ON a.id=l.asset_id AND a.root_id=k.root_id
         WHERE k.root_id=? AND a.path=? ORDER BY 1
        """,(rid,path,rid,path))]

def preview(s,rid,checkpoint,files,limit=200):
    c=s.conn
    from . import graph
    current=graph.status(c,rid)
    head=current["head"];last=current["last_attempt"]
    selected={f["path"]:f for f in files}
    historical=None
    if checkpoint["version_id"]:
        v=c.execute("SELECT basis FROM capability_version WHERE id=?",(checkpoint["version_id"],)).fetchone()
        if v:
            row=c.execute("""SELECT r.checkpoint_id FROM source_revision r
                       JOIN source_checkpoint p ON p.id=r.checkpoint_id
                      WHERE r.root_id=? AND r.revision=? AND p.kind='AUTO_PROJECT'
                      ORDER BY p.rowid DESC LIMIT 1""",(rid,v["basis"])).fetchone()
            if row:historical=row[0]
    elif checkpoint["kind"]=="AUTO_PROJECT":historical=checkpoint["id"]
    historical_files={}
    if historical:
        historical_files={r["path"]:r["sha256"] for r in c.execute("SELECT path,sha256 FROM checkpoint_file WHERE checkpoint_id=?",(historical,))}
    # Query only current edges and mark unresolved endpoints. Bounded output
    # does not imply bounded historical restore or complete dependency mapping.
    hints=[];seen=set();truncated=False
    if head and checkpoint["kind"]!="AUTO_PROJECT":
        query="""SELECT DISTINCT n.source_file AS source_path,e.relation,
                  other.source_file AS other_path,other.id AS other_id,e.target AS endpoint
                  FROM graph_node n JOIN graph_edge e ON e.root_id=n.root_id AND e.source=n.id
                  LEFT JOIN graph_node other ON other.root_id=e.root_id AND other.id=e.target
                  WHERE n.root_id=? AND n.source_file=?
                  ORDER BY other_path,e.relation,e.target LIMIT ?"""
        reverse="""SELECT DISTINCT n.source_file AS source_path,e.relation,
                  other.source_file AS other_path,other.id AS other_id,e.source AS endpoint
                  FROM graph_node n JOIN graph_edge e ON e.root_id=n.root_id AND e.target=n.id
                  LEFT JOIN graph_node other ON other.root_id=e.root_id AND other.id=e.source
                  WHERE n.root_id=? AND n.source_file=?
                  ORDER BY other_path,e.relation,e.source LIMIT ?"""
        if len(selected)>limit:truncated=True
        for path in sorted(selected)[:limit]:
            if len(hints)>=limit:truncated=True;break
            for direction,sql in (("OUTGOING",query),("INCOMING",reverse)):
                for row in c.execute(sql,(rid,path,limit+1)):
                    other=row["other_path"]
                    if other==path:continue
                    ident=(path,direction,row["relation"],other or row["endpoint"])
                    if ident in seen:continue
                    seen.add(ident)
                    if len(hints)>=limit:truncated=True;break
                    hints.append({"path":path,"direction":direction,"relation":row["relation"],
                       "related_path":other,"unresolved_endpoint":None if other else row["endpoint"],
                       "selected":other in selected,"historical_sha256":historical_files.get(other),
                       "source_matches_checkpoint":selected[path]["current_sha256"]==selected[path]["target_sha256"]})
    return {"state":"STATIC_HINTS_ONLY" if head else "GRAPH_UNAVAILABLE",
            "graph_revision":head["revision"] if head else None,
            "graph_stale":bool(last and last["state"]=="stale"),
            "historical_project_checkpoint":historical,
            "historical_dependencies_verified":False,
            "unmapped_paths":[f["path"] for f in files if not f["related_capabilities"]],
            "shared_paths":[f["path"] for f in files if len(f["related_capabilities"])>1],
            "hints":hints,"truncated":truncated,
            "runtime_reverification_required":True}
