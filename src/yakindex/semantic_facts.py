"""Source-bound lexical facts; no project execution or invented semantic claims."""
import ast,hashlib,symtable
from collections import Counter
from . import recovery,syntax_delta,inventory,deep_review
MAX_BYTES=4_000_000
MAX_FACTS=100000
MAX_NODES=250000

def extract_python(data,emit):
    tree=ast.parse(data)
    stack=[(tree,())];visited=0
    while stack:
        n,scope=stack.pop();visited+=1
        if visited>MAX_NODES:return False
        line=getattr(n,"lineno",1);end=getattr(n,"end_lineno",line) or line
        kind=type(n).__name__
        inner=scope
        if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):
            name=getattr(n,"name","<lambda>")
            emit("DECLARATION",kind,name,scope,line,end)
            inner=scope+(name,)
        elif isinstance(n,ast.Name):
            emit(type(n.ctx).__name__.upper(),kind,n.id,scope,line,end)
        elif isinstance(n,ast.arg):emit("PARAMETER",kind,n.arg,scope,line,end)
        elif isinstance(n,(ast.Import,ast.ImportFrom)):
            for a in n.names:
                name=(("."*n.level+(n.module+"." if n.module else "")) if isinstance(n,ast.ImportFrom) else "")+a.name
                emit("IMPORT",kind,name,scope,line,end,alias=a.asname)
        elif isinstance(n,ast.Call):
            if isinstance(n.func,ast.Name):name=n.func.id
            elif isinstance(n.func,ast.Attribute):name=n.func.attr
            else:name=""
            emit("CALL",kind,name,scope,line,end)
        elif isinstance(n,(ast.Global,ast.Nonlocal)):
            for name in n.names:emit("SCOPE_DIRECTIVE",kind,name,scope,line,end)
        elif isinstance(n,(ast.Return,ast.Raise,ast.Yield,ast.YieldFrom,ast.Await,ast.Break,ast.Continue)):
            emit("CONTROL_TRANSFER",kind,"",scope,line,end)
        elif isinstance(n,(ast.If,ast.IfExp,ast.For,ast.AsyncFor,ast.While,ast.Try,ast.TryStar,ast.Match,ast.BoolOp,ast.With,ast.AsyncWith,ast.comprehension)):
            emit("CONTROL_STRUCTURE",kind,"",scope,line,end)
        elif isinstance(n,ast.Attribute):emit("ATTRIBUTE",kind,n.attr,scope,line,end)
        # The compiler symbol table below establishes lexical scope, not this
        # traversal's structural ancestry (defaults/decorators differ).
        for ch in reversed(list(ast.iter_child_nodes(n))):stack.append((ch,inner))
    return True

def compiler_bindings(data,emit):
    import io,tokenize
    encoding,_=tokenize.detect_encoding(io.BytesIO(data).readline)
    table=symtable.symtable(data.decode(encoding),"<indexed-source>","exec")
    stack=[(table,())]
    while stack:
        t,scope=stack.pop()
        for v in t.get_symbols():
            flags=[k for k in ("local","global","nonlocal","free","parameter","imported","assigned","referenced","namespace","declared_global") if getattr(v,"is_"+k,lambda:False)()]
            emit("LEXICAL_BINDING",str(t.get_type()),v.get_name(),scope,t.get_lineno() or 1,t.get_lineno() or 1,flags=flags)
        stack.extend((ch,scope+(ch.get_name(),)) for ch in reversed(t.get_children()))

