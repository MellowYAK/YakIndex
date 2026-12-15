"""Thin Graphify code-only adapter. SQLite is the sole authoritative graph."""
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
from .inventory import protected

from . import graph_resolution
ENGINE = "graphifyy==0.9.129:"+graph_resolution.VERSION
LIMITATION = "Static extraction only; dynamic/unresolved calls may be absent, never interpreted as verified absence."
SCHEMA = """
CREATE TABLE graph_attempt(root_id TEXT NOT NULL,revision INTEGER NOT NULL,state TEXT NOT NULL,detail TEXT NOT NULL,PRIMARY KEY(root_id,revision));
CREATE TABLE graph_head(root_id TEXT PRIMARY KEY,revision INTEGER NOT NULL,fingerprint TEXT NOT NULL,engine TEXT NOT NULL);
CREATE TABLE graph_node(root_id TEXT NOT NULL,id TEXT NOT NULL,asset_id TEXT,source_file TEXT,label TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(root_id,id));
CREATE TABLE graph_edge(root_id TEXT NOT NULL,ordinal INTEGER NOT NULL,source TEXT NOT NULL,target TEXT NOT NULL,relation TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(root_id,ordinal));
CREATE INDEX graph_edge_source ON graph_edge(root_id,source);
CREATE INDEX graph_edge_target ON graph_edge(root_id,target);
CREATE VIRTUAL TABLE graph_search USING fts5(root_id UNINDEXED,node_id UNINDEXED,label,source_file);
PRAGMA user_version=2;
"""

def fingerprint(rows):
    return hashlib.sha256(json.dumps(sorted((r["path"],r["sha256"],r["status"]) for r in rows),separators=(",",":")).encode()).hexdigest()

def _checked_bytes(root, row):
    p=root/row["path"]
    if not p.resolve(strict=True).is_relative_to(root) or protected(p):
        raise ValueError("Source escaped or became protected")
    for part in [p,*p.parents]:
        if part==root: break
        info=part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info,"st_file_attributes",0)&0x400:
            raise ValueError("Source became link")
    data=p.read_bytes()
    if hashlib.sha256(data).hexdigest()!=row["sha256"]:
        raise ValueError("Source changed after inventory: "+row["path"])
    return data

