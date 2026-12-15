"""Conservative source-review invalidation from previous and current dependency graphs."""
from collections import defaultdict,deque
import json
from .semantics import revision
from .workspace import now

SCHEMA=(
 "CREATE TABLE deep_review_impact(root_id TEXT NOT NULL REFERENCES root(id),asset_id TEXT NOT NULL REFERENCES asset(id),revision INTEGER NOT NULL,review_watermark INTEGER NOT NULL,reason TEXT NOT NULL,evidence TEXT NOT NULL,recorded_at TEXT NOT NULL,PRIMARY KEY(root_id,asset_id))",
 "CREATE INDEX deep_review_impact_scope ON deep_review_impact(root_id,revision)",
)
HISTORY_SCHEMA=(
 "CREATE TABLE deep_review_impact_history(root_id TEXT NOT NULL REFERENCES root(id),asset_id TEXT NOT NULL REFERENCES asset(id),revision INTEGER NOT NULL,review_watermark INTEGER NOT NULL,reason TEXT NOT NULL,evidence TEXT NOT NULL,recorded_at TEXT NOT NULL,PRIMARY KEY(root_id,asset_id,revision))",
 "CREATE INDEX deep_review_impact_history_scope ON deep_review_impact_history(root_id,revision,asset_id)",
 "INSERT INTO deep_review_impact_history SELECT * FROM deep_review_impact",
)
MAX_EDGES=200000

def local_symbol_edges(c,rid):
 # Only explicit resolver evidence proves a lexical target, never an import-binding edge.
 rows=c.execute("""SELECT x.asset_id,e.ordinal,e.data FROM graph_edge e
 JOIN graph_node x ON x.root_id=e.root_id AND x.id=e.source
 JOIN graph_node y ON y.root_id=e.root_id AND y.id=e.target
 WHERE e.root_id=? AND x.asset_id=y.asset_id AND json_extract(e.data,'$.resolution.target.reason')='PYTHON_LEXICAL_MODULE_BINDING'
 ORDER BY e.ordinal LIMIT ?""",(rid,MAX_EDGES+1)).fetchall()
 if len(rows)>MAX_EDGES:return None
 result=defaultdict(list)
 for r in rows:
  evidence=json.loads(r["data"])["resolution"]["target"]["evidence"]
  result[r["asset_id"]].append({"edge_ordinal":r["ordinal"],**evidence})
 return result

def symbol_evidence(c,rid,rev,aid,previous,current):
 row=c.execute("SELECT payload FROM semantic_delta WHERE root_id=? AND revision=? AND asset_id=?",(rid,rev,aid)).fetchone()
 if not row:return {"state":"UNKNOWN","reason":"DELTA_NOT_CAPTURED"}
 d=json.loads(row[0]);changes=[x for x in d.get("symbols",[]) if x["state"]!="UNCHANGED"]
 items=[]
 for x in changes[:50]:
  v={"name":x["name"],"change_kind":x.get("change_kind",x["state"]),"old":x.get("old"),"new":x.get("new")}
  callers=[]
  for label,side,edges in (("PREVIOUS","old",previous),("CURRENT","new",current)):
   sym=x.get(side)
   if not sym or edges is None:continue
   for e in edges.get(aid,[]):
    if e.get("symbol")==x["name"] and sym["start"]<=e.get("declaration_line",0)<=sym["end"]:
     callers.append({"graph":label,"edge_ordinal":e["edge_ordinal"],"call_line":e["call_line"],"declaration_line":e["declaration_line"]})
     if len(callers)>=50:break
  v["lexical_callers"]=callers[:50]
  if x.get("new"):
   sym=x["new"]
   units=c.execute("""SELECT u.id,u.kind,u.name,u.start_line,u.end_line FROM deep_head h JOIN deep_unit u ON u.snapshot_id=h.snapshot_id
    WHERE h.root_id=? AND h.asset_id=? AND u.start_line<=? AND u.end_line>=? AND u.kind IN ('FUNCTION','BRANCH','DECISION','CLASS')
    ORDER BY u.ordinal LIMIT 51""",(rid,aid,sym["end"],sym["start"])).fetchall()
   v["overlapping_units"]=[dict(u) for u in units[:50]]
   v["units_truncated"]=len(units)>50
  items.append(v)
 return {"state":d["state"],"old_sha256":d.get("old_sha256"),"new_sha256":d.get("new_sha256"),"old_path":d.get("old_path"),"new_path":d.get("new_path"),"path_changed":d.get("path_changed",False),"changed_symbol_count":len(changes),"symbols":items,"truncated":len(changes)>50,"rename_candidates":d.get("rename_candidates",[])[:50],"scope":"PARTIAL_STATIC_SYNTAX","context":"REVIEW_REQUIRED","lexical_graph_available":previous is not None and current is not None}

def reverse_graph(c,rid):
 # Only graph endpoints tied to local assets can establish source-to-source impact.
 # Retain prior edges before publication to cover removed imports and deleted files.
 rows=c.execute("""SELECT x.asset_id AS dependent,y.asset_id AS dependency,e.relation,e.ordinal
 FROM graph_edge e JOIN graph_node x ON x.root_id=e.root_id AND x.id=e.source
 JOIN graph_node y ON y.root_id=e.root_id AND y.id=e.target
 WHERE e.root_id=? AND x.asset_id IS NOT NULL AND y.asset_id IS NOT NULL AND x.asset_id<>y.asset_id
 ORDER BY e.ordinal LIMIT ?""",(rid,MAX_EDGES+1)).fetchall()
 if len(rows)>MAX_EDGES:return None
 out=defaultdict(dict)
 for r in rows:out[r["dependency"]].setdefault(r["dependent"],{"relation":r["relation"],"edge_ordinal":r["ordinal"]})
 return out

