"""Local, hash-bound symbol delta. Static evidence only, never runtime approval."""
import ast
import hashlib
import json
import sys
from . import recovery, syntax_delta
from .inventory import language

PARSER = "python-ast:" + ".".join(map(str, sys.version_info[:2])) + ":v4"
MAX_BYTES = 2_000_000
SCHEMA = (
    """CREATE TABLE symbol_snapshot(root_id TEXT NOT NULL REFERENCES root(id),sha256 TEXT NOT NULL,parser TEXT NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(root_id,sha256,parser))""",
    """CREATE TABLE semantic_delta(root_id TEXT NOT NULL REFERENCES root(id),revision INTEGER NOT NULL,asset_id TEXT NOT NULL REFERENCES asset(id),payload TEXT NOT NULL,PRIMARY KEY(root_id,revision,asset_id))""",
    """CREATE INDEX semantic_delta_asset ON semantic_delta(root_id,asset_id,revision)""",
)

def encode(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"))

def fingerprint(node):
    return hashlib.sha256(ast.dump(node,include_attributes=False).encode()).hexdigest()

def python_shape(body):
    # Names/literal values are intentionally ignored only for candidate shape
    # matching. Actual AST fingerprint still preserves all semantic values.
    seq=[];stack=list(reversed(body))
    while stack and len(seq)<12000:
        n=stack.pop();seq.append(type(n).__name__)
        stack.extend(reversed(list(ast.iter_child_nodes(n))))
    if stack:return None,[],0
    features=sorted({hashlib.sha256(encode(seq[i:i+4]).encode()).hexdigest() for i in range(max(0,len(seq)-3))})[:128] if len(seq)>=12 else []
    return hashlib.sha256(encode(seq).encode()).hexdigest(),features,len(seq)

def parser_for(path):
    return PARSER if language(path)=="Python" else syntax_delta.identity(path)

def snapshot(c,rid,h,size,path,cache=True):
    if not h or size is None or size > MAX_BYTES:
        return {"state":"UNKNOWN","reason":"SOURCE_UNAVAILABLE_OR_LIMIT","symbols":{}}
    parser=parser_for(path)
    if not parser:
        return {"state":"UNKNOWN","reason":"PARSER_UNSUPPORTED","symbols":{}}
    row=c.execute("SELECT payload FROM symbol_snapshot WHERE root_id=? AND sha256=? AND parser=?",(rid,h,parser)).fetchone()
    if row:
        return json.loads(row[0])
    try:
        with recovery.open_object(c,h) as f:
            data=f.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES or hashlib.sha256(data).hexdigest()!=h:
            raise ValueError("SOURCE_HASH_MISMATCH")
    except (OSError,ValueError):
        # Missing objects may be repaired later; do not cache transient failures.
        return {"state":"UNKNOWN","reason":"SOURCE_OBJECT_UNAVAILABLE","symbols":{}}
    if parser!=PARSER:
        result=syntax_delta.parse(data,path)
        if cache and result["state"]=="PARSED":c.execute("INSERT OR IGNORE INTO symbol_snapshot VALUES(?,?,?,?)",(rid,h,parser,encode(result)))
        return result
    try:
        tree=ast.parse(data)
    except (SyntaxError,ValueError,UnicodeError,RecursionError):
        partial=syntax_delta.parse(data,path)
        return {**partial,"state":"UNKNOWN","reason":"PYTHON_AST_FAILED_PARTIAL_SYNTAX","fallback_parser":syntax_delta.identity(path)}
    symbols={}
    ambiguous=[]
    def walk(node,parents=()):
        for child in ast.iter_child_nodes(node):
            if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                name=".".join((*parents,child.name))
                signature=(
                    [ast.dump(child.args,include_attributes=False),
                     ast.dump(child.returns,include_attributes=False) if child.returns else None]
                    if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef))
                    else [ast.dump(x,include_attributes=False) for x in (*child.bases,*child.keywords)]
                )
                sig=hashlib.sha256(encode([type(child).__name__,signature,[ast.dump(d,include_attributes=False) for d in child.decorator_list],[ast.dump(p,include_attributes=False) for p in getattr(child,"type_params",[])]]).encode()).hexdigest()
                if name in symbols:
                    ambiguous.append(name)
                shape,features,body_size=python_shape(child.body)
                symbols[name]={"relocation_signature":sig,"shape_fingerprint":shape,"shape_features":features,"body_size":body_size,"kind":type(child).__name__,"start":min([child.lineno]+[d.lineno for d in child.decorator_list]),"end":child.end_lineno,"signature":sig,"fingerprint":fingerprint(child),"body_fingerprint":hashlib.sha256(encode([ast.dump(n,include_attributes=False) for n in child.body]).encode()).hexdigest(),"parents":list(parents)}
                walk(child,(*parents,child.name))
            else:
                walk(child,parents)
    try:
        walk(tree)
        result={"state":"PARSED","symbols":symbols,"ambiguous":sorted(set(ambiguous)),"module_fingerprint":fingerprint(tree),"language":"Python","symbol_coverage":"PARTIAL_STATIC_SYNTAX",
                "imports":[{"kind":type(n).__name__,"start":n.lineno,"fingerprint":fingerprint(n),"bindings":[{"name":a.name,"alias":a.asname} for a in n.names],"module":getattr(n,"module",None),"level":getattr(n,"level",0)} for n in ast.walk(tree) if isinstance(n,(ast.Import,ast.ImportFrom))][:128],
                "call_hints":[{"target":ast.unparse(n.func)[:240],"start":n.lineno} for n in ast.walk(tree) if isinstance(n,ast.Call)][:128]}
    except RecursionError:
        return {"state":"UNKNOWN","reason":"PARSER_DEPTH","symbols":{}}
    if cache:c.execute("INSERT OR IGNORE INTO symbol_snapshot VALUES(?,?,?,?)",(rid,h,parser,encode(result)))
    return result

