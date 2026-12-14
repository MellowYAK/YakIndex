"""Local, hash-bound symbol delta. Static evidence only, never runtime approval."""
import ast
import hashlib
import json
import sys
from . import recovery

PARSER = "python-ast:" + ".".join(map(str, sys.version_info[:2])) + ":v1"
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

def snapshot(c,rid,h,size,path):
    if not h or size is None or size > MAX_BYTES:
        return {"state":"UNKNOWN","reason":"SOURCE_UNAVAILABLE_OR_LIMIT","symbols":{}}
    if not path.lower().endswith(".py"):
        return {"state":"UNKNOWN","reason":"PARSER_UNSUPPORTED","symbols":{}}
    row=c.execute("SELECT payload FROM symbol_snapshot WHERE root_id=? AND sha256=? AND parser=?",(rid,h,PARSER)).fetchone()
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
    try:
        tree=ast.parse(data)
    except (SyntaxError,ValueError,UnicodeError,RecursionError):
        return {"state":"UNKNOWN","reason":"PARSER_FAILED","symbols":{}}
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
                symbols[name]={"kind":type(child).__name__,"start":min([child.lineno]+[d.lineno for d in child.decorator_list]),"end":child.end_lineno,"signature":sig,"fingerprint":fingerprint(child)}
                walk(child,(*parents,child.name))
            else:
                walk(child,parents)
    try:
        walk(tree)
        result={"state":"PARSED","symbols":symbols,"ambiguous":sorted(set(ambiguous)),"module_fingerprint":fingerprint(tree)}
    except RecursionError:
        return {"state":"UNKNOWN","reason":"PARSER_DEPTH","symbols":{}}
    c.execute("INSERT OR IGNORE INTO symbol_snapshot VALUES(?,?,?,?)",(rid,h,PARSER,encode(result)))
    return result

def compare(c,rid,old,new):
    def valid(row):
        return row is not None and row["status"]=="present" and bool(row["sha256"])
    def side(row):
        if not valid(row):
            return {"state":"ABSENT" if row is None or row["status"]=="deleted" else "UNKNOWN","symbols":{}}
        return snapshot(c,rid,row["sha256"],row["size"],row["path"])
    before,after=side(old),side(new)
    result={"old_sha256":old["sha256"] if old else None,"new_sha256":new["sha256"] if new else None,
            "old_path":old["path"] if old else None,"new_path":new["path"] if new else None,
            "parser":PARSER,"before":before["state"],"after":after["state"],"symbols":[],
            "runtime_verification":"NOT_RUN","review_required":True}
    if "UNKNOWN" in (before["state"],after["state"]):
        result.update(state="UNKNOWN",reason=before.get("reason") or after.get("reason") or "SOURCE_UNAVAILABLE")
        return result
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
    if before["state"]=="ABSENT":state="NEW"
    elif after["state"]=="ABSENT":state="REMOVED"
    elif old["path"]!=new["path"]:state="IMPACT_REVIEW_REQUIRED"
    elif ambiguous:state="UNKNOWN"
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
    return {"revision":revision,"counts":counts,"parser":PARSER,"runtime_verification":"NOT_RUN"}

def context(c,rid,aid,current_hash,current_path,limit=24):
    row=c.execute("SELECT revision,payload FROM semantic_delta WHERE root_id=? AND asset_id=? ORDER BY revision DESC LIMIT 1",(rid,aid)).fetchone()
    if not row:return {"state":"UNKNOWN","reason":"DELTA_NOT_CAPTURED"}
    result=json.loads(row["payload"])
    if result["new_sha256"]!=current_hash or result["new_path"]!=current_path:
        return {"state":"UNKNOWN","reason":"DELTA_BASIS_MISMATCH"}
    symbols=result.pop("symbols")
    changed=[x for x in symbols if x["state"]!="UNCHANGED"]
    return {**result,"revision":row["revision"],"changed_symbols":changed[:limit],
            "changed_symbol_count":len(changed),"unchanged_symbol_count":len(symbols)-len(changed),
            "truncated":len(changed)>limit}
