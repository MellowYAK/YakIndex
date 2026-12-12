"""Versioned, bounded access facade for CLI, API and MCP."""
from .service import Service
from . import semantics,graph,jobs,ledger
from .workspace import uid

READ={"projects_list","project_status","files_list","file_read","search","graph_query","impact","capabilities_list","capability_get","analysis_list","export","job_status","version_history"}
WRITE={"analysis_next","analysis_submit","evidence_record"}
REVIEW={"analysis_review","index_refresh","job_cancel","version_record","defect_record","repair_record"}
class Access:
    def __init__(self,db,roots,role="read"):
        if role not in {"read","write","review","owner"}:raise ValueError("Invalid role")
        self.db=db;self.roots=frozenset(roots);self.role=role
    def call(self,op,rid=None,**args):
        svc=Service(self.db)
        req=uid()
        try:
            if op not in READ and not (op in WRITE and self.role in {"write","review","owner"}) and not (op in REVIEW and self.role in {"review","owner"}):
                raise ValueError("Operation outside granted role")
            if op=="projects_list":
                result=[r for r in svc.roots() if r["id"] in self.roots or self.role=="owner"]
                basis=None;project=None
            else:
                if not rid or (rid not in self.roots and self.role!="owner"):raise ValueError("Root outside granted scope")
                project=svc.root(rid)["project_id"];basis=semantics.revision(svc,rid)
                if op=="project_status":
                    result={**svc.status(rid),"graph":graph.status(svc.conn,rid),"semantic":dict(svc.conn.execute("SELECT semantic_state,count(*) FROM capability WHERE root_id=? GROUP BY semantic_state",(rid,)).fetchall())}
                elif op=="files_list":
                    offset=max(0,int(args.get("offset",0)));limit=min(200,max(1,int(args.get("limit",50))))
                    rows=svc.assets(rid);result={"items":rows[offset:offset+limit],"next_cursor":offset+limit if offset+limit<len(rows) else None}
                elif op=="file_read":
                    result=svc.file_read(rid,args["asset_id"],args.get("start",1),args.get("end",100))
                    if args.get("expected_hash")!=result["sha256"]:raise ValueError("Expected hash does not match source")
                elif op=="search":result=graph.search(svc.conn,rid,args["query"],args.get("limit",50))
                elif op=="impact":result=graph.impact(svc.conn,rid,args["node_id"],args.get("depth",3))
                elif op=="graph_query":
                    node=args.get("node_id");limit=min(200,max(1,int(args.get("limit",50))))
                    if node:
                        edges=[dict(x) for x in svc.conn.execute("SELECT source,target,relation,data FROM graph_edge WHERE root_id=? AND (source=? OR target=?) LIMIT ?",(rid,node,node,limit))]
                        ids={node}|{e[k] for e in edges for k in ("source","target")}
                    else:
                        edges=[];ids={x[0] for x in svc.conn.execute("SELECT id FROM graph_node WHERE root_id=? ORDER BY id LIMIT ?",(rid,limit))}
                    import json
                    nodes=[json.loads(r[0]) for i in sorted(ids) if (r:=svc.conn.execute("SELECT data FROM graph_node WHERE root_id=? AND id=?",(rid,i)).fetchone())]
                    result={"nodes":nodes,"edges":[json.loads(e["data"]) for e in edges],"graph":graph.status(svc.conn,rid)}
                elif op=="analysis_next":result=semantics.next_batch(svc,rid,args.get("max_files",6),args.get("asset_ids"))
                elif op=="analysis_submit":result=semantics.submit(svc,rid,args["batch_id"],args["basis_revision"],args["proposal"],args.get("actor","external-client"))
                elif op=="analysis_review":result=semantics.review(svc,rid,args["proposal_id"],args["decision"],args.get("actor","authorized-reviewer"))
                elif op=="analysis_list":
                    import json
                    result={"batches":[dict(r) for r in svc.conn.execute("SELECT id,basis,state,created_at FROM analysis_batch WHERE root_id=? ORDER BY created_at DESC LIMIT 100",(rid,))],"proposals":[{**dict(r),"payload":json.loads(r["payload"])} for r in svc.conn.execute("SELECT * FROM proposal WHERE root_id=? ORDER BY created_at DESC LIMIT 100",(rid,))]}
                elif op=="capabilities_list":result=semantics.capabilities(svc,rid)
                elif op=="capability_get":
                    result=semantics.capability(svc,rid,args["capability_id"]);result["ledger"]=ledger.history(svc,rid,args["capability_id"])
                elif op=="version_history":result=ledger.history(svc,rid,args["capability_id"])
                elif op=="version_record":result=ledger.version_record(svc,rid,args["capability_id"],args["label"],args["changes"],args.get("limitations",""),args["expected_revision"],args.get("actor","authorized-reviewer"))
                elif op=="evidence_record":result=ledger.external_evidence(svc,rid,args["version_id"],args["check_name"],args["expected"],args["actual"],args.get("actor","external-client"))
                elif op=="defect_record":result=ledger.defect_record(svc,rid,args["version_id"],args["evidence_id"],args["symptom"],args.get("root_cause"))
                elif op=="repair_record":result=ledger.repair_record(svc,rid,args["defect_id"],args["version_id"],args["evidence_id"])
                elif op=="index_refresh":result=jobs.refresh(svc,rid,args.get("defer",False),args.get("job_id"));basis=semantics.revision(svc,rid)
                elif op=="job_status":result=jobs.status(svc,rid,args["job_id"])
                elif op=="job_cancel":result=jobs.cancel(svc,rid,args["job_id"])
                elif op=="export":
                    import json,hashlib
                    data={"schema_version":"1.0","root_id":rid,"basis_revision":basis,"assets":svc.assets(rid),"capabilities":semantics.capabilities(svc,rid)}
                    result={"snapshot":data,"sha256":hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()}
                else:raise ValueError("Unsupported operation")
            return {"schema_version":"1.0","project_id":project,"request_id":req,"basis_revision":basis,"status":"ok","data":result,"evidence_refs":[],"next_cursor":result.get("next_cursor") if isinstance(result,dict) else None,"warnings":[],"errors":[]}
        except (ValueError,KeyError,OSError,UnicodeError) as exc:
            return {"schema_version":"1.0","project_id":None,"request_id":req,"basis_revision":None,"status":"error","data":None,"evidence_refs":[],"next_cursor":None,"warnings":[],"errors":[str(exc)]}
        finally:svc.close()