def compare(c,rid,old,new,cache=True):
    def valid(row):
        return row is not None and row["status"]=="present" and bool(row["sha256"])
    def side(row):
        if not valid(row):
            return {"state":"ABSENT" if row is None or row["status"]=="deleted" else "UNKNOWN","symbols":{}}
        return snapshot(c,rid,row["sha256"],row["size"],row["path"],cache=cache)
    before,after=side(old),side(new)
    result={"old_sha256":old["sha256"] if old else None,"new_sha256":new["sha256"] if new else None,
            "old_path":old["path"] if old else None,"new_path":new["path"] if new else None,
            "parser":parser_for(new["path"] if new else old["path"]),
            "old_parser":parser_for(old["path"]) if old else None,"new_parser":parser_for(new["path"]) if new else None,"before":before["state"],"after":after["state"],"symbols":[],
            "runtime_verification":"NOT_RUN","review_required":True}
    if "UNKNOWN" in (before["state"],after["state"]):
        result.update(state="UNKNOWN",reason=before.get("reason") or after.get("reason") or "SOURCE_UNAVAILABLE",partial_symbols={"old":len(before.get("symbols",{})),"new":len(after.get("symbols",{}))})
        return result
    if old and new and before["state"]==after["state"]=="PARSED" and result["old_parser"]!=result["new_parser"]:
        result.update(state="IMPACT_REVIEW_REQUIRED",reason="PARSER_CHANGED");return result
    result["import_hints"]={"old":before.get("imports",[]),"new":after.get("imports",[])}
    result["call_hints"]={"old":before.get("call_hints",[]),"new":after.get("call_hints",[])}
    result["symbol_coverage"]="PARTIAL_STATIC_SYNTAX"
    result["unmapped_declarations"]={"old":before.get("unmapped_declarations",0),"new":after.get("unmapped_declarations",0)}
    a,b=before["symbols"],after["symbols"]
    ambiguous=set(before.get("ambiguous",[])+after.get("ambiguous",[]))
    for name in sorted(a.keys()|b.keys()):
        x,y=a.get(name),b.get(name)
        if name in ambiguous:state="UNKNOWN"
        elif not x:state="NEW"
        elif not y:state="REMOVED"
        elif x["fingerprint"]==y["fingerprint"]:state="UNCHANGED"
        else:state="CHANGED"
        result["symbols"].append({"name":name,"state":state,"old":x,"new":y,
                                  "signature_changed":bool(x and y and x["signature"]!=y["signature"])})
    # Name-independent body identity is only a candidate; lexical context can change.
    removed=[x for x in result["symbols"] if x["state"]=="REMOVED"]
    added=[x for x in result["symbols"] if x["state"]=="NEW"]
    def identity(v):
        return (v.get("kind"),v.get("relocation_signature") or v.get("signature"),v.get("body_fingerprint"))
    old_groups={};new_groups={}
    for items,side,groups in ((removed,"old",old_groups),(added,"new",new_groups)):
        for x in items:
            k=identity(x[side])
            if all(k):groups.setdefault(k,[]).append(x["name"])
    result["rename_candidates"]=[{"old":old_groups[k][0],"new":new_groups[k][0],"state":"REVIEW_REQUIRED","evidence":"UNIQUE_SIGNATURE_AND_BODY"} for k in old_groups.keys() & new_groups.keys() if len(old_groups[k])==len(new_groups[k])==1]
    result["rename_candidates"].sort(key=lambda x:(x["old"],x["new"]))
    for x in result["symbols"]:
        x["change_kind"]="SIGNATURE_CHANGED" if x["state"]=="CHANGED" and x["signature_changed"] else "BODY_OR_CONTEXT_CHANGED" if x["state"]=="CHANGED" else x["state"]
    result["path_changed"]=bool(old and new and old["path"]!=new["path"])
    if before["state"]=="ABSENT":state="NEW"
    elif after["state"]=="ABSENT":state="REMOVED"
    elif old["path"]!=new["path"]:state="IMPACT_REVIEW_REQUIRED"
    elif ambiguous or before.get("unmapped_declarations") or after.get("unmapped_declarations"):state="IMPACT_REVIEW_REQUIRED"
    elif before.get("module_fingerprint")==after.get("module_fingerprint"):
        state="UNCHANGED" if old["sha256"]==new["sha256"] else "AST_EQUIVALENT_REVIEW_REQUIRED"
    else:state="CHANGED"
    result["state"]=state
    return result