def extract_grammar(data,path,emit):
    spec=syntax_delta.grammar_spec(path)
    if not spec:return "PARSER_UNSUPPORTED"
    from tree_sitter import Parser
    data=syntax_delta.parser_bytes(data,path)
    tree=Parser(syntax_delta.grammar(spec[1],spec[2])).parse(data)
    stack=[(tree.root_node,())];visited=0
    while stack:
        n,scope=stack.pop();visited+=1
        if visited>MAX_NODES:return "PARSER_RESOURCE_LIMIT"
        typ=n.type
        if typ in syntax_delta.COMMENTS:continue
        line=n.start_point.row+1;end=n.end_point.row+1
        name="";inner=scope
        target=n.child_by_field_name("name") or n.child_by_field_name("declarator")
        if target is not None and target.end_byte-target.start_byte<=240:
            name=data[target.start_byte:target.end_byte].decode("utf-8","replace")
        if n.is_error or n.is_missing:emit("PARSE_GAP",typ,"",scope,line,end)
        elif typ in syntax_delta.DECLARATIONS or typ in {"arrow_function","lambda_expression","function_expression"}:
            emit("DECLARATION",typ,name,scope,line,end);inner=scope+(name or "<anonymous>",)
        elif typ in syntax_delta.IMPORTS:emit("IMPORT",typ,name,scope,line,end)
        elif typ in syntax_delta.CALLS:
            f=n.child_by_field_name("function") or n.child_by_field_name("name")
            name=data[f.start_byte:f.end_byte].decode("utf-8","replace")[:240] if f is not None and f.end_byte-f.start_byte<=240 else name
            emit("CALL",typ,name,scope,line,end)
        elif typ in syntax_delta.NAME_NODES:
            if n.end_byte-n.start_byte<=240:emit("IDENTIFIER",typ,data[n.start_byte:n.end_byte].decode("utf-8","replace"),scope,line,end)
        elif "assignment" in typ or "declarator" in typ:emit("ASSIGNMENT_SYNTAX",typ,name,scope,line,end)
        elif any(x in typ.split("_") for x in ("if","switch","match","case","try","catch","for","while","loop","return","throw","break","continue","yield","await")):emit("CONTROL_STRUCTURE",typ,"",scope,line,end)
        stack.extend((ch,inner) for ch in reversed(n.named_children))
    return "PARSER_PARTIAL_RECOVERED" if tree.root_node.has_error else None

def listing(s,rid,asset_id,sha256,limit=100,offset=0,kind=None,start_line=None,end_line=None):
    s.root(rid);c=s.conn
    a=c.execute("SELECT id,path,sha256,size FROM asset WHERE root_id=? AND id=? AND status='present' AND kind='source'",(rid,asset_id)).fetchone()
    if not a or a["sha256"]!=sha256:raise ValueError("STALE source basis")
    limit=min(200,max(1,int(limit)));offset=max(0,int(offset));rows=[];counts=Counter();matched=0;total=0
    def emit(category,syntax,name,scope,line,end,**extra):
        nonlocal matched,total
        total+=1
        if total>MAX_FACTS:raise OverflowError
        counts[category]+=1
        if kind and kind!=category or start_line is not None and end<int(start_line) or end_line is not None and line>int(end_line):return
        if offset<=matched<offset+limit:rows.append({"kind":category,"syntax_kind":syntax,"name":name,"structural_scope":list(scope),"start_line":line,"end_line":end,**extra})
        matched+=1
    reason=None
    if a["size"] is None or a["size"]>MAX_BYTES:reason="SOURCE_UNAVAILABLE_OR_LIMIT"
    else:
        try:
            with recovery.open_object(c,sha256) as f:data=f.read(MAX_BYTES+1)
            if len(data)>MAX_BYTES or hashlib.sha256(data).hexdigest()!=sha256:raise ValueError("SOURCE_HASH_MISMATCH")
            if inventory.language(a["path"])=="Python":
                try:
                    complete=extract_python(data,emit)
                except (SyntaxError,UnicodeError,ValueError):
                    reason=extract_grammar(data,a["path"],emit) or "PYTHON_AST_FAILED_PARTIAL_SYNTAX"
                else:
                    if not complete:reason="PARSER_RESOURCE_LIMIT"
                    else:
                        try:compiler_bindings(data,emit)
                        except (SyntaxError,UnicodeError,ValueError):reason="COMPILER_BINDINGS_UNAVAILABLE"
            else:reason=extract_grammar(data,a["path"],emit)
        except (OSError,ValueError):reason="SOURCE_OBJECT_UNAVAILABLE"
        except (ImportError,AttributeError,LookupError,TypeError,UnicodeError):reason="PARSER_UNAVAILABLE"
        except (OverflowError,RecursionError):reason="PARSER_RESOURCE_LIMIT"
    return {"asset_id":asset_id,"sha256":sha256,"path":a["path"],"language":inventory.language(a["path"]),"items":rows,"total":matched,"next_cursor":offset+limit if offset+limit<matched else None,"counts":dict(counts),"state":"PARTIAL" if reason else "STATIC_FACTS","reason":reason,"runtime_verification":"NOT_RUN","scope":"STRUCTURAL_AND_COMPILER_LEXICAL_FACTS"}