def refresh(c, db, rid, root, rev, rows):
    sources=[r for r in rows if r["kind"]=="source" and r["status"]!="deleted"]
    fp=hashlib.sha256((fingerprint(sources)+graph_resolution.manifest_fingerprint(c,rid)).encode()).hexdigest()
    head=c.execute("SELECT * FROM graph_head WHERE root_id=?",(rid,)).fetchone()
    def attempt(state,detail):
        c.execute("INSERT INTO graph_attempt VALUES(?,?,?,?)",(rid,rev,state,json.dumps(detail)))
        return {"state":state,**detail}
    if any(r["status"] in {"unreadable","changed_during_read","out_of_scope"} for r in sources):
        return attempt("stale",{"reason":"Source unavailable; previous graph preserved"})
    if head and head["fingerprint"]==fp and head["engine"]==ENGINE:
        return attempt("unchanged",{"graph_revision":head["revision"]})
    c.execute("SAVEPOINT graph_publish")
    try:
        start=time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="yakindex-graph-") as tmp:
            snap=Path(tmp)/"source"; snap.mkdir()
            included={r["path"]:r for r in sources if r["status"]=="present"}
            for rel,r in included.items():
                target=snap/rel;target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(_checked_bytes(root,r))
            out=Path(tmp)/"out.json"
            cache=db.parent/"graph-cache"/rid
            cache.mkdir(parents=True,exist_ok=True)
            proc=subprocess.run([sys.executable,"-m","yakindex.graph_worker",str(snap),str(cache),str(out)],capture_output=True,text=True,timeout=180)
            if proc.returncode:
                raise RuntimeError("Graphify worker failed: "+proc.stderr[-1000:])
            result=json.loads(out.read_text(encoding="utf-8"))
            if result["failed_sources"]:
                raise RuntimeError("Graphify failed on "+str(len(result["failed_sources"]))+" sources")
            nodes=result["nodes"];edges=result["edges"]
            resolution_stats=graph_resolution.resolve(c,rid,snap,included,nodes,edges)
            # A snapshot can be published only after all graph rows validate.
            ids={n["id"] for n in nodes}
            if len(ids)!=len(nodes): raise ValueError("Duplicate graph node IDs")
            c.execute("DELETE FROM graph_search WHERE root_id=?",(rid,))
            c.execute("DELETE FROM graph_edge WHERE root_id=?",(rid,))
            c.execute("DELETE FROM graph_node WHERE root_id=?",(rid,))
            for n in nodes:
                rel=n.get("source_file")
                asset=included.get(rel)
                c.execute("INSERT INTO graph_node VALUES(?,?,?,?,?,?)",(rid,n["id"],asset["id"] if asset else None,rel,n["label"],json.dumps(n,ensure_ascii=True)))
                c.execute("INSERT INTO graph_search VALUES(?,?,?,?)",(rid,n["id"],n["label"],rel or ""))
            for i,e in enumerate(edges):
                c.execute("INSERT INTO graph_edge VALUES(?,?,?,?,?,?)",(rid,i,e["source"],e["target"],e["relation"],json.dumps(e,ensure_ascii=True)))
            c.execute("INSERT INTO graph_head VALUES(?,?,?,?) ON CONFLICT(root_id) DO UPDATE SET revision=excluded.revision,fingerprint=excluded.fingerprint,engine=excluded.engine",(rid,rev,fp,ENGINE))
            detail={**resolution_stats,"graph_revision":rev,"nodes":len(nodes),"edges":len(edges),"seconds":round(time.perf_counter()-start,3),"peak_working_set_bytes":result.get("peak_working_set_bytes"),"cache_report":next((line.strip() for line in proc.stdout.splitlines() if "AST cache:" in line),None),"skipped_sources":len(result["skipped_sources"]),"unknown_endpoints":sum(e["source"] not in ids or e["target"] not in ids for e in edges),"limitation":LIMITATION}
        c.execute("RELEASE graph_publish")
        return attempt("published",detail)
    except Exception as exc:
        c.execute("ROLLBACK TO graph_publish")
        c.execute("RELEASE graph_publish")
        return attempt("stale",{"reason":str(exc).replace(str(root),"<root>")[:1500],"graph_revision":head["revision"] if head else None})

def status(c,rid):
    head=c.execute("SELECT * FROM graph_head WHERE root_id=?",(rid,)).fetchone()
    last=c.execute("SELECT * FROM graph_attempt WHERE root_id=? ORDER BY revision DESC LIMIT 1",(rid,)).fetchone()
    return {"head":dict(head) if head else None,"last_attempt":{**dict(last),"detail":json.loads(last["detail"])} if last else None,"limitation":LIMITATION}

def resolution_summary(c,rid):
    """Summarize the published graph, not the latest failed or unchanged attempt."""
    head=c.execute("SELECT revision FROM graph_head WHERE root_id=?",(rid,)).fetchone()
    if not head:return {"state":"NOT_AVAILABLE"}
    row=c.execute("SELECT state,detail FROM graph_attempt WHERE root_id=? AND revision=?",(rid,head["revision"])).fetchone()
    detail=json.loads(row["detail"]) if row else {}
    keys=("original_missing_endpoint_occurrences","resolved_endpoint_occurrences","unresolved_edge_count","unresolved_distinct_endpoints","resolution_reasons")
    latest=c.execute("SELECT state,revision FROM graph_attempt WHERE root_id=? ORDER BY revision DESC LIMIT 1",(rid,)).fetchone()
    return {"state":latest["state"] if latest else "UNKNOWN","graph_revision":head["revision"],**{k:detail.get(k) for k in keys},"runtime_verification":"NOT_INFERRED"}

def search(c,rid,query,limit=50):
    terms=[t for t in query.split() if t]
    if not terms: return []
    match=" AND ".join('"'+t.replace('"','""')+'"' for t in terms)
    return [dict(r) for r in c.execute("SELECT n.id,n.label,n.source_file,n.asset_id FROM graph_search s JOIN graph_node n ON n.root_id=s.root_id AND n.id=s.node_id WHERE graph_search MATCH ? AND s.root_id=? LIMIT ?",(match,rid,min(max(limit,1),200)))]