def record(s,rid,revision):
    c=s.conn
    rows=c.execute("""SELECT h.* FROM asset_history h JOIN asset a ON a.id=h.asset_id
        WHERE a.root_id=? AND h.revision=? AND h.kind='source' ORDER BY h.path""",(rid,revision)).fetchall()
    counts={}
    for row in rows:
        prior=c.execute("SELECT * FROM asset_history WHERE asset_id=? AND revision<? ORDER BY revision DESC LIMIT 1",(row["asset_id"],revision)).fetchone()
        result=compare(c,rid,prior,row)
        c.execute("INSERT OR IGNORE INTO semantic_delta VALUES(?,?,?,?)",(rid,revision,row["asset_id"],encode(result)))
        counts[result["state"]]=counts.get(result["state"],0)+1
    return {"revision":revision,"counts":counts,"parser":"VERSIONED_MULTI_LANGUAGE","runtime_verification":"NOT_RUN"}

def context(c,rid,aid,current_hash,current_path,limit=24):
    row=c.execute("SELECT revision,payload FROM semantic_delta WHERE root_id=? AND asset_id=? ORDER BY revision DESC LIMIT 1",(rid,aid)).fetchone()
    if not row:
        # Older source revisions predate the delta table. Read immutable history,
        # never infer a change from the live file or write during a read request.
        hist=c.execute("SELECT h.* FROM asset_history h JOIN asset a ON a.id=h.asset_id WHERE a.root_id=? AND h.asset_id=? ORDER BY h.revision DESC LIMIT 1",(rid,aid)).fetchone()
        if hist is None or hist["sha256"]!=current_hash or hist["path"]!=current_path:return {"state":"UNKNOWN","reason":"DELTA_NOT_CAPTURED"}
        prev=c.execute("SELECT * FROM asset_history WHERE asset_id=? AND revision<? ORDER BY revision DESC LIMIT 1",(aid,hist["revision"])).fetchone()
        result=compare(c,rid,prev,hist,cache=False);result["recomputed_from_immutable_history"]=True
        row={"revision":hist["revision"],"payload":encode(result)}
    result=json.loads(row["payload"])
    if result["new_sha256"]!=current_hash or result["new_path"]!=current_path:
        return {"state":"UNKNOWN","reason":"DELTA_BASIS_MISMATCH"}
    if result.get("parser")!=parser_for(current_path) and parser_for(current_path):
        new=c.execute("SELECT * FROM asset_history WHERE asset_id=? AND revision=?",(aid,row["revision"])).fetchone()
        old=c.execute("SELECT * FROM asset_history WHERE asset_id=? AND revision<? ORDER BY revision DESC LIMIT 1",(aid,row["revision"])).fetchone()
        if new is not None:
            result=compare(c,rid,old,new,cache=False)
            result["recomputed_from_immutable_history"]=True
    symbols=result.pop("symbols")
    changed=[x for x in symbols if x["state"]!="UNCHANGED"]
    return {**result,"revision":row["revision"],"changed_symbols":changed[:limit],
            "changed_symbol_count":len(changed),"unchanged_symbol_count":len(symbols)-len(changed),
            "truncated":len(changed)>limit}
