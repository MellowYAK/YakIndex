"""Incremental exhaustive syntax inventory and explicit per-unit semantic review."""
import ast,hashlib,json,os,unicodedata
from collections import Counter
from pathlib import Path
from . import recovery,syntax_delta,semantic_delta
from .workspace import uid,now

SCHEMA=(
    "CREATE TABLE deep_snapshot(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),asset_id TEXT NOT NULL REFERENCES asset(id),sha256 TEXT NOT NULL,path TEXT NOT NULL,parser TEXT NOT NULL,state TEXT NOT NULL,reason TEXT,unit_count INTEGER NOT NULL,created_at TEXT NOT NULL)",
    "CREATE TABLE deep_head(root_id TEXT NOT NULL REFERENCES root(id),asset_id TEXT NOT NULL REFERENCES asset(id),snapshot_id TEXT NOT NULL REFERENCES deep_snapshot(id),PRIMARY KEY(root_id,asset_id))",
    "CREATE TABLE deep_unit(id TEXT PRIMARY KEY,snapshot_id TEXT NOT NULL REFERENCES deep_snapshot(id),ordinal INTEGER NOT NULL,kind TEXT NOT NULL,syntax_kind TEXT NOT NULL,name TEXT NOT NULL,start_line INTEGER NOT NULL,end_line INTEGER NOT NULL,start_col INTEGER NOT NULL,end_col INTEGER NOT NULL,parent_id TEXT,branch_role TEXT NOT NULL,fingerprint TEXT NOT NULL,UNIQUE(snapshot_id,ordinal))",
    "CREATE INDEX deep_snapshot_asset ON deep_snapshot(root_id,asset_id,sha256)",
    "CREATE TABLE deep_review_event(id TEXT PRIMARY KEY,unit_id TEXT NOT NULL REFERENCES deep_unit(id),classification TEXT NOT NULL,payload TEXT NOT NULL,actor TEXT NOT NULL,recorded_at TEXT NOT NULL)",
    "CREATE INDEX deep_review_unit ON deep_review_event(unit_id)",
)
ENGINE="deep-syntax-v3"
def bounded_setting(name,default,minimum,maximum):
    try:return min(maximum,max(minimum,int(os.environ.get(name,default))))
    except (TypeError,ValueError):return default
