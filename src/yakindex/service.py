"""Single service for index publication and history."""
from pathlib import Path
from collections import Counter
from .inventory import scan,language
from .workspace import now,uid,git_meta,register
from .storage import connect
from . import graph,semantics,ledger,recovery

class Service:
    def __init__(self,db):
        self.db=Path(db).resolve()
        self.conn=connect(self.db)
    def close(self):
        self.conn.close()
    def register(self,root,name=None,project_id=None):
        return register(self.conn,self.db,root,name,project_id)
    def roots(self):
        return [dict(x) for x in self.conn.execute("""SELECT r.*,p.name AS project_name,coalesce(l.role,'SOURCE') AS root_role,coalesce(l.state,'ACTIVE') AS root_state,
            (SELECT commit_id FROM generation g WHERE g.root_id=r.id ORDER BY g.revision DESC LIMIT 1) AS source_commit
            FROM root r JOIN project p ON p.id=r.project_id LEFT JOIN root_location l ON l.root_id=r.id
            ORDER BY CASE WHEN l.role='ARCHIVED' THEN 1 ELSE 0 END,p.name,r.path""")]
    def root(self,rid):
        row=self.conn.execute("""SELECT r.*,p.name AS project_name,coalesce(l.role,'SOURCE') AS root_role,coalesce(l.state,'ACTIVE') AS root_state
            FROM root r JOIN project p ON p.id=r.project_id LEFT JOIN root_location l ON l.root_id=r.id WHERE r.id=?""",(rid,)).fetchone()
        if row is None:
            raise ValueError("Unknown root")
        return row
    def index(self,rid,job_fence=None):
        from . import activity
        if self.root(rid)["root_role"]=="ARCHIVED":raise ValueError("ARCHIVED_ROOT_READ_ONLY")
        ident=activity.begin(self,rid)
        try:
            result=self._index(rid,job_fence)
        except BaseException as exc:
            self.conn.rollback();activity.finish(self,ident,"FAILED",{"error":str(exc)[:1000]});raise
        activity.finish(self,ident,"PARTIAL" if result["graph"]["state"]=="stale" or result["recovery"]["state"]=="PARTIAL" else "COMPLETE",result)
        self.conn.execute("UPDATE root_location SET state='ACTIVE',changed_at=? WHERE root_id=? AND role='SOURCE' AND state='REINDEX_REQUIRED'",(now(),rid));self.conn.commit()
        return result
    def _index(self,rid,job_fence=None):
        from . import jobs
        c=self.conn
        c.execute("BEGIN IMMEDIATE")
        try:
            jobs.check_fence(c,rid,job_fence)
            if c.execute("SELECT 1 FROM restore_event WHERE root_id=? AND state IN ('PENDING','PARTIAL_RECOVERY_REQUIRED')",(rid,)).fetchone():
                raise ValueError("INDEX_RESTORE_UNRESOLVED")
            root=Path(self.root(rid)["path"])
            if self.db.is_relative_to(root.resolve()):
                raise ValueError("State inside root")
            observed=scan(root)
            jobs.heartbeat(c,rid,job_fence)
            hash_stats={"files_hashed":sum(bool(r["sha256"]) for r in observed),"bytes_hashed":sum(r["size"] or 0 for r in observed if r["sha256"])}
            _,commit_id,branch=git_meta(root)
            rev=c.execute("SELECT coalesce(max(revision),0)+1 FROM generation WHERE root_id=?",(rid,)).fetchone()[0]
            at=now()
            old={r["path"]:dict(r) for r in c.execute("SELECT * FROM asset WHERE root_id=? AND status!='deleted'",(rid,))}
            new={r["path"]:r for r in observed}
            missing=set(old)-set(new)
            key=lambda r:(r["file_key"],r["sha256"])
            valid=lambda r:all(key(r))
            old_keys=Counter(key(r) for r in old.values() if valid(r))
            new_keys=Counter(key(r) for r in new.values() if valid(r))
            candidates={key(old[p]):p for p in missing if valid(old[p])}
            counts=Counter()
            def save(row,prior=None,event="created"):
                if prior and event=="unchanged":
                    counts[event]+=1;return
                aid=prior["id"] if prior else uid()
                digest=row["sha256"]
                if prior and row["status"] in {"unreadable","changed_during_read"}:
                    digest=prior["sha256"]
                vals=(row["path"],row["kind"],row["origin"],row["size"],digest,row["file_key"],row["status"],prior["first_seen"] if prior else at,at,rev)
                if prior:
                    c.execute("UPDATE asset SET path=?,kind=?,origin=?,size=?,sha256=?,file_key=?,status=?,first_seen=?,last_seen=?,revision=? WHERE id=?",(*vals,aid))
                else:
                    c.execute("INSERT INTO asset(id,root_id,path,kind,origin,size,sha256,file_key,status,first_seen,last_seen,revision) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(aid,rid,*vals))
                if event!="unchanged":
                    c.execute("INSERT INTO asset_history VALUES(?,?,?,?,?,?,?,?,?,?)",(aid,rev,row["path"],row["kind"],row["origin"],row["size"],digest,row["status"],event,at))
                counts[event]+=1
            for p in sorted(new):
                row=new[p]
                prior=old.get(p)
                if prior:
                    fields=("kind","origin","size","sha256","file_key","status")
                    comparable={**row,"sha256":prior["sha256"]} if row["status"] in {"unreadable","changed_during_read"} else row
                    event="unchanged" if all(prior[k]==comparable[k] for k in fields) else "changed"
                    save(row,prior,event)
                else:
                    k=key(row); candidate=candidates.get(k)
                    if candidate in missing and old_keys[k]==new_keys[k]==1:
                        save(row,old[candidate],"renamed_physical_identity_and_hash")
                        missing.remove(candidate)
                    else:
                        save(row)
            hidden=[p+"/" for p,r in new.items() if r["status"] in {"excluded_aggregate","protected","link_or_junction","unreadable","not_regular_file"}]
            for p in sorted(missing):
                prior=old[p]
                if any(p.startswith(prefix) for prefix in hidden):
                    save({**prior,"status":"out_of_scope","sha256":None},prior,"scope_hidden" if prior["status"]!="out_of_scope" else "unchanged")
                else:
                    save({**prior,"status":"deleted"},prior,"deleted")
            from . import project_inventory,graph_resolution
            prior_dependency_fingerprint=graph_resolution.manifest_fingerprint(c,rid)
            dependency_stats=project_inventory.refresh(self,rid,root.resolve(),self.assets(rid),rev)
            dependency_declarations_changed=prior_dependency_fingerprint!=graph_resolution.manifest_fingerprint(c,rid)
            prior_gen=c.execute("SELECT * FROM generation WHERE root_id=? ORDER BY revision DESC LIMIT 1",(rid,)).fetchone()
            prior_graph=graph.status(c,rid)
            if prior_gen and not dependency_stats["record_changes"] and not any(k!="unchanged" for k in counts) and prior_gen["commit_id"]==commit_id and prior_gen["branch"]==branch and prior_graph["head"] and prior_graph["head"]["engine"]==graph.ENGINE and prior_graph["last_attempt"]["state"] in {"published","unchanged"}:
                recovery_result=recovery.capture_revision(self,rid,prior_gen["revision"],observed)
                from . import deep_review
                deep_stats=deep_review.refresh(self,rid)
                result={"deep_review":deep_stats,"recovery":recovery_result,"root_id":rid,"revision":prior_gen["revision"],"counts":dict(counts),"observed":len(observed),"hash_stats":hash_stats,"dependency_stats":dependency_stats,"graph":{"state":"unchanged","graph_revision":prior_graph["head"]["revision"]}}
                jobs.publish(c,rid,job_fence,result)
                c.commit()
                return result
            c.execute("INSERT INTO generation VALUES(?,?,?,?,?)",(rid,rev,commit_id,branch,at))
            from . import review_impact
            previous_review_graph=review_impact.reverse_graph(c,rid) if prior_gen and prior_graph["head"] else None
            previous_review_symbols=review_impact.local_symbol_edges(c,rid) if prior_gen and prior_graph["head"] else None
            previous_review_coverage=review_impact.graph_coverage(c,rid) if prior_gen else None
            graph_result=graph.refresh(c,self.db,rid,root.resolve(),rev,self.assets(rid))
            jobs.heartbeat(c,rid,job_fence)
            semantics.invalidate(c,rid,rev)
            ledger.invalidate(c,rid)
            recovery_result=recovery.capture_revision(self,rid,rev,observed)
            from . import semantic_delta
            delta_result=semantic_delta.record(self,rid,rev)
            from . import deep_review
            deep_stats=deep_review.refresh(self,rid)
            deep_impact=review_impact.record(c,rid,rev,previous_review_graph,graph_result,dependency_declarations_changed,bool(prior_gen),previous_review_symbols,previous_review_coverage)
            from . import future_features
            feature_changes=future_features.record_reconciliation(self,rid,rev)
            result={"deep_review":deep_stats,"recovery":recovery_result,"root_id":rid,"revision":rev,"counts":dict(counts),"observed":len(observed),"hash_stats":hash_stats,"dependency_stats":dependency_stats,"graph":graph_result,"semantic_delta":delta_result,"deep_review_impact":deep_impact,"feature_reconciliation":feature_changes}
            jobs.publish(c,rid,job_fence,result)
            c.commit()
            return result
        except BaseException:
            c.rollback()
            raise
    def assets(self,rid,include_deleted=False):
        self.root(rid)
        sql="SELECT * FROM asset WHERE root_id=?"
        if not include_deleted:
            sql+=" AND status!='deleted'"
        return [{**dict(x),"language":language(x["path"]) if x["kind"]=="source" else None} for x in self.conn.execute(sql+" ORDER BY path",(rid,))]
    def status(self,rid):
        root=dict(self.root(rid))
        g=self.conn.execute("SELECT * FROM generation WHERE root_id=? ORDER BY revision DESC LIMIT 1",(rid,)).fetchone()
        return {"recovery":recovery.revision_status(self.conn,rid),"root":root,"generation":dict(g) if g else None,"inventory":dict(Counter(x["status"] for x in self.assets(rid,True))),"languages":dict(Counter(x["language"] or "Unknown" for x in self.assets(rid) if x["kind"]=="source" and x["status"]=="present"))}

    def file_read(self,rid,asset_id,start=1,end=100):
        if not 1<=start<=end or end-start>=500:raise ValueError("Invalid line range")
        row=self.conn.execute("SELECT * FROM asset WHERE root_id=? AND id=? AND status='present'",(rid,asset_id)).fetchone()
        if not row or row["kind"] not in {"source","configuration","document"} or row["size"] is None:
            raise ValueError("Asset unavailable or unsupported")
        if row["size"]>2_000_000:
            from .source_ranges import read
            from .request_audit import record_source_bytes
            total,text,size=read(Path(self.root(rid)["path"]).resolve(),row["path"],row["sha256"],start,end)
            record_source_bytes(size)
            return {"asset_id":asset_id,"path":row["path"],"sha256":row["sha256"],"revision":row["revision"],"start":start,"end":min(end,total),"total_lines":total,"text":text}
        data=graph._checked_bytes(Path(self.root(rid)["path"]).resolve(),dict(row))
        from .request_audit import record_source_bytes
        record_source_bytes(len(data))
        lines=data.decode("utf-8-sig").splitlines()
        return {"asset_id":asset_id,"path":row["path"],"sha256":row["sha256"],"revision":row["revision"],"start":start,"end":min(end,len(lines)),"total_lines":len(lines),"text":"\n".join(lines[start-1:end])}