def impact(c,rid,node_id,depth=3):
    if not c.execute("SELECT 1 FROM graph_node WHERE root_id=? AND id=?",(rid,node_id)).fetchone(): raise ValueError("Unknown node")
    seen={node_id};front={node_id};out=[]
    for distance in range(1,min(max(depth,1),8)+1):
        next_front=set()
        for target in sorted(front):
            for row in c.execute("SELECT source,target,relation FROM graph_edge WHERE root_id=? AND target=?",(rid,target)):
                source=row["source"]
                if source not in seen:
                    seen.add(source);next_front.add(source);out.append({**dict(row),"distance":distance})
                    if len(out)>=1000:return out
        front=next_front
        if not front:break
    return out


def explore(s,rid,node_id=None,limit=100,view="code",depth=1,direction="both",target_id=None,relation="",query=""):
    """Read-only projection; paths are static relationships, never observed execution."""
    from collections import defaultdict,deque
    from .inventory import language
    from .ledger import _state
    if view not in {"code","functionality"} or direction not in {"both","incoming","outgoing"}:raise ValueError("Invalid graph view/direction")
    limit=min(500,max(1,int(limit)));depth=min(8,max(1,int(depth)));c=s.conn
    # Bound read cost even for large projects; report truncation explicitly.
    cap=20000;nodes={};edges=[];cut=False
    if view=="code":
        rows=c.execute("SELECT * FROM graph_node WHERE root_id=? ORDER BY id LIMIT ?",(rid,cap+1)).fetchall();cut=len(rows)>cap
        for r in rows[:cap]:
            d=json.loads(r["data"]);path=r["source_file"] or "";label=r["label"]
            kind=d.get("resolution_kind") or ("file" if path and label==Path(path).name else "symbol")
            nodes[r["id"]]={**d,"id":r["id"],"label":label,"kind":kind,"asset_id":r["asset_id"],"language":language(path),"group":path.rsplit("/",1)[0] if "/" in path else "", "source_file":path}
        rows=c.execute("SELECT * FROM graph_edge WHERE root_id=? ORDER BY ordinal LIMIT ?",(rid,cap+1)).fetchall();cut=cut or len(rows)>cap
        for r in rows[:cap]:
            d=json.loads(r["data"]);edges.append({**d,"id":"ast:"+str(r["ordinal"]),"source":r["source"],"target":r["target"],"relation":r["relation"]})
        for e in edges:
            for ident in (e["source"],e["target"]):
                if ident not in nodes:
                    side="source" if ident==e["source"] else "target"
                    resolution=e.get("resolution",{}).get(side,{})
                    nodes[ident]={"id":ident,"label":ident,"kind":"unresolved","source_file":None,"unresolved_reason":resolution.get("reason","UNKNOWN"),"resolution_evidence":resolution.get("evidence",{})}
    else:
        def link(a,b,rel,**extra):edges.append({"id":"semantic:"+a+":"+b+":"+rel,"source":a,"target":b,"relation":rel,"confidence":"RECORDED_MAPPING",**extra})
        for r in c.execute("SELECT * FROM component WHERE root_id=? ORDER BY id LIMIT ?",(rid,cap)):
            nodes["component:"+r["id"]]={"id":"component:"+r["id"],"label":r["name"],"kind":"component","summary":r["responsibility"]}
        for r in c.execute("SELECT * FROM capability WHERE root_id=? ORDER BY id LIMIT ?",(rid,cap)):
            ident="capability:"+r["id"]
            v=c.execute("SELECT id,human_version FROM capability_version WHERE capability_id=? ORDER BY rowid DESC LIMIT 1",(r["id"],)).fetchone()
            n={"id":ident,"label":r["name"],"kind":"capability","capability_id":r["id"],"summary":r["behavior"],"semantic_state":r["semantic_state"],"version":v["human_version"] if v else None,"verification":_state(c,v["id"])["verification"] if v else "NOT_RUN","defect_count":c.execute("SELECT count(*) FROM defect WHERE capability_id=?",(r["id"],)).fetchone()[0]}
            nodes[ident]=n;link("component:"+r["component_id"],ident,"contains")
            if r["parent_id"]:link("capability:"+r["parent_id"],ident,"contains")
        for r in c.execute("SELECT l.*,a.path,a.kind,a.status,a.sha256 AS current_hash FROM capability_asset l JOIN capability k ON k.id=l.capability_id JOIN asset a ON a.id=l.asset_id AND a.root_id=k.root_id WHERE k.root_id=? ORDER BY l.capability_id,l.asset_id LIMIT ?",(rid,cap)):
            ident="asset:"+r["asset_id"];nodes[ident]={"id":ident,"label":r["path"].rsplit("/",1)[-1],"kind":"file","asset_id":r["asset_id"],"source_file":r["path"],"language":language(r["path"])}
            link("capability:"+r["capability_id"],ident,"source_evidence",purpose=r["purpose"],freshness="CURRENT" if r["status"]=="present" and r["sha256"]==r["current_hash"] else "STALE")
        from .functional_profiles import capability as profile
        for row in c.execute("SELECT id,kind,payload,state FROM project_record WHERE root_id=? ORDER BY id LIMIT ?",(rid,cap)):
            r=json.loads(row["payload"]);ident="inventory:"+row["id"]
            nodes[ident]={"id":ident,"label":r["name"],"kind":"service" if row["kind"]=="service" else "dependency","inventory_kind":row["kind"],"state":row["state"],"summary":r.get("annotation",{}).get("description")}
            ann=r.get("annotation",{})
            for cid in ann.get("capability_ids",[]):link("capability:"+cid,ident,"uses_service" if row["kind"]=="service" else "depends_on")
            for other in ann.get("depends_on_ids",[]):link(ident,"inventory:"+other,"depends_on")
            for aid in ann.get("asset_ids",[]):
                asset=c.execute("SELECT path FROM asset WHERE root_id=? AND id=?",(rid,aid)).fetchone()
                if asset:
                    file_id="asset:"+aid;nodes.setdefault(file_id,{"id":file_id,"label":asset["path"],"kind":"file","asset_id":aid,"source_file":asset["path"]})
                    link(ident,file_id,"source_evidence")
            for obs in r.get("observations",[])[:30]:
                asset=c.execute("SELECT id,path,sha256,status FROM asset WHERE root_id=? AND path=?",(rid,obs["path"])).fetchone()
                if asset:
                    file_id="asset:"+asset["id"];nodes.setdefault(file_id,{"id":file_id,"label":asset["path"],"kind":"file","asset_id":asset["id"],"source_file":asset["path"]})
                    link(ident,file_id,"source_evidence",freshness="CURRENT" if asset["status"]=="present" and asset["sha256"]==obs["sha256"] else "STALE")
        for ident in list(nodes):
            if not ident.startswith("capability:"):continue
            cid=ident.split(":",1)[1];pr=profile(c,rid,cid)
            if pr.get("state")!="CURRENT":continue
            for field,rel,prefix in (("related_capability_ids","related_capability","capability:"),("dependency_ids","depends_on","inventory:"),("service_ids","uses_service","inventory:")):
                for target in pr.get(field) or []:link(ident,prefix+target,rel)
            for sid in pr.get("symbol_ids") or []:
                symbol=c.execute("SELECT id,label,asset_id,source_file FROM graph_node WHERE root_id=? AND id=?",(rid,sid)).fetchone()
                if symbol:
                    symbol_id="symbol:"+sid;nodes[symbol_id]={**dict(symbol),"id":symbol_id,"kind":"symbol"}
                    link(ident,symbol_id,"implements")
        for row in c.execute("SELECT id,title,state FROM future_feature WHERE root_id=? ORDER BY number LIMIT ?",(rid,cap)):
            ident="feature:"+row["id"];nodes[ident]={"id":ident,"label":row["title"],"kind":"feature","state":row["state"]}
            for f in c.execute("SELECT kind,target_id FROM future_feature_link WHERE feature_id=? AND kind IN ('ASSET','CAPABILITY')",(row["id"],)):
                link(ident,("asset:" if f["kind"]=="ASSET" else "capability:")+f["target_id"],"related_feature")
        # Test coverage edges require actual local evidence, never an external claim.
        for row in c.execute("""SELECT e.id,e.check_name,e.result,e.artifact_sha256,v.capability_id FROM evidence e JOIN capability_version v ON v.id=e.version_id JOIN capability k ON k.id=v.capability_id WHERE k.root_id=? AND e.trust='LOCAL_CHECK' AND e.artifact_sha256 IS NOT NULL ORDER BY e.rowid DESC LIMIT ?""",(rid,cap)):
            eid="evidence:"+row["id"];nodes[eid]={"id":eid,"label":row["check_name"],"kind":"evidence","result":row["result"],"artifact_sha256":row["artifact_sha256"]}
            link(eid,"capability:"+row["capability_id"],"test_coverage",confidence="RECORDED_LOCAL_CHECK",historical=True)
        # Typed edge labels preserve the original Graphify relationship.
        cut=len(nodes)>=cap or len(edges)>=cap
    edges=[e for e in edges if e["source"] in nodes and e["target"] in nodes]
    edges=list({e["id"]:e for e in edges}.values())
    for e in edges:
        r=e["relation"].lower()
        e["relation_type"]={"imports":"IMPORTS","import":"IMPORTS","calls":"CALLS","call":"CALLS","inherits":"INHERITS","implements":"IMPLEMENTS","contains":"CONTAINS","depends_on":"DEPENDS_ON","source_evidence":"SOURCE_EVIDENCE","uses_service":"USES_SERVICE","uses_configuration":"USES_CONFIGURATION","reads":"READS","writes":"WRITES","routes_to":"ROUTES_TO","related_feature":"RELATED_FEATURE","related_capability":"RELATED_CAPABILITY","test_coverage":"TEST_COVERAGE"}.get(r,"OTHER_STATIC_RELATION")
    relations=sorted({e["relation"] for e in edges});total_nodes=len(nodes);total_edges=len(edges)
    if relation:edges=[e for e in edges if e["relation"]==relation]
    adj=defaultdict(list)
    for e in edges:
        if direction in {"both","outgoing"}:adj[e["source"]].append((e["target"],e))
        if direction in {"both","incoming"}:adj[e["target"]].append((e["source"],e))
    if target_id and not node_id:raise ValueError("Path requires start node")
    for ident in (node_id,target_id):
        if ident and ident not in nodes:raise ValueError("Node unavailable in scoped graph")
    path=[];path_edges=[];state="NOT_REQUESTED";limited=False
    if node_id:
        seen={node_id};q=deque([(node_id,0)]);parents={}
        while q:
            current,d=q.popleft()
            if target_id and current==target_id:break
            if d>=depth:
                if any(n not in seen for n,_ in adj[current]):limited=True
                continue
            for nxt,e in adj[current]:
                if nxt in seen:continue
                if len(seen)>=limit:limited=True;continue
                seen.add(nxt);parents[nxt]=(current,e);q.append((nxt,d+1))
        if target_id:
            state="NOT_FOUND_WITHIN_BOUNDS"
            if target_id in seen:
                state="FOUND";cur=target_id;path=[cur]
                while cur!=node_id:
                    cur,e=parents[cur];path.append(cur);path_edges.append(e["id"])
                path.reverse();path_edges.reverse()
                seen=set(path)
        chosen=seen
    else:
        # Prefer connected hubs, stable tie breaking; explicit truncation on large graphs.
        degree=defaultdict(int)
        for e in edges:degree[e["source"]]+=1;degree[e["target"]]+=1
        matches=[n for n in nodes if not query or query.casefold() in (nodes[n]["label"]+" "+str(nodes[n].get("summary") or "")+" "+str(nodes[n].get("source_file") or "")).casefold()]
        chosen=set(sorted(matches,key=lambda n:(nodes[n]["kind"]=="unresolved",-degree[n],n))[:limit]);limited=len(chosen)<len(matches)
    shown=[e for e in edges if e["source"] in chosen and e["target"] in chosen]
    if len(shown)>2000:
        marked=set(path_edges);shown=sorted(shown,key=lambda e:e["id"] not in marked)[:2000];limited=True
    # File-level related capabilities, not inferred symbol-level semantic matches.
    for ident in chosen:
        n=nodes[ident];aid=n.get("asset_id")
        if aid:
            n["capabilities"]=[dict(r) for r in c.execute("SELECT k.id,k.name,k.semantic_state,l.purpose FROM capability_asset l JOIN capability k ON k.id=l.capability_id WHERE k.root_id=? AND l.asset_id=? ORDER BY k.id LIMIT 30",(rid,aid))]
    return {"nodes":[nodes[n] for n in sorted(chosen)],"edges":shown,"graph":status(c,rid),"view":view,"relations":relations,"total_nodes":total_nodes,"total_edges":total_edges,"truncated":cut or limited,"path":path,"path_edges":path_edges,"path_state":state,"limitation":"Static relationships and recorded source evidence only; not runtime data flow. File-level capability links are not symbol-level proof."}