MAX_BYTES=bounded_setting("YAKINDEX_DEEP_MAX_BYTES",2_000_000,64_000,16_000_000)
MAX_UNITS=bounded_setting("YAKINDEX_DEEP_MAX_UNITS",100_000,1000,500_000)
MAX_NODES=bounded_setting("YAKINDEX_DEEP_MAX_NODES",250_000,1000,1_000_000)
MAX_DEPTH=bounded_setting("YAKINDEX_DEEP_MAX_DEPTH",200,40,300)
LANGS={"en","he","ru"}
CLASSIFICATIONS={"CAPABILITY","SUPPORT","TEST","NO_PRODUCT_CAPABILITY","UNCERTAIN"}
def encode(v):return json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(",",":"))
def digest(v):return hashlib.sha256(encode(v).encode("utf-8")).hexdigest()
def parser_id(path):return f"{ENGINE}:{MAX_BYTES}:{MAX_UNITS}:{MAX_NODES}:{MAX_DEPTH}:"+(semantic_delta.parser_for(path) or "manual")
def build(data,path,snapshot):
    lines=data.splitlines(keepends=True);line_count=max(1,len(lines));units=[];visited=0
    def add(kind,syntax,name,start,end,col=0,endcol=0,parent=None,role="",fp=None):
        if len(units)>=MAX_UNITS:raise OverflowError
        start=max(1,min(line_count,int(start)));end=max(start,min(line_count,int(end)))
        ident=digest([snapshot,len(units)])
        units.append((ident,snapshot,len(units),kind,syntax,str(name or "")[:240],start,end,int(col),int(endcol),parent,role,fp or hashlib.sha256(b"".join(lines[start-1:end])).hexdigest()))
        return ident
    def manual(reason):
        units.clear();p=add("MODULE","manual",Path(path).name,1,line_count)
        # Bound the inventory without silently dropping the rest of the file.
        stride=max(100,(line_count+MAX_UNITS-2)//(MAX_UNITS-1))
        for start in range(1,line_count+1,stride):add("MANUAL_RANGE","source_range","",start,min(line_count,start+stride-1),parent=p)
        return "UNKNOWN",reason,units
    try:data.decode("utf-8-sig",errors="strict")
    except UnicodeError:return manual("SOURCE_ENCODING_UNSUPPORTED")
    root=add("MODULE","module",Path(path).name,1,line_count)
    def guard(depth):
        nonlocal visited
        visited+=1
        if visited>MAX_NODES or depth>MAX_DEPTH:raise OverflowError
    if semantic_delta.parser_for(path)==semantic_delta.PARSER:
        try:tree=ast.parse(data)
        except (SyntaxError,ValueError,UnicodeError,RecursionError):tree=None
        if tree is not None:
            def span(n):return (getattr(n,"lineno",1),getattr(n,"end_lineno",getattr(n,"lineno",1)) or 1,getattr(n,"col_offset",0),getattr(n,"end_col_offset",0) or 0)
            def arm(n,role,children,parent):
                children=[children] if isinstance(children,ast.AST) else children or []
                loc=[span(ch) for ch in children if hasattr(ch,"lineno")]
                a,b,x,y=span(n)
                if loc:a,b,x,y=loc[0][0],loc[-1][1],loc[0][2],loc[-1][3]
                return add("BRANCH",type(n).__name__,"",a,b,x,y,parent,role,digest([role,[ast.dump(ch,include_attributes=False) for ch in children]]))
            def visit(n,parent,scope=(),depth=0):
                guard(depth);cls=type(n).__name__;p=parent
                decision=isinstance(n,(ast.If,ast.For,ast.AsyncFor,ast.While,ast.Try,ast.TryStar,ast.Match,ast.IfExp,ast.BoolOp,ast.comprehension,ast.With,ast.AsyncWith,ast.Assert))
                if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.Lambda,ast.ClassDef)):
                    scope=(*scope,getattr(n,"name","<lambda>"))
                    p=add("CLASS" if isinstance(n,ast.ClassDef) else "FUNCTION",cls,".".join(scope),*span(n),parent=parent,fp=semantic_delta.fingerprint(n))
                elif decision or isinstance(n,(ast.stmt,ast.Call,ast.Await,ast.Yield,ast.YieldFrom)):
                    kind="DECISION" if decision else "IMPORT" if isinstance(n,(ast.Import,ast.ImportFrom)) else "CALL" if isinstance(n,ast.Call) else "STATEMENT"
                    p=add(kind,cls,"",*span(n),parent=parent,fp=semantic_delta.fingerprint(n))
                def walk(ch,x=p):visit(ch,x,scope,depth+1)
                def block(role,children,source=n):
                    x=arm(source,role,children,p)
                    for ch in children:walk(ch,x)
                if isinstance(n,ast.If):
                    walk(n.test);block("TRUE",n.body);block("FALSE",n.orelse);return
                if isinstance(n,(ast.For,ast.AsyncFor,ast.While)):
                    for field in ("target","iter","test"):
                        ch=getattr(n,field,None)
                        if ch is not None:walk(ch)
                    block("LOOP_BODY",n.body);block("LOOP_EXIT",n.orelse);arm(n,"LOOP_ZERO_ITERATIONS",[],p);return
                if isinstance(n,(ast.Try,ast.TryStar)):
                    block("TRY",n.body)
                    if n.orelse:block("ELSE",n.orelse)
                    if n.finalbody:block("FINALLY",n.finalbody)
                    for handler in n.handlers:
                        x=arm(handler,"EXCEPTION_HANDLER",handler.body,p)
                        if handler.type:walk(handler.type,x)
                        for ch in handler.body:walk(ch,x)
                    arm(n,"EXCEPTION_PROPAGATION",[],p);return
                if isinstance(n,ast.Match):
                    walk(n.subject)
                    for case in n.cases:
                        x=arm(case.pattern,"MATCH_CASE",[case.pattern,*([case.guard] if case.guard else []),*case.body],p)
                        walk(case.pattern,x)
                        if case.guard:
                            arm(case.guard,"TRUE",[],x);arm(case.guard,"FALSE",[],x);walk(case.guard,x)
                        for ch in case.body:walk(ch,x)
                    arm(n,"NO_MATCH",[],p);return
                if isinstance(n,ast.IfExp):
                    walk(n.test);block("TRUE",[n.body]);block("FALSE",[n.orelse]);return
                if isinstance(n,ast.BoolOp):
                    for i,ch in enumerate(n.values):
                        block("SHORT_CIRCUIT_OPERAND",[ch])
                        if i<len(n.values)-1:arm(ch,"SHORT_CIRCUIT_EXIT",[],p)
                    return
                if isinstance(n,ast.comprehension):
                    block("LOOP_BODY",[n.iter],n.iter);walk(n.target);arm(n.iter,"LOOP_ZERO_ITERATIONS",[],p);arm(n.iter,"LOOP_EXIT",[],p)
                    for ch in n.ifs:
                        block("FILTER_TRUE",[ch],ch);arm(ch,"FILTER_FALSE",[],p)
                    return
                if isinstance(n,ast.Assert):
                    walk(n.test);arm(n,"TRUE",[],p);block("FALSE",[n.msg] if n.msg else []);return
                if isinstance(n,(ast.Return,ast.Raise,ast.Break,ast.Continue)):
                    arm(n,cls.upper(),[],p)
                if isinstance(n,(ast.With,ast.AsyncWith)):
                    for item in n.items:walk(item)
                    block("BODY",n.body);arm(n,"EXCEPTION_PROPAGATION",[],p);return
                for ch in ast.iter_child_nodes(n):walk(ch)
            try:
                for n in tree.body:visit(n,root)
            except (OverflowError,RecursionError):return manual("PARSER_RESOURCE_LIMIT")
            return "PARSED",None,units
    spec=syntax_delta.grammar_spec(path)
    if not spec:return manual("PARSER_UNSUPPORTED")
    try:
        from tree_sitter import Parser
        lang,module,entry=spec;data=syntax_delta.parser_bytes(data,path);tree=Parser(syntax_delta.grammar(module,entry)).parse(data)
    except (ImportError,AttributeError,ValueError,TypeError,UnicodeError,LookupError,OSError):return manual("PARSER_UNAVAILABLE")
    partial=bool(tree.root_node.has_error) or semantic_delta.parser_for(path)==semantic_delta.PARSER
    branch_words=set("if else case switch match when unless conditional ternary catch except finally try loop while for guard rescue select".split())
    function_words=set("function method constructor destructor lambda closure subroutine procedure".split())
    def point(n):return n.start_point.row+1,n.end_point.row+1,n.start_point.column,n.end_point.column
    def fp(n):return hashlib.sha256(data[n.start_byte:n.end_byte]).hexdigest()
    def visit(n,parent,scope=(),depth=0):
        guard(depth);typ=n.type
        if typ in syntax_delta.COMMENTS:return
        if n.is_error or n.is_missing:
            add("MANUAL_RANGE",typ,"",*point(n),parent=parent,role="PARSER_ERROR",fp=fp(n));return
        words=set(typ.split("_"));func=bool(words&function_words);decision=bool(words&branch_words);decl=typ in syntax_delta.DECLARATIONS and not func
        logical=typ in {"binary_expression","binary_operator","logical_expression"} and any(ch.type in {"&&","||","??","and","or"} for ch in n.children)
        decision=decision or logical or typ in {"conditional_expression","conditional_operator","switch_section","match_arm"}
        func=func or typ in {"arrow_function","anonymous_function","lambda_expression","function_expression","defun","defmacro","defmethod","subprogram_body","procedure_body"}
        p=parent;name=""
        if func or decision or decl or n.named_child_count or typ.endswith("_statement") or typ in syntax_delta.CALLS or typ in syntax_delta.IMPORTS:
            kind="FUNCTION" if func else "CLASS" if decl and words&{"class","struct","interface","trait","enum","namespace","module","object","record","contract","service","protocol","actor"} else "DECISION" if decision else "IMPORT" if typ in syntax_delta.IMPORTS else "CALL" if typ in syntax_delta.CALLS else "SYNTAX"
            if func or decl:
                target=n.child_by_field_name("name") or n.child_by_field_name("declarator")
                name=data[target.start_byte:target.end_byte].decode("utf-8",errors="replace")[:120] if target is not None else "<anonymous>"
                scope=(*scope,name);name=".".join(scope)
            p=add(kind,typ,name,*point(n),parent=parent,fp=fp(n))
        for i,ch in enumerate(n.children):
            if not ch.is_named:continue
            field=n.field_name_for_child(i) or "";x=p
            if decision and (field in {"consequence","alternative","body","condition","value","handler","finally","else","case"} or set(ch.type.split("_"))&{"case","else","catch","except","finally"}):
                x=add("BRANCH",typ,"",*point(ch),parent=p,role=(field or ch.type).upper(),fp=fp(ch))
            visit(ch,x,scope,depth+1)
        if decision and words&{"if","unless","conditional","ternary"} and n.child_by_field_name("alternative") is None and not any("else" in ch.type for ch in n.named_children):
            add("BRANCH",typ,"",*point(n),parent=p,role="IMPLICIT_ALTERNATIVE")
        if decision and words&{"for","while","loop"}:
            add("BRANCH",typ,"",*point(n),parent=p,role="LOOP_EXIT")
            add("BRANCH",typ,"",*point(n),parent=p,role="LOOP_ZERO_ITERATIONS")
        if logical:
            add("BRANCH",typ,"",*point(n),parent=p,role="SHORT_CIRCUIT_EXIT")
            add("BRANCH",typ,"",*point(n),parent=p,role="SHORT_CIRCUIT_OPERAND")
        if typ in {"return_statement","break_statement","continue_statement","throw_statement","raise_statement"}:
            add("BRANCH",typ,"",*point(n),parent=p,role=typ.upper())
    try:
        for n in tree.root_node.named_children:visit(n,root)
    except (OverflowError,RecursionError):return manual("PARSER_RESOURCE_LIMIT")
    return ("UNKNOWN","PARSER_PARTIAL_RECOVERED",units) if partial else ("PARSED","GRAMMAR_STRUCTURAL_REVIEW",units)

