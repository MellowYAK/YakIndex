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

ENGINE = "graphifyy==0.9.129"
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
    fp=fingerprint(sources)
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
        with tempfile.TemporaryDirectory(prefix="yakindex-graph-",dir=db.parent) as tmp:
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
            detail={"graph_revision":rev,"nodes":len(nodes),"edges":len(edges),"seconds":round(time.perf_counter()-start,3),"peak_working_set_bytes":result.get("peak_working_set_bytes"),"cache_report":next((line.strip() for line in proc.stdout.splitlines() if "AST cache:" in line),None),"skipped_sources":len(result["skipped_sources"]),"unknown_endpoints":sum(e["source"] not in ids or e["target"] not in ids for e in edges),"limitation":LIMITATION}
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
