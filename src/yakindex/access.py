"""Versioned, bounded access facade for CLI, API and MCP."""
from .service import Service
from . import semantics,graph,jobs,ledger,catalog,recovery
from .workspace import uid

DEFAULT_MCP_ROLE="write"

READ={"semantic_facts","symbol_relocations","language_coverage","knowledge_import_history","review_impact_list","review_queue_status","review_unit_prior","metadata_get","metadata_list","graph_resolution_list","review_units_list","feature_import_preview","project_overview","restore_inspect","workflows_list","evidence_search","feature_image_read","feature_handoff","activity","analysis_list","analysis_plan","asset_history","capabilities_list","capability_get","catalog_get","catalog_pending","catalog_plan","catalog_search","checkpoint_compare","checkpoints_list","export","feature_get","feature_history","feature_list","feature_reconcile","feature_roadmap","feature_search","feature_status","feature_suggest","file_events","file_read","files_list","graph_query","impact","installation_manifest","inventory_history","inventory_list","job_list","job_status","project_status","projects_list","request_audit","restore_events","search","transient_list","version_history","work_audit"}
WRITE={"feature_image_put","feature_import","analysis_next","analysis_submit","catalog_submit","evidence_record","feature_create","feature_link","feature_update","index_refresh","inventory_put","work_prepare"}
REVIEW={"review_queue_claim","review_queue_resume","review_queue_release","metadata_put","review_units_submit","work_finalize","analysis_batch_close","analysis_review","catalog_review","checkpoint_create","checkpoint_pin","checkpoint_restore","coverage_record","defect_record","feature_merge","job_cancel","repair_record","version_record"}
OWNER={"knowledge_merge_browse","knowledge_merge_preview","knowledge_merge_apply","root_rebind","backup_knowledge_materialize","restore_reconcile","release_evidence_build","release_evidence_installed","customer_acceptance","retention_preview","retention_collect","backup_export","backup_verify","backup_materialize","checkpoint_materialize"}
class Access:
    def __init__(self,db,roots,role="read",channel="local"):
        if role not in {"read","write","review","owner"}:raise ValueError("Invalid role")
        self.db=db;self.roots=frozenset(roots);self.role=role;self.channel=channel if channel in {"local","api","mcp","stdio","cli"} else "local"
    def call(self,op,rid=None,**args):
        from . import request_audit as audit
        # Unknown and out-of-scope inputs are never persisted as arbitrary text.
        known=op if op in READ|WRITE|REVIEW|OWNER else "unknown"
        scoped=None
        if isinstance(rid,str) and audit.identifier(rid) and (rid in self.roots or self.role=="owner"):
            from .storage import connect
            c=connect(self.db)
            try:
                if c.execute("SELECT 1 FROM root WHERE id=?",(rid,)).fetchone():scoped=rid
            finally:c.close()
        ident,start=audit.begin(self.db,known,scoped,self.role,self.channel)
        failed=False
        context=audit.current_request.set(ident)
        byte_context=audit.source_read_bytes.set(0)
        try:result=self._call(op,rid,**args)
        except Exception:
            failed=True
            result={"schema_version":"1.0","project_id":None,"basis_revision":None,"status":"error","data":None,"evidence_refs":[],"next_cursor":None,"warnings":[],"errors":["INTERNAL_ERROR"]}
        finally:
            read_bytes=audit.source_read_bytes.get()
            audit.source_read_bytes.reset(byte_context)
            audit.current_request.reset(context)
        result["request_id"]=ident
        result["error_code"]="INTERNAL_ERROR" if failed else audit.code_for(result)
        try:audit.finish(self.db,ident,start,result,failed,read_bytes)
        except Exception:
            # Preserve the STARTED row and report incomplete audit; never replay a mutation.
            result.setdefault("warnings",[]).append("AUDIT_COMPLETION_UNCONFIRMED")
        return result
    def _call(self,op,rid=None,**args):
        if op in OWNER:
            req=uid();svc=None
            try:
                if self.role!="owner":raise ValueError("OWNER_LOCAL_OPERATION_REQUIRED")
                svc=Service(self.db)
                from . import retention,backup
                if op=="root_rebind":
                    if self.channel not in {"cli","local"}:raise ValueError("OWNER_LOCAL_OPERATION_REQUIRED")
                    from .root_locations import rebind
                    data=rebind(svc,rid,args["expected_path"],args["destination"],args.get("displaced_root_id"),args.get("archive_path"))
                elif op in {"knowledge_merge_browse","knowledge_merge_preview","knowledge_merge_apply"}:
                    from . import knowledge_merge as km
                    if op=="knowledge_merge_browse":data=km.browse(args["path"],args.get("source_root_id"),args.get("kind","FEATURE"),args.get("limit",100),args.get("offset",0))
                    elif op=="knowledge_merge_preview":data=km.preview(svc,rid,args["path"],args["source_root_id"],args["items"])
                    else:data=km.apply(svc,rid,args["path"],args["source_root_id"],args["items"],args["confirmation"])
                elif op=="backup_knowledge_materialize":
                    if self.channel not in {"cli","local"}:raise ValueError("OWNER_LOCAL_OPERATION_REQUIRED")
                    data=backup.materialize_knowledge(args["path"],args["destination"],svc.db)
                elif op=="restore_reconcile":
                    if self.channel not in {"cli","local"}:raise ValueError("OWNER_LOCAL_OPERATION_REQUIRED")
                    data=recovery.reconcile_restore(svc,rid,args["restore_id"],args["confirmation"])
                elif op in {"release_evidence_build","release_evidence_installed"}:
                    if self.channel not in {"cli","local"}:raise ValueError("OWNER_LOCAL_OPERATION_REQUIRED")
                    from . import release_evidence
                    if op=="release_evidence_build":data=release_evidence.build(svc,rid,args["version_id"],args["bundle"])
                    else:data=release_evidence.installed(svc,rid,args["version_id"],args["folder"],args.get("active",False))
                elif op=="customer_acceptance":
                    if self.channel not in {"cli","local"}:raise ValueError("OWNER_LOCAL_OPERATION_REQUIRED")
                    data=ledger.acceptance_record(svc,rid,args["version_id"],args["decision"],args["note"])
                elif op=="retention_preview":data=retention.preview(svc)
                elif op=="retention_collect":data=retention.collect(svc,args["confirmation"])
                elif op=="backup_export":data=backup.export(svc,args.get("profile","OWNER_LOCAL"))
                elif op=="backup_verify":data=backup.verify(args["path"])
                elif op=="backup_materialize":data=backup.materialize(args["path"],args["root_id"],args["checkpoint_id"],args["destination"])
                else:
                    from .materialize import materialize
                    data=materialize(svc.conn,rid,args["checkpoint_id"],args["destination"])
                return {"schema_version":"1.0","project_id":None,"request_id":req,"basis_revision":None,"status":"ok","data":data,"evidence_refs":[],"next_cursor":None,"warnings":[],"errors":[]}
            except (ValueError,OSError,KeyError,TypeError) as exc:
                return {"schema_version":"1.0","project_id":None,"request_id":req,"basis_revision":None,"status":"error","data":None,"evidence_refs":[],"next_cursor":None,"warnings":[],"errors":[str(exc)]}
            finally:
                if svc:svc.close()
        if op=="activity":
            from .activity import snapshot
            req=uid()
            try:
                if not rid or (rid not in self.roots and self.role!="owner"):raise ValueError("Root outside granted scope")
                data=snapshot(self.db,rid)
                return {"schema_version":"1.0","project_id":data["projects"][0].get("project_id") if data["projects"] else None,"request_id":req,"basis_revision":(data["projects"][0].get("generation") or {}).get("revision") if data["projects"] else None,"status":"ok","data":data,"evidence_refs":[],"next_cursor":None,"warnings":[],"errors":[]}
            except (ValueError,OSError,KeyError) as exc:return {"schema_version":"1.0","project_id":None,"request_id":req,"basis_revision":None,"status":"error","data":None,"evidence_refs":[],"next_cursor":None,"warnings":[],"errors":[str(exc)]}
        svc=Service(self.db)
        req=uid()
        try:
            if op not in READ and not (op in WRITE and self.role in {"write","review","owner"}) and not (op in REVIEW and self.role in {"review","owner"}):
                required="review" if op in REVIEW else "write" if op in WRITE else "unsupported"
                raise ValueError(f"Operation outside granted role: {op}; current={self.role}; required={required}")
            if op=="projects_list":
                result=[r for r in svc.roots() if r["id"] in self.roots or self.role=="owner"]
                basis=None;project=None
            else:
                if not rid or (rid not in self.roots and self.role!="owner"):raise ValueError("Root outside granted scope")
                project=svc.root(rid)["project_id"];basis=semantics.revision(svc,rid)
                if op.startswith("feature_"):
                    from . import future_features as f
                    fid=args.get("feature_id");limit=args.get("limit",50);offset=args.get("offset",0)
                    actor=args.get("actor","authorized-"+self.role)
                    if op=="feature_create":result=f.create(svc,rid,args["original"],args.get("title"),args.get("source","USER"),args.get("source_ref",""),args.get("priority","UNSPECIFIED"),args.get("allow_duplicate",False),actor)
                    elif op=="feature_image_put":
                        from .feature_images import put
                        result=put(svc,rid,fid,args["name"],args["mime"],args["content"],args["expected_revision"],actor)
                    elif op=="feature_image_read":
                        from .feature_images import read
                        result=read(svc,rid,fid,args["image_id"])
                    elif op=="feature_import":result=f.import_ideas(svc,rid,args["items"],args.get("source_ref",""),actor,args.get("preview_hash"))
                    elif op=="feature_import_preview":result=f.import_preview(svc,rid,args["items"],args.get("source_ref",""))
                    elif op=="feature_handoff":
                        if args.get("view")=="project":
                            from . import handoff_context as h
                            result=h.snapshot(svc,rid,self.role,args.get("limit",20),args.get("offset",0),args.get("section"),args.get("expanded",False),args.get("expected_revision"),args.get("expected_token"),args.get("known_sections"),args.get("summary_only",False))
                            if args.get("format","json")=="markdown":
                                result={"format":"markdown","basis_revision":result["basis_revision"],"basis_token":result["basis_token"],"section_tokens":result["section_tokens"],"changed_sections":result["changed_sections"],"unchanged_sections":result["unchanged_sections"],"context_mode":result["context_mode"],"sections":{k:{"next_cursor":v["next_cursor"]} for k,v in result["sections"].items()},"text":h.markdown(result)}
                            elif args.get("format","json")=="both":
                                result={"snapshot":result,"text":h.markdown(result)}
                            elif args.get("format","json")!="json":raise ValueError("Invalid handoff format")
                        else:result=f.handoff(svc,rid)
                    elif op=="feature_update":result=f.update(svc,rid,fid,args["changes"],args["expected_revision"],actor,self.role in {"review","owner"})
                    elif op=="feature_link":result=f.link(svc,rid,fid,args["kind"],args["target_id"],args["expected_revision"],args.get("requirement_id",""),args.get("sha256",""),args.get("note",""),actor)
                    elif op=="feature_merge":result=f.merge(svc,rid,args["source_id"],args["target_id"],args["source_revision"],args["target_revision"],args["reason"],actor)
                    elif op in {"feature_list","feature_search"}:result=f.listing(svc,rid,args.get("state"),args.get("query",""),limit,offset,args.get("category"))
                    elif op=="feature_get":result=f.get(svc,rid,fid)
                    elif op=="feature_status":result=f.status(svc,rid,fid)
                    elif op=="feature_history":result=f.history(svc,rid,fid,limit,offset)
                    elif op=="feature_reconcile":result=f.reconcile(svc,rid,fid,limit,offset)
                    elif op=="feature_roadmap":result=f.roadmap(svc,rid,limit,offset)
                    elif op=="feature_suggest":result=f.suggest(svc,rid,args.get("query",""),limit)
                    else:raise ValueError("FEATURE_UNKNOWN_OPERATION")
                elif op=="request_audit":
                    from .request_audit import listing
                    result=listing(svc,rid,args.get("limit",50),args.get("offset",0))
                elif op=="project_overview":
                    from . import overview
                    result=overview.snapshot(svc,rid,self.role)
                elif op=="project_status":
                    result={**svc.status(rid),"graph":graph.status(svc.conn,rid),"semantic":dict(svc.conn.execute("SELECT semantic_state,count(*) FROM capability WHERE root_id=? GROUP BY semantic_state",(rid,)).fetchall())}
                elif op in {"inventory_list","inventory_history","installation_manifest","inventory_put"}:
                    from . import project_inventory as inv
                    if op=="inventory_list":result=inv.rows(svc,rid,args.get("kind",""),args.get("query",""),args.get("limit",100),args.get("offset",0),args.get("include_removed",False))
                    elif op=="inventory_history":result=inv.history(svc,rid,args["record_id"],args.get("limit",50))
                    elif op=="inventory_put":result=inv.put(svc,rid,args["record"],args.get("expected_fingerprint"))
                    else:result=inv.manifest(svc,rid,args.get("limit",500),scope=args.get("scope"),target_os=args.get("target_os"),offset=args.get("offset",0))
                elif op=="files_list":
                    offset=max(0,int(args.get("offset",0)));limit=min(200,max(1,int(args.get("limit",50))))
                    query=str(args.get("query") or "").casefold()
                    kind=args.get("kind") or "all";state=args.get("state") or "all";lang=args.get("language") or "all"
                    directory=str(args.get("directory") or "").strip("/")
                    if "\\" in directory or any(x in {".",".."} for x in directory.split("/")):raise ValueError("Invalid directory")
                    rows=svc.assets(rid,include_deleted=state=="deleted")
                    rows=[r for r in rows if query in r["path"].casefold() and (kind=="all" or r["kind"]==kind) and (state=="all" or r["status"]==state) and (lang=="all" or (r["language"] or "Unknown").casefold()==lang.casefold())]
                    prefix=directory+"/" if directory else ""
                    rows=[r for r in rows if r["path"].startswith(prefix)]
                    folders={}
                    for r in rows:
                        suffix=r["path"][len(prefix):]
                        if "/" in suffix:
                            name=suffix.split("/",1)[0];folders[name]=folders.get(name,0)+1
                    if args.get("direct_only"):rows=[r for r in rows if "/" not in r["path"][len(prefix):]]
                    result={"items":rows[offset:offset+limit],"total":len(rows),"directories":[{"path":prefix+n,"count":v} for n,v in sorted(folders.items())],"next_cursor":offset+limit if offset+limit<len(rows) else None}
                elif op=="transient_list":
                    offset=max(0,int(args.get("offset",0)));limit=min(200,max(1,int(args.get("limit",50))))
                    query=str(args.get("query") or "").casefold()
                    rows=[dict(r) for r in svc.conn.execute("""WITH paths AS (SELECT path,observed_at,event_type FROM fs_event WHERE root_id=? AND path IS NOT NULL AND json_extract(detail,'$.directory')=0 UNION ALL SELECT dest_path,observed_at,event_type FROM fs_event WHERE root_id=? AND dest_path IS NOT NULL AND json_extract(detail,'$.directory')=0) SELECT p.path,min(p.observed_at) AS first_seen,max(p.observed_at) AS last_seen,count(*) AS event_count FROM paths p WHERE NOT EXISTS(SELECT 1 FROM asset_history h JOIN asset a ON a.id=h.asset_id WHERE a.root_id=? AND h.path=p.path) GROUP BY p.path ORDER BY p.path""",(rid,rid,rid)) if query in r["path"].casefold()]
                    rows=[{**r,"status":"event_only","sha256":None} for r in rows]
                    result={"items":rows[offset:offset+limit],"total":len(rows),"next_cursor":offset+limit if offset+limit<len(rows) else None}
                elif op=="file_events":
                    import json
                    after=max(0,int(args.get("after",0)));limit=min(200,max(1,int(args.get("limit",100))))
                    rows=[{**dict(r),"detail":json.loads(r["detail"])} for r in svc.conn.execute("SELECT * FROM fs_event WHERE root_id=? AND id>? ORDER BY id LIMIT ?",(rid,after,limit+1))]
                    result={"items":rows[:limit],"next_cursor":rows[limit-1]["id"] if len(rows)>limit else None,"coverage":"BEST_EFFORT_NATIVE_EVENTS; reconciliation supplies hashes"}
                elif op=="asset_history":
                    aid=args["asset_id"]
                    if not svc.conn.execute("SELECT 1 FROM asset WHERE id=? AND root_id=?",(aid,rid)).fetchone():raise ValueError("Asset outside granted root")
                    result=[dict(r) for r in svc.conn.execute("SELECT * FROM asset_history WHERE asset_id=? ORDER BY revision DESC LIMIT 200 OFFSET ?",(aid,max(0,int(args.get("offset",0)))))]
                elif op=="file_read":
                    result=svc.file_read(rid,args["asset_id"],args.get("start",1),args.get("end",100))
                    if args.get("expected_hash")!=result["sha256"]:raise ValueError("Expected hash does not match source")
                elif op=="search":result=graph.search(svc.conn,rid,args["query"],args.get("limit",50))
                elif op=="impact":result=graph.impact(svc.conn,rid,args["node_id"],args.get("depth",3))
                elif op=="graph_query":result=graph.explore(svc,rid,args.get("node_id"),args.get("limit",50),args.get("view","code"),args.get("depth",1),args.get("direction","both"),args.get("target_id"),args.get("relation",""),args.get("query",""))
                elif op=="coverage_record":result=semantics.coverage_record(svc,rid,args["asset_id"],args["sha256"],args["state"],args["note"],args.get("actor","authorized-reviewer"))
                elif op=="catalog_search":result=catalog.search(svc,rid,args.get("query",""),args.get("category",""),args.get("tag",""),args.get("include_stale",False),args.get("limit",20))
                elif op=="catalog_plan":result=catalog.plan(svc,rid,args.get("limit",8))
                elif op=="catalog_get":result=catalog.detail(svc,rid,args["asset_id"],args.get("limit",20))
                elif op=="catalog_pending":result=catalog.pending(svc,rid,args.get("limit",20))
                elif op=="catalog_submit":result=catalog.submit(svc,rid,args["basis_revision"],args["items"],args.get("actor","external-client"))
                elif op=="catalog_review":result=catalog.review(svc,rid,args["annotation_ids"],args["decision"],args.get("actor","authorized-reviewer"))
                elif op in {"metadata_get","metadata_list","metadata_put"}:
                    from . import localized_metadata as lm
                    from .preferences import language
                    if op=="metadata_get":result=lm.get(svc.conn,rid,args["target_kind"],args["target_id"],language(svc.db))
                    elif op=="metadata_list":result=lm.listing(svc,rid,args.get("target_kind"),args.get("locale"),args.get("pending",True),args.get("limit",50),args.get("offset",0))
                    else:result=lm.put(svc,rid,args["target_kind"],args["target_id"],args["expected_basis"],args["localized"],args.get("actor","authorized-reviewer"))
                elif op=="graph_resolution_list":
                    from . import graph_resolution
                    result=graph_resolution.listing(svc,rid,args.get("limit",100),args.get("offset",0),args.get("unresolved",True))
                elif op=="semantic_facts":
                    from . import semantic_facts
                    result=semantic_facts.listing(svc,rid,args["asset_id"],args["sha256"],args.get("limit",100),args.get("offset",0),args.get("kind"),args.get("start_line"),args.get("end_line"))
                elif op in {"symbol_relocations","language_coverage"}:
                    from . import symbol_relocation as sr
                    result=sr.coverage(svc,rid) if op=="language_coverage" else sr.listing(svc,rid,args.get("revision"),args.get("window",1),args.get("limit",100),args.get("offset",0))
                elif op=="knowledge_import_history":
                    from . import knowledge_merge as km
                    result=km.history(svc,rid,args.get("limit",100),args.get("offset",0),args.get("detail_id"))
                elif op=="review_impact_list":
                    from . import review_impact
                    result=review_impact.listing(svc,rid,args.get("limit",50),args.get("offset",0),history=args.get("history",False))
                elif op in {"review_queue_status","review_queue_claim","review_queue_resume","review_queue_release"}:
                    from . import review_queue as q
                    if op=="review_queue_status":result=q.status(svc,rid)
                    elif op=="review_queue_claim":result=q.claim(svc,rid,args.get("actor","authorized-reviewer"),args.get("limit",20),args.get("lease_seconds",600),args.get("kind"),args.get("asset_id"),args.get("max_source_lines",3000),args.get("claim_token"))
                    else:result=q.resume(svc,rid,args["batch_id"],args["lease_token"],op=="review_queue_release")
                elif op=="review_unit_prior":
                    from . import deep_review
                    result=deep_review.prior_reviews(svc,rid,args["unit_id"])
                elif op in {"review_units_list","review_units_submit","analysis_plan"}:
                    from . import deep_review as deep
                    if op=="review_units_list":result=deep.listing(svc,rid,args.get("asset_id"),args.get("pending",True),args.get("limit",50),args.get("offset",0),args.get("kind"),args.get("query"),args.get("locale"))
                    elif op=="review_units_submit":result=deep.submit(svc,rid,args["expected_revision"],args["items"],args.get("actor","authorized-reviewer"),args.get("batch_id"),args.get("lease_token"))
                    else:
                        result=semantics.analysis_plan(svc,rid,args.get("max_files",6),args.get("asset_ids"))
                        result["deep_review"]=deep.report(svc.conn,rid)
                        from .preferences import language
                        result["metadata_language_policy"]={"preferred_language":language(svc.db),"supported_languages":["en","he","ru"],"profile_field":"localized","required_fields":["title","description","tags","aliases"],"preserve_original":True}
                elif op=="analysis_next":result=semantics.next_batch(svc,rid,args.get("max_files",6),args.get("asset_ids"),args.get("batch_id"),args.get("claim_id"),args.get("lease_seconds"))
                elif op=="analysis_batch_close":result=semantics.batch_close(svc,rid,args["batch_id"],args["reason"],args.get("actor","authorized-reviewer"))
                elif op=="analysis_submit":result=semantics.submit(svc,rid,args["batch_id"],args["basis_revision"],args["proposal"],args.get("actor","external-client"),args.get("claim_id"),args.get("lease_generation"))
                elif op=="analysis_review":result=semantics.review(svc,rid,args["proposal_id"],args["decision"],args.get("actor","authorized-reviewer"))
                elif op=="analysis_list":
                    import json
                    result={"batches":[dict(r) for r in svc.conn.execute("SELECT id,basis,state,created_at,lease_generation,lease_expires_at,heartbeat_at,attempt,request_id FROM analysis_batch WHERE root_id=? ORDER BY created_at DESC LIMIT 100",(rid,))],"proposals":[{**dict(r),"payload":json.loads(r["payload"])} for r in svc.conn.execute("SELECT * FROM proposal WHERE root_id=? ORDER BY created_at DESC LIMIT 100",(rid,))]}
                elif op=="capabilities_list":result=semantics.capabilities(svc,rid)
                elif op=="capability_get":
                    result=semantics.capability(svc,rid,args["capability_id"]);result["ledger"]=ledger.history(svc,rid,args["capability_id"])
                    from .functional_intelligence import capability_context
                    result["functional_context"]=capability_context(svc,rid,args["capability_id"])
                elif op=="checkpoints_list":result=recovery.list_checkpoints(svc,rid,args.get("limit",100))
                elif op=="checkpoint_create":result=recovery.create(svc,rid,args["label"],args.get("asset_ids"),args.get("feature_id"),args.get("capability_id"))
                elif op=="checkpoint_pin":
                    from .retention import pin
                    result=pin(svc,rid,args["checkpoint_id"],args["pinned"])
                elif op=="checkpoint_compare":result=recovery.compare(svc,rid,args["checkpoint_id"],args.get("paths"))
                elif op=="checkpoint_restore":result=recovery.restore(svc,rid,args["checkpoint_id"],args["paths"],args["confirmation"])
                elif op=="restore_events":result=recovery.events(svc,rid)
                elif op=="restore_inspect":result=recovery.inspect_restore(svc,rid,args["restore_id"])
                elif op=="version_history":result=ledger.history(svc,rid,args["capability_id"])
                elif op=="version_record":result=ledger.version_record(svc,rid,args["capability_id"],args["label"],args["changes"],args.get("limitations",""),args["expected_revision"],args.get("actor","authorized-reviewer"))
                elif op=="evidence_record":
                    from .ledger_evidence import claim
                    result=claim(svc,rid,args["version_id"],args["check_name"],args["expected"],args["actual"],args.get("actor","external-client"),args.get("metadata"))
                elif op=="evidence_search":
                    from .ledger_evidence import search
                    result=search(svc,rid,args.get("query",""),args.get("version_id"),args.get("limit",50),args.get("offset",0))
                elif op=="defect_record":result=ledger.defect_record(svc,rid,args["version_id"],args["evidence_id"],args["symptom"],args.get("root_cause"))
                elif op=="repair_record":result=ledger.repair_record(svc,rid,args["defect_id"],args["version_id"],args["evidence_id"])
                elif op in {"work_audit","work_prepare","workflows_list","work_finalize"}:
                    from . import universal_workflow as w
                    if op=="work_audit":result=w.status(svc,rid,self.role,args.get("workflow_id"),args.get("limit",4))
                    elif op=="workflows_list":result=w.listing(svc,rid,args.get("limit",50),args.get("offset",0))
                    elif op=="work_finalize":result=w.finalize(svc,rid,self.role,args["workflow_id"],args["expected_revision"])
                    else:result=w.start(svc,rid,self.role,args.get("limit",4),args.get("request_key"),args.get("defer",False),args.get("job_id"),args.get("workflow_id"),args.get("feature_id"))
                    basis=semantics.revision(svc,rid)
                elif op=="index_refresh":result=jobs.refresh(svc,rid,args.get("defer",False),args.get("job_id"),args.get("request_key"));basis=semantics.revision(svc,rid)
                elif op=="job_status":result=jobs.status(svc,rid,args["job_id"])
                elif op=="job_list":result=jobs.list_jobs(svc,rid,args.get("limit",50),args.get("offset",0))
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