def refresh(s,rid):
    c=s.conn;counts=Counter()
    for a in c.execute("SELECT * FROM asset WHERE root_id=? AND kind='source' AND status='present' ORDER BY path",(rid,)).fetchall():
        if not a["sha256"] or a["size"] is None:counts["UNAVAILABLE"]+=1;continue
        parser=parser_id(a["path"]);ident=digest([rid,a["id"],a["sha256"],a["path"],parser])
        if c.execute("SELECT 1 FROM deep_snapshot WHERE id=?",(ident,)).fetchone():counts["REUSED"]+=1
        else:
            try:
                if a["size"]>MAX_BYTES:
                    # Count ranges in one bounded-memory pass over the hash-bound object.
                    h=hashlib.sha256();lines=0;last=b""
                    with recovery.open_object(c,a["sha256"]) as stream:
                        while chunk:=stream.read(1024*1024):
                            h.update(chunk);lines+=chunk.count(b"\n");last=chunk[-1:]
                    if h.hexdigest()!=a["sha256"]:raise ValueError("SOURCE_HASH_MISMATCH")
                    lines=max(1,lines+(last!=b"\n"))
                    state,reason="UNKNOWN","SOURCE_SIZE_LIMIT"
                    root=digest([ident,0]);units=[(root,ident,0,"MODULE","manual",Path(a["path"]).name,1,lines,0,0,None,"",a["sha256"])]
                    stride=max(100,(lines+MAX_UNITS-2)//(MAX_UNITS-1))
                    for start in range(1,lines+1,stride):
                        end=min(lines,start+stride-1);i=len(units)
                        units.append((digest([ident,i]),ident,i,"MANUAL_RANGE","source_range","",start,end,0,0,root,"",digest([a["sha256"],start,end])))
                else:
                    with recovery.open_object(c,a["sha256"]) as stream:data=stream.read(MAX_BYTES+1)
                    if len(data)>MAX_BYTES or hashlib.sha256(data).hexdigest()!=a["sha256"]:raise ValueError("SOURCE_HASH_MISMATCH")
                    state,reason,units=build(data,a["path"],ident)
            except (OSError,ValueError):counts["SOURCE_OBJECT_UNAVAILABLE"]+=1;continue
            c.execute("INSERT INTO deep_snapshot VALUES(?,?,?,?,?,?,?,?,?,?)",(ident,rid,a["id"],a["sha256"],a["path"],parser,state,reason,len(units),now()))
            c.executemany("INSERT INTO deep_unit VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",units);counts[state]+=1
        c.execute("INSERT INTO deep_head VALUES(?,?,?) ON CONFLICT(root_id,asset_id) DO UPDATE SET snapshot_id=excluded.snapshot_id",(rid,a["id"],ident))
    return dict(counts)
CURRENT="""FROM asset a LEFT JOIN deep_head h ON h.root_id=a.root_id AND h.asset_id=a.id
LEFT JOIN deep_snapshot d ON d.id=h.snapshot_id AND d.root_id=a.root_id AND d.asset_id=a.id AND d.sha256=a.sha256 AND d.path=a.path"""
LATEST="""LEFT JOIN deep_review_event r ON r.rowid=(SELECT max(e.rowid) FROM deep_review_event e WHERE e.unit_id=u.id)"""
CONTEXT_STALE="""EXISTS(SELECT 1 FROM deep_review_impact i WHERE i.root_id=d.root_id AND i.asset_id=d.asset_id AND r.rowid<=i.review_watermark)"""
REVIEWED="""r.id IS NOT NULL AND NOT """+CONTEXT_STALE+""" AND r.classification<>'UNCERTAIN' AND (r.classification<>'CAPABILITY' OR
(json_array_length(json_extract(r.payload,'$.capability_ids'))>0 AND NOT EXISTS(SELECT 1 FROM json_each(r.payload,'$.capability_ids') j WHERE NOT EXISTS(
SELECT 1 FROM capability k JOIN capability_asset ca ON ca.capability_id=k.id WHERE k.root_id=d.root_id AND k.semantic_state='CONFIRMED' AND k.id=j.value AND ca.asset_id=d.asset_id AND ca.sha256=d.sha256))))"""
def file_states(c,rid):
    out={}
    for a in c.execute("SELECT a.id,a.sha256,a.path,d.id AS snapshot_id,d.state AS parser_state,d.reason,d.unit_count,d.parser "+CURRENT+" WHERE a.root_id=? AND a.kind='source' AND a.status='present'",(rid,)):
        v=dict(a)
        if not v["snapshot_id"] or v["parser"]!=parser_id(v["path"]):v.update(state="NOT_SCANNED",reason="SOURCE_HASH_MISSING" if not v["sha256"] else "SNAPSHOT_NOT_CURRENT",reviewed=0,units=0)
        else:v.update(state="PENDING" if v["parser_state"]=="PARSED" else "UNKNOWN",reviewed=0,units=v["unit_count"])
        out[a["id"]]=v
    sql="SELECT d.asset_id,d.id,count(*) AS n "+CURRENT+" JOIN deep_unit u ON u.snapshot_id=d.id "+LATEST+" WHERE a.root_id=? AND a.kind='source' AND a.status='present' AND "+REVIEWED+" GROUP BY d.asset_id,d.id"
    for r in c.execute(sql,(rid,)):
        v=out.get(r["asset_id"])
        if v and v["state"]!="NOT_SCANNED" and v["snapshot_id"]==r["id"]:v["reviewed"]=r["n"]
    for v in out.values():
        if v["units"]>0 and v["reviewed"]==v["units"]:
            if v["state"]=="PENDING":v["state"]="COMPLETE"
            elif v["state"]=="UNKNOWN":v["state"]="MANUAL_REVIEWED"
    return out
def report(c,rid,limit=8):
    c.create_function("deep_parser_identity",1,parser_id,deterministic=True)
    files=file_states(c,rid);states=Counter(v["state"] for v in files.values())
    kinds={r["kind"]:r["n"] for r in c.execute("SELECT u.kind,count(*) AS n "+CURRENT+" JOIN deep_unit u ON u.snapshot_id=d.id WHERE a.root_id=? AND a.kind='source' AND a.status='present' AND d.parser=deep_parser_identity(a.path) GROUP BY u.kind",(rid,))}
    context_stale=c.execute("SELECT count(*) "+CURRENT+" JOIN deep_unit u ON u.snapshot_id=d.id "+LATEST+" WHERE a.root_id=? AND a.kind='source' AND a.status='present' AND d.parser=deep_parser_identity(a.path) AND "+CONTEXT_STALE,(rid,)).fetchone()[0]
    return {"context_stale_reviews":context_stale,"files":len(files),"units":sum(v["units"] for v in files.values()),"reviewed":sum(v["reviewed"] for v in files.values()),"by_kind":kinds,"by_file_state":dict(states),"all_complete":bool(files) and states["COMPLETE"]==len(files),"gaps":[{k:v.get(k) for k in ("id","path","sha256","state","reason","units","reviewed")} for v in sorted(files.values(),key=lambda v:v["path"]) if v["state"]!="COMPLETE"][:limit],"runtime_verification":"NOT_INFERRED","scope":"STATIC_SYNTAX_AND_AUTHORIZED_SEMANTIC_REVIEW"}
def listing(s,rid,asset_id=None,pending=True,limit=50,offset=0,kind=None,query=None,locale=None):
    s.root(rid);limit=min(200,max(1,int(limit)));offset=max(0,int(offset));args=[rid];c=s.conn
    sql="SELECT u.*,a.path,a.id AS asset_id,a.sha256,d.state AS parser_state,d.reason,r.classification,r.id AS review_id,r.payload AS review,CASE WHEN "+CONTEXT_STALE+" THEN 1 ELSE 0 END AS context_stale,CASE WHEN "+REVIEWED+" THEN 1 ELSE 0 END AS reviewed "+CURRENT+" JOIN deep_unit u ON u.snapshot_id=d.id "+LATEST+" WHERE a.root_id=? AND a.kind='source' AND a.status='present'"
    if asset_id is not None:
        if not c.execute("SELECT 1 FROM asset WHERE root_id=? AND id=?",(rid,asset_id)).fetchone():raise ValueError("Asset outside scope")
        sql+=" AND a.id=?";args.append(asset_id)
    c.create_function("deep_parser_identity",1,parser_id,deterministic=True)
    c.create_function("deep_normal",1,lambda v:unicodedata.normalize("NFKC",str(v)).casefold(),deterministic=True)
    sql+=" AND d.parser=deep_parser_identity(a.path)"
    if kind:
        if kind not in {"MODULE","CLASS","FUNCTION","DECISION","BRANCH","IMPORT","CALL","STATEMENT","SYNTAX","MANUAL_RANGE"}:raise ValueError("INVALID_REVIEW_KIND")
        sql+=" AND u.kind=?";args.append(kind)
    if locale is not None and locale not in LANGS:raise ValueError("INVALID_METADATA_LOCALE")
    if query:
        if not isinstance(query,str) or len(query)>200:raise ValueError("INVALID_REVIEW_QUERY")
        # JSON text values are decoded by SQLite, including escaped Unicode.
        # Source identifiers remain searchable regardless of review language.
        sql+=" AND (instr(deep_normal(a.path),deep_normal(?))>0 OR instr(deep_normal(u.name),deep_normal(?))>0 OR instr(deep_normal(u.syntax_kind),deep_normal(?))>0 OR EXISTS(SELECT 1 FROM json_tree(r.payload,?) j WHERE j.type='text' AND instr(deep_normal(j.atom),deep_normal(?))>0) OR EXISTS(SELECT 1 FROM asset_annotation x WHERE x.root_id=a.root_id AND x.asset_id=a.id AND x.sha256=a.sha256 AND x.state='CONFIRMED' AND (instr(deep_normal(x.summary),deep_normal(?))>0 OR EXISTS(SELECT 1 FROM json_each(x.tags) j WHERE instr(deep_normal(j.value),deep_normal(?))>0) OR EXISTS(SELECT 1 FROM json_each(x.aliases) j WHERE instr(deep_normal(j.value),deep_normal(?))>0))))"
        args.extend([query,query,query,"$.localized."+locale if locale else "$.localized",query,query,query,query])
    if pending:sql+=" AND NOT coalesce(("+REVIEWED+"),0)"
    items=[]
    for r in c.execute(sql+" ORDER BY a.path,u.ordinal LIMIT ? OFFSET ?",(*args,limit+1,offset)):
        v=dict(r);v["review"]=json.loads(v["review"]) if v["review"] else None;v["title_key"]="deepKind_"+v["kind"];v["tag_keys"]=[v["title_key"]];items.append(v)
    from .semantics import revision
    return {"basis_revision":revision(s,rid),"items":items[:limit],"next_cursor":offset+limit if len(items)>limit else None,"coverage":report(c,rid,5)}
def prior_reviews(s,rid,unit_id):
    """Find exact unit fingerprint matches in prior snapshots of the same asset.
    Context may have changed, so this is a review suggestion, never current proof.
    """
    s.root(rid);c=s.conn
    unit=c.execute("SELECT u.*,d.asset_id,d.sha256,d.path,d.parser FROM deep_unit u JOIN deep_snapshot d ON d.id=u.snapshot_id WHERE d.root_id=? AND u.id=?",(rid,unit_id)).fetchone()
    if not unit:raise ValueError("Review unit outside scope")
    parent=c.execute("SELECT kind,syntax_kind,name,branch_role,fingerprint FROM deep_unit WHERE id=? AND snapshot_id=?",(unit["parent_id"],unit["snapshot_id"])).fetchone()
    rows=c.execute("""SELECT d.sha256,d.path,d.parser,d.asset_id,u.snapshot_id,u.parent_id,u.id,u.start_line,u.end_line,r.id AS review_id,r.classification,r.payload,p.kind AS parent_kind,p.syntax_kind AS parent_syntax_kind,p.name AS parent_name,p.branch_role AS parent_role,p.fingerprint AS parent_fingerprint
        FROM deep_snapshot d JOIN deep_unit u ON u.snapshot_id=d.id
        JOIN deep_review_event r ON r.rowid=(SELECT max(e.rowid) FROM deep_review_event e WHERE e.unit_id=u.id)
        LEFT JOIN deep_unit p ON p.id=u.parent_id AND p.snapshot_id=u.snapshot_id
        WHERE d.root_id=? AND (d.asset_id=? OR d.sha256=?) AND d.id<>? AND u.fingerprint=? AND u.kind=? AND u.syntax_kind=? AND u.name=? AND u.branch_role=?
        ORDER BY r.rowid DESC LIMIT 10""",(rid,unit["asset_id"],unit["sha256"],unit["snapshot_id"],unit["fingerprint"],unit["kind"],unit["syntax_kind"],unit["name"],unit["branch_role"]))
    def lineage(snapshot,parent_id):
        out=[];seen=set()
        while parent_id:
            if parent_id in seen or len(out)>=256:return None
            seen.add(parent_id)
            n=c.execute("SELECT kind,syntax_kind,name,branch_role,fingerprint,parent_id FROM deep_unit WHERE snapshot_id=? AND id=?",(snapshot,parent_id)).fetchone()
            if n is None:return None
            out.append(tuple(n)[:-1]);parent_id=n["parent_id"]
        return out
    def import_context(snapshot):
        imports=c.execute("SELECT kind,syntax_kind,name,fingerprint FROM deep_unit WHERE snapshot_id=? AND kind='IMPORT' ORDER BY ordinal LIMIT 1001",(snapshot,)).fetchall()
        if len(imports)>1000:return None
        return hashlib.sha256(json.dumps([tuple(x) for x in imports],ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    current_imports=import_context(unit["snapshot_id"])
    current_lineage=lineage(unit["snapshot_id"],unit["parent_id"])
    items=[]
    for r in rows:
        same=bool(parent and tuple(parent)==tuple(r[k] for k in ("parent_kind","parent_syntax_kind","parent_name","parent_role","parent_fingerprint"))) or (parent is None and r["parent_kind"] is None)
        ancestors=lineage(r["snapshot_id"],r["parent_id"])
        parser_match=r["parser"]==unit["parser"]
        hierarchy_match=current_lineage is not None and ancestors==current_lineage
        import_match=current_imports is not None and current_imports==import_context(r["snapshot_id"])
        items.append({**dict(r),"payload":json.loads(r["payload"]),"state":"REVIEW_REQUIRED","context_match":"EXACT_PARENT_FINGERPRINT" if same and hierarchy_match and parser_match and import_match else "PARENT_CONTEXT_CHANGED","parser_match":parser_match,"ancestor_match":hierarchy_match,"import_context_match":import_match,"same_asset":r["asset_id"]==unit["asset_id"],"same_path":r["path"]==unit["path"],"exact_source_hash":r["sha256"]==unit["sha256"],"identity_proven":False})
    from .knowledge_merge import deep_candidates
    return {"imported_items":deep_candidates(c,rid,unit),"unit_id":unit_id,"items":items,"multiple_candidates":len(items)>1,"runtime_verification":"NOT_INFERRED"}
def validate_locale(value):
    if not isinstance(value,dict) or set(value)-{"title","description","tags","aliases"}:raise ValueError("INVALID_LOCALIZED_METADATA")
    out={}
    for k,limit in (("title",240),("description",4000)):
        v=value.get(k)
        if not isinstance(v,str) or not v.strip() or len(v)>limit:raise ValueError("INVALID_LOCALIZED_METADATA")
        out[k]=v.strip()
    for k in ("tags","aliases"):
        v=value.get(k,[])
        if not isinstance(v,list) or len(v)>40 or any(not isinstance(t,str) or not t.strip() or len(t)>160 for t in v):raise ValueError("INVALID_LOCALIZED_METADATA")
        out[k]=list(dict.fromkeys(t.strip() for t in v))
    return out
def submit(s,rid,expected_revision,items,actor,batch_id=None,lease_token=None):
    from .semantics import revision
    c=s.conn
    if not isinstance(items,list) or not 1<=len(items)<=50 or not isinstance(actor,str) or not actor.strip() or len(actor)>160:raise ValueError("Invalid review batch")
    c.execute("BEGIN IMMEDIATE")
    try:
        if revision(s,rid)!=expected_revision:raise ValueError("STALE source revision")
        from . import review_queue
        review_queue.fence(c,rid,expected_revision,[i.get("unit_id") for i in items if isinstance(i,dict)],batch_id,lease_token)
        seen=set();verified=set();ids=[]
        for item in items:
            if not isinstance(item,dict) or set(item)-{"unit_id","sha256","classification","localized","capability_ids","limitations","expected_review_id"}:raise ValueError("Invalid review fields")
            ident=item.get("unit_id")
            if not isinstance(ident,str) or ident in seen:raise ValueError("Invalid review unit")
            seen.add(ident)
            row=c.execute("SELECT u.*,a.id AS asset_id,a.sha256,d.parser,a.path "+CURRENT+" JOIN deep_unit u ON u.snapshot_id=d.id WHERE a.root_id=? AND a.status='present' AND u.id=?",(rid,ident)).fetchone()
            if not row or row["sha256"]!=item.get("sha256") or row["parser"]!=parser_id(row["path"]):raise ValueError("STALE review unit")
            if row["asset_id"] not in verified:
                if recovery.inspect_file(Path(s.root(rid)["path"]).resolve(),row["path"])[0]!=row["sha256"]:raise ValueError("STALE source")
                verified.add(row["asset_id"])
            cl=item.get("classification");locales=item.get("localized");links=item.get("capability_ids",[]);limits=item.get("limitations")
            if cl not in CLASSIFICATIONS or not isinstance(locales,dict) or not locales or not set(locales)<=LANGS or not isinstance(limits,str) or not limits.strip() or len(limits)>2000:raise ValueError("Explicit localized review and limitations required")
            if not isinstance(links,list) or len(links)>30 or any(not isinstance(v,str) for v in links) or (cl=="CAPABILITY" and not links):raise ValueError("Capability references required")
            for cid in links:
                if not c.execute("SELECT 1 FROM capability k JOIN capability_asset l ON l.capability_id=k.id WHERE k.root_id=? AND k.id=? AND k.semantic_state='CONFIRMED' AND l.asset_id=? AND l.sha256=?",(rid,cid,row["asset_id"],row["sha256"])).fetchone():raise ValueError("Capability reference outside current source")
            prior=c.execute("SELECT id,payload FROM deep_review_event WHERE unit_id=? ORDER BY rowid DESC LIMIT 1",(ident,)).fetchone()
            if (prior["id"] if prior else None)!=item.get("expected_review_id"):raise ValueError("STALE unit review")
            translations=json.loads(prior["payload"]).get("localized",{}) if prior else {}
            translations.update({k:validate_locale(v) for k,v in locales.items()})
            payload={"localized":translations,"capability_ids":links,"limitations":limits,"source_sha256":row["sha256"],"runtime_verification":"NOT_INFERRED"}
            eid=uid();c.execute("INSERT INTO deep_review_event VALUES(?,?,?,?,?,?)",(eid,ident,cl,encode(payload),actor,now()));ids.append(eid)
        review_queue.finish(c,batch_id,seen)
        c.commit();return {"review_ids":ids,"recorded":len(ids),"coverage":report(c,rid,5)}
    except BaseException:c.rollback();raise