def record(c,rid,rev,previous,graph_result,dependency_changed,prior_generation,previous_symbols=None):
 if not prior_generation:return {"affected_assets":0,"state":"INITIAL_GENERATION"}
 changed={r["asset_id"]:{"path":r["path"],"event":r["event"]} for r in c.execute(
 "SELECT h.asset_id,h.path,h.event FROM asset_history h JOIN asset a ON a.id=h.asset_id WHERE a.root_id=? AND h.revision=? AND h.kind='source'",(rid,rev))}
 if not changed and not dependency_changed:return {"affected_assets":0,"state":"NO_SOURCE_OR_DEPENDENCY_CHANGES"}
 current=reverse_graph(c,rid)
 current_symbols=local_symbol_edges(c,rid) if changed else {}
 source_ids={r[0] for r in c.execute("SELECT id FROM asset WHERE root_id=? AND kind='source' AND status='present'",(rid,))}
 reasons={aid:("SOURCE_CHANGED",{"change":v}) for aid,v in changed.items() if aid in source_ids}
 fallback="DEPENDENCY_DECLARATIONS_CHANGED" if dependency_changed else "GRAPH_COVERAGE_UNCERTAIN" if previous is None or current is None or graph_result.get("state") not in {"published","unchanged"} else None
 if fallback:
  for aid in source_ids:reasons.setdefault(aid,(fallback,{"changed_source_count":len(changed),"graph_state":graph_result.get("state"),"scope":"CONSERVATIVE_ROOT_WIDE"}))
 else:
  # Union old and new reverse edges, then walk each asset once, using a deterministic
  # first witness. A witness is a potential dependency impact, not verified behavior.
  union=defaultdict(dict)
  for name,g in (("PREVIOUS",previous),("CURRENT",current)):
   for target,parents in g.items():
    for parent,e in parents.items():union[target][parent]={**e,"graph":name}
  seen=set(changed);queue=deque((aid,aid,0) for aid in sorted(changed))
  while queue:
   target,seed,distance=queue.popleft()
   for parent,e in sorted(union.get(target,{}).items()):
    if parent in seen:continue
    seen.add(parent);queue.append((parent,seed,distance+1))
    if parent in source_ids:
     reasons.setdefault(parent,("STATIC_DEPENDENCY_IMPACT",{"changed_asset_id":seed,"via_asset_id":target,"distance":distance+1,**e}))
 watermark=c.execute("SELECT coalesce(max(rowid),0) FROM deep_review_event").fetchone()[0]
 for aid,(reason,evidence) in reasons.items():
  if aid in changed:evidence["symbol_delta"]=symbol_evidence(c,rid,rev,aid,previous_symbols,current_symbols)
  elif evidence.get("changed_asset_id"):evidence["symbol_source_asset_id"]=evidence["changed_asset_id"]
  data=json.dumps(evidence,ensure_ascii=False)
  recorded=now()
  c.execute("INSERT OR IGNORE INTO deep_review_impact_history VALUES(?,?,?,?,?,?,?)",(rid,aid,rev,watermark,reason,data,recorded))
  c.execute("""INSERT INTO deep_review_impact VALUES(?,?,?,?,?,?,?)
  ON CONFLICT(root_id,asset_id) DO UPDATE SET revision=excluded.revision,review_watermark=excluded.review_watermark,reason=excluded.reason,evidence=excluded.evidence,recorded_at=excluded.recorded_at""",
  (rid,aid,rev,watermark,reason,data,recorded))
 return {"affected_assets":len(reasons),"changed_sources":len(changed),"state":fallback or "STATIC_GRAPH_POTENTIAL_IMPACT","runtime_verification":"NOT_INFERRED"}

def listing(s,rid,limit=50,offset=0,history=False):
 basis=revision(s,rid);c=s.conn;limit=min(200,max(1,int(limit)));offset=max(0,int(offset))
 sql="""SELECT i.asset_id,a.path,i.revision,i.reason,i.evidence,i.recorded_at,
 (SELECT count(*) FROM deep_head h JOIN deep_unit u ON u.snapshot_id=h.snapshot_id
 JOIN deep_review_event r ON r.rowid=(SELECT max(e.rowid) FROM deep_review_event e WHERE e.unit_id=u.id)
 WHERE h.root_id=i.root_id AND h.asset_id=i.asset_id AND r.rowid<=i.review_watermark) AS historical_reviews
 FROM deep_review_impact i JOIN asset a ON a.root_id=i.root_id AND a.id=i.asset_id
 WHERE i.root_id=? AND a.status='present' ORDER BY i.revision DESC,a.path LIMIT ? OFFSET ?"""
 if history:
  sql="""SELECT i.asset_id,coalesce(json_extract(i.evidence,'$.change.path'),a.path) AS path,i.revision,i.reason,i.evidence,i.recorded_at,NULL AS historical_reviews
  FROM deep_review_impact_history i JOIN asset a ON a.root_id=i.root_id AND a.id=i.asset_id
  WHERE i.root_id=? ORDER BY i.revision DESC,i.asset_id LIMIT ? OFFSET ?"""
 rows=c.execute(sql,(rid,limit+1,offset)).fetchall()
 return {"basis_revision":basis,"items":[{**dict(r),"evidence":json.loads(r["evidence"])} for r in rows[:limit]],"next_cursor":offset+limit if len(rows)>limit else None,"runtime_verification":"NOT_INFERRED"}
