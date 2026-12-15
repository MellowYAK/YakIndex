"""Conservative root-scoped resolution of static graph endpoints.

Keep raw extractor endpoints and reasons. A manifest reference is not an
installed package or a verified runtime call. No code is imported or run.
"""
import ast,hashlib,json,posixpath,re,sys
from collections import Counter,defaultdict
from pathlib import PurePosixPath
from . import syntax_delta
from .inventory import language

VERSION="endpoint-resolution-v5"
def key(v):return re.sub(r"[^a-z0-9_]+","_",str(v).casefold()).strip("_")
def ident(kind,value):return "resolved:"+kind+":"+hashlib.sha256(value.encode()).hexdigest()[:32]
def location(e):
    m=re.search(r"(?:^|[^\w])L?(\d+)",str(e.get("source_location") or ""))
    return int(m.group(1)) if m else None
def inventory(c,rid):
    return [dict(r) for r in c.execute("SELECT id,ecosystem,scope,name FROM project_record WHERE root_id=? AND kind='dependency' AND state='CURRENT' ORDER BY ecosystem,scope,name,id",(rid,))]
def manifest_fingerprint(c,rid):
    records=[dict(r) for r in c.execute("SELECT id,ecosystem,scope,name,fingerprint FROM project_record WHERE root_id=? AND kind='dependency' AND state='CURRENT' ORDER BY ecosystem,scope,name,id",(rid,))]
    return hashlib.sha256(json.dumps(records,sort_keys=True).encode()).hexdigest()

def resolve(c,rid,snapshot,included,nodes,edges):
    node_by_id={n["id"]:n for n in nodes};by_path=defaultdict(list);by_label=defaultdict(list)
    for n in nodes:
        if n.get("source_file"):by_path[n["source_file"]].append(n)
        by_label[key(n.get("label",n["id"]))].append(n)
    paths=set(included);deps=inventory(c,rid);by_package=defaultdict(list)
    for d in deps:by_package[(d["ecosystem"],key(d["name"]))].append(d)
    parsed={};call_trees={};counts=Counter();unresolved=set();original=0
    def read_imports(path):
        if path in parsed:return parsed[path]
        result=[]
        if path not in paths:parsed[path]=result;return result
        try:
            data=(snapshot/path).read_bytes()
            if len(data)>2_000_000:parsed[path]=result;return result
            if language(path)=="Python":
                tree=ast.parse(data)
                for n in ast.walk(tree):
                    if isinstance(n,ast.Import):
                        for x in n.names:
                            result.append({"start":n.lineno,"end":n.end_lineno,"module":x.name,"level":0,"symbol":None,"names":[x.name,x.name.split(".")[0],x.asname or x.name]})
                    elif isinstance(n,ast.ImportFrom):
                        mod=n.module or ""
                        if mod:
                            result.append({"start":n.lineno,"end":n.end_lineno,"module":mod,"level":n.level,"symbol":None,"module_reference":True,"names":[mod,"."*n.level+mod]})
                        for x in n.names:
                            mod=n.module or "";full=(mod+"." if mod else "")+x.name
                            result.append({"start":n.lineno,"end":n.end_lineno,"module":mod,"level":n.level,"symbol":x.name,"names":[mod,full,x.name,x.asname or x.name,"."*n.level+mod]})
            elif language(path)=="C#":
                from tree_sitter import Parser
                spec=syntax_delta.grammar_spec(path)
                if spec:
                    _,module,entry=spec;tree=Parser(syntax_delta.grammar(module,entry)).parse(data)
                    if not tree.root_node.has_error:
                        stack=[tree.root_node]
                        while stack:
                            n=stack.pop()
                            if n.type=="using_directive":
                                value=data[n.start_byte:n.end_byte].decode("utf-8")
                                # Namespace imports only; aliases/static imports remain unresolved.
                                match=re.fullmatch(r"\s*(?:global\s+)?using\s+([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*;",value)
                                if match:
                                    name=match.group(1)
                                    result.append({"start":n.start_point.row+1,"end":n.end_point.row+1,"module":name,"level":0,"symbol":None,"names":[name]})
                            stack.extend(n.named_children)
            elif language(path) in {"JavaScript","TypeScript"}:
                from tree_sitter import Parser
                spec=syntax_delta.grammar_spec(path)
                if spec:
                    _,module,entry=spec;tree=Parser(syntax_delta.grammar(module,entry)).parse(data)
                    if not tree.root_node.has_error:
                        stack=[tree.root_node]
                        while stack:
                            n=stack.pop()
                            if n.type in {"import_statement","export_statement","import_declaration"}:
                                src=n.child_by_field_name("source")
                                if src is not None:
                                    value=data[src.start_byte:src.end_byte].decode("utf-8")
                                    if len(value)>1 and value[0] in "\"'" and value[-1]==value[0]:
                                        name=value[1:-1]
                                        parts=name.split("/")
                                        package="/".join(parts[:2]) if name.startswith("@") else parts[0]
                                        names=[name,PurePosixPath(name).name,package,"ref_"+name,"ref_"+package]
                                        if name.startswith("."):
                                            target=posixpath.normpath(posixpath.join(posixpath.dirname(path),name))
                                            if target in paths and PurePosixPath(target).suffix.lower() in {".css",".scss",".sass",".less"}:
                                                names.append("ref:stylesheet:"+target)
                                        result.append({"start":n.start_point.row+1,"end":n.end_point.row+1,"module":name,"level":0,"symbol":None,"names":names})
                            stack.extend(n.named_children)
        except (OSError,UnicodeError,SyntaxError,ValueError,TypeError,ImportError,AttributeError,RecursionError):pass
        parsed[path]=result;return result
    def module_paths(path,rec):
        mod=rec["module"];symbol=rec.get("symbol")
        if language(path)=="Python":
            suffix=mod.replace(".","/")
            possible=[]
            if rec["level"]:
                base=PurePosixPath(path).parent
                for _ in range(rec["level"]-1):base=base.parent
                if symbol and symbol!="*":
                    q=base/suffix/symbol;possible.extend([str(q)+".py",str(q/"__init__.py")])
                q=base/suffix;possible.extend([str(q)+".py",str(q/"__init__.py")])
                return sorted(set(possible)&paths)
            choices=[suffix+".py",suffix+"/__init__.py"] if suffix else []
            if suffix and symbol and symbol!="*":choices.extend([suffix+"/"+symbol+".py",suffix+"/"+symbol+"/__init__.py"])
            return sorted(p for p in paths if any(p==q or p.endswith("/"+q) for q in choices))
        if mod.startswith("."):
            q=posixpath.normpath(posixpath.join(posixpath.dirname(path),mod))
            choices=[q]+[q+x for x in (".ts",".tsx",".js",".jsx",".mjs",".cjs",".json")]+[q+"/index"+x for x in (".ts",".tsx",".js",".jsx")]
            return sorted(set(choices)&paths)
        return []
    def add_node(kind,value,label,path=None,**extra):
        nid=ident(kind,value)
        if nid not in node_by_id:
            n={"id":nid,"label":label,"source_file":path or "","file_type":"code" if path else "external","resolution_kind":kind,**extra}
            node_by_id[nid]=n;nodes.append(n)
        return nid
    def local_node(path,symbol):
        if symbol and symbol!="*":
            found=[n for n in by_path[path] if n.get("label")==symbol or n.get("label","").endswith("."+symbol)]
            if len(found)==1:return found[0]["id"],"LOCAL_SYMBOL_REFERENCE"
            # Import can denote a binding whose declaration the extractor omitted.
            if len(found)>1:return None,"AMBIGUOUS_LOCAL_SYMBOL"
        return add_node("local_module",path,PurePosixPath(path).name,path),"LOCAL_MODULE_REFERENCE"
    def resolve_import(e,raw,path):
        line=location(e)
        candidates=[r for r in read_imports(path) if line is not None and r["start"]<=line<=r["end"] and key(raw) in {key(x) for x in r["names"] if x}]
        # A from-import extractor often emits one edge to the module, not each member.
        module_candidates=[r for r in candidates if r.get("module_reference") and key(raw)==key(r["module"])]
        if module_candidates:candidates=module_candidates
        unique={json.dumps(x,sort_keys=True):x for x in candidates}
        if len(unique)!=1:
            return None,("AMBIGUOUS_IMPORT" if unique else "IMPORT_BINDING_UNRESOLVED"),{}
        rec=next(iter(unique.values()))
        return resolve_record(path,rec)
    def resolve_record(path,rec):
        matches=module_paths(path,rec);mod=rec["module"]
        evidence={"source_file":path,"start":rec["start"],"end":rec["end"],"module":mod,"symbol":rec["symbol"],"relative_level":rec["level"]}
        if len(matches)==1:
            n,reason=local_node(matches[0],rec["symbol"])
            return n,reason,{**evidence,"target_path":matches[0]}
        if len(matches)>1:return None,"AMBIGUOUS_LOCAL_MODULE",{**evidence,"candidate_paths":matches[:50],"candidate_count":len(matches)}
        if rec["level"] or mod.startswith("."):return None,"LOCAL_MODULE_NOT_FOUND",evidence
        lang=language(path)
        if lang=="Python":
            pkg=mod.split(".")[0]
            if pkg in sys.stdlib_module_names:
                return add_node("standard_library","python:"+mod,mod,ecosystem="python",module=mod,stdlib_reference_python=".".join(map(str,sys.version_info[:2]))),"STANDARD_LIBRARY",evidence
            eco="python"
        elif lang in {"JavaScript","TypeScript"}:
            if mod.startswith("node:"):
                return add_node("external_module","node:"+mod,mod,ecosystem="node",module=mod),"EXPLICIT_RUNTIME_MODULE",evidence
            parts=mod.split("/");pkg="/".join(parts[:2]) if mod.startswith("@") else parts[0];eco="npm"
        elif lang=="C#":
            # A using directive proves a declared namespace reference, not assembly
            # availability or the runtime binding of any member.
            return add_node("declared_namespace","csharp:"+mod,mod,ecosystem="dotnet",module=mod),"DECLARED_NAMESPACE",evidence
        else:return None,"IMPORT_BINDING_UNRESOLVED",evidence
        found=by_package.get((eco,key(pkg)),[])
        if eco=="npm":
            found=[x for x in found if x["name"]==pkg and (x["scope"]=="." or path.startswith(x["scope"].rstrip("/")+"/"))]
        else:found=[x for x in found if key(x["name"])==key(pkg) and (x["scope"]=="." or path.startswith(x["scope"].rstrip("/")+"/"))]
        if found:
            ids=[x["id"] for x in found]
            return add_node("declared_dependency",eco+":"+pkg+":"+":".join(ids),pkg,ecosystem=eco,dependency_ids=ids,module=mod),"MANIFEST_DEPENDENCY",{**evidence,"dependency_ids":ids}
        return None,"UNOBSERVED_EXTERNAL_IMPORT",evidence
    def python_local_call(e,raw,path):
        # A unique, unconditional module declaration with no other lexical binding
        # is strong static evidence. Never infer instance or dynamic dispatch.
        if language(path)!="Python" or location(e) is None:return None,None,{}
        if path not in call_trees:
            try:
                data=(snapshot/path).read_bytes()
                call_trees[path]=ast.parse(data) if len(data)<=2_000_000 else None
            except (OSError,SyntaxError,ValueError,UnicodeError,RecursionError):call_trees[path]=None
        tree=call_trees[path]
        if tree is None:return None,None,{}
        line=location(e)
        calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.lineno<=line<=n.end_lineno and key(raw)==key(n.func.id)]
        if len(calls)!=1:return None,None,{}
        name=calls[0].func.id
        declarations=[n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name]
        if len(declarations)!=1:return None,None,{}
        decl=declarations[0]
        # Conservatively reject every possible alternate lexical binding, wildcard
        # import, rebinding, or explicit dynamic namespace operation in this module.
        for n in ast.walk(tree):
            if n is decl:continue
            if isinstance(n,ast.Name) and n.id==name and isinstance(n.ctx,(ast.Store,ast.Del)):return None,None,{}
            if isinstance(n,ast.arg) and n.arg==name:return None,None,{}
            if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and n.name==name:return None,None,{}
            if isinstance(n,ast.alias) and (n.name=="*" or (n.asname or n.name.split(".")[0])==name):return None,None,{}
            if isinstance(n,(ast.ExceptHandler,ast.MatchAs,ast.MatchStar)) and n.name==name:return None,None,{}
            if isinstance(n,ast.MatchMapping) and n.rest==name:return None,None,{}
            if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id in {"exec","eval","globals","locals","setattr","delattr"}:return None,None,{}
        found=[n for n in by_path[path] if n.get("label")==name or n.get("label","").endswith("."+name)]
        if len(found)!=1:return None,None,{"candidate_node_ids":[x["id"] for x in found[:50]],"candidate_count":len(found)}
        return found[0]["id"],"PYTHON_LEXICAL_MODULE_BINDING",{"source_file":path,"call_line":calls[0].lineno,"declaration_line":decl.lineno,"symbol":name,"binding":"UNIQUE_UNSHADOWED_MODULE_FUNCTION"}
    def imported_call(e,raw,path):
        if language(path)!="Python" or location(e) is None:return None,None,{}
        if path not in call_trees:
            try:
                data=(snapshot/path).read_bytes()
                call_trees[path]=ast.parse(data) if len(data)<=2_000_000 else None
            except (OSError,SyntaxError,ValueError,UnicodeError,RecursionError):call_trees[path]=None
        tree=call_trees[path]
        if tree is None:return None,None,{}
        line=location(e);calls=[]
        for n in ast.walk(tree):
            if not isinstance(n,ast.Call) or not n.lineno<=line<=n.end_lineno:continue
            f=n.func;parts=[]
            while isinstance(f,ast.Attribute):parts.insert(0,f.attr);f=f.value
            if not isinstance(f,ast.Name):continue
            base=f.id;full=".".join([base,*parts])
            if key(raw) not in {key(base),key(full)}:continue
            calls.append((base,parts,n.lineno,n.end_lineno,full))
        if not calls or len({x[0] for x in calls})!=1:return None,None,{}
        base=calls[0][0]
        if key(raw)!=key(base) and len({x[4] for x in calls})!=1:return None,None,{}
        bindings=[]
        for n in tree.body:
            if not isinstance(n,(ast.Import,ast.ImportFrom)) or n.lineno>=line:continue
            for alias in n.names:
                bound=alias.asname or (alias.name.split(".")[0] if isinstance(n,ast.Import) else alias.name)
                if bound!=base:continue
                if isinstance(n,ast.Import):
                    # import a.b without alias binds a, not a.b.
                    mod=alias.name if alias.asname else alias.name.split(".")[0]
                    rec={"module":mod,"symbol":None,"level":0,"start":n.lineno,"end":n.end_lineno}
                else:rec={"module":n.module or "","symbol":alias.name,"level":n.level,"start":n.lineno,"end":n.end_lineno}
                bindings.append((n,alias,rec))
        if len(bindings)!=1:return None,None,{}
        imp,alias,rec=bindings[0]
        for n in ast.walk(tree):
            if isinstance(n,ast.Name) and n.id==base and isinstance(n.ctx,(ast.Store,ast.Del)):return None,None,{}
            if isinstance(n,ast.arg) and n.arg==base:return None,None,{}
            if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and n.name==base:return None,None,{}
            if isinstance(n,ast.alias) and n is not alias and (n.name=="*" or (n.asname or n.name.split(".")[0])==base):return None,None,{}
            if isinstance(n,(ast.ExceptHandler,ast.MatchAs,ast.MatchStar)) and n.name==base:return None,None,{}
            if isinstance(n,ast.MatchMapping) and n.rest==base:return None,None,{}
            if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id in {"exec","eval","globals","locals"}:return None,None,{}
        # A narrow direct from-import call identifies a static declaration, not runtime dispatch.
        if isinstance(imp,ast.ImportFrom) and rec["symbol"]!="*" and len(calls)==1 and not calls[0][1]:
            matches=module_paths(path,rec)
            if len(matches)==1 and matches[0]!=path:
                target_path=matches[0];name=rec["symbol"]
                if target_path not in call_trees:
                    try:
                        data=(snapshot/target_path).read_bytes()
                        call_trees[target_path]=ast.parse(data) if len(data)<=2_000_000 else None
                    except (OSError,SyntaxError,ValueError,UnicodeError,RecursionError):call_trees[target_path]=None
                target_tree=call_trees[target_path]
                decls=[n for n in target_tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name] if target_tree else []
                if len(decls)==1:
                    decl=decls[0];ambiguous=bool(decl.decorator_list)
                    for n in ast.walk(target_tree):
                        if n is decl:continue
                        if isinstance(n,ast.Name) and n.id==name and isinstance(n.ctx,(ast.Store,ast.Del)):ambiguous=True
                        if isinstance(n,ast.arg) and n.arg==name:ambiguous=True
                        if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and n.name==name:ambiguous=True
                        if isinstance(n,ast.alias) and (n.name=="*" or (n.asname or n.name.split(".")[0])==name):ambiguous=True
                        if isinstance(n,(ast.ExceptHandler,ast.MatchAs,ast.MatchStar)) and n.name==name:ambiguous=True
                        if isinstance(n,ast.MatchMapping) and n.rest==name:ambiguous=True
                        if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id in {"exec","eval","globals","locals","setattr","delattr"}:ambiguous=True
                    found=[n for n in by_path[target_path] if n.get("label")==name or n.get("label","").endswith("."+name)]
                    if not ambiguous and len(found)==1:
                        return found[0]["id"],"PYTHON_STATIC_IMPORTED_FUNCTION",{"source_file":path,"target_path":target_path,"symbol":name,"call_line":calls[0][2],"declaration_line":decl.lineno,"source_sha256":included[path]["sha256"],"target_sha256":included[target_path]["sha256"],"binding":base,"granularity":"STATIC_DECLARATION_NOT_RUNTIME"}
        # A qualified extractor endpoint is not equivalent to a module reference.
        # Only resolve a raw module/binding endpoint, retain specific methods as gaps.
        if key(raw)!=key(base):return None,None,{}
        target,reason,evidence=resolve_record(path,rec)
        if not target:return None,None,evidence
        return target,"PYTHON_IMPORTED_BINDING",{**evidence,"binding":base,"call_expressions":sorted({x[4] for x in calls})[:50],"call_line":line,"reference_reason":reason,"granularity":"IMPORT_BINDING_NOT_METHOD"}
    for e in edges:
        resolution={}
        for side in ("source","target"):
            raw=e[side]
            if raw in node_by_id:continue
            original+=1;path=e.get("source_file") or (node_by_id.get(e["source"]) or {}).get("source_file") or ""
            n=None;details={"source_file":path,"source_location":e.get("source_location")}
            relation=str(e.get("relation","")).lower()
            if side=="target" and relation in {"imports","import","imports_from"} and path in paths:
                n,reason,details=resolve_import(e,raw,path)
            elif side=="target" and relation in {"calls","call","invokes","uses"}:
                if path in paths:
                    n,reason,binding=python_local_call(e,raw,path)
                    if not n:
                        n,reason,extra=imported_call(e,raw,path);binding.update(extra)
                else:binding={}
                details.update(binding)
                if not n:
                    candidates=[x for x in by_label.get(key(raw),[]) if x.get("source_file")==path]
                    reason="DYNAMIC_OR_UNBOUND_CALL" if not candidates else "LOCAL_BINDING_REQUIRES_REVIEW"
                    details["candidate_node_ids"]=[x["id"] for x in candidates[:50]];details["candidate_count"]=len(candidates)
            elif path not in paths:reason="SOURCE_CONTEXT_UNAVAILABLE"
            else:reason="STATIC_ENDPOINT_UNRESOLVED"
            resolution[side]={"raw_id":raw,"state":"RESOLVED_STATIC" if n else "UNRESOLVED","reason":reason,"evidence":details}
            counts[reason]+=1
            if n:e[side]=n
            else:unresolved.add(raw)
        if resolution:e["resolution"]=resolution
    ids=set(node_by_id)
    unresolved_edges=sum(e["source"] not in ids or e["target"] not in ids for e in edges)
    return {"resolver":VERSION,"original_missing_endpoint_occurrences":original,"resolved_endpoint_occurrences":original-sum(1 for e in edges for x in e.get("resolution",{}).values() if x["state"]=="UNRESOLVED"),"unresolved_edge_count":unresolved_edges,"unresolved_distinct_endpoints":len(unresolved),"resolution_reasons":dict(counts),"runtime_verification":"NOT_INFERRED"}

def listing(s,rid,limit=100,offset=0,unresolved=True):
    s.root(rid);limit=min(200,max(1,int(limit)));offset=max(0,int(offset));c=s.conn
    sql="SELECT ordinal,source,target,relation,data FROM graph_edge WHERE root_id=? AND json_type(data,'$.resolution')='object'"
    if unresolved:sql+=" AND EXISTS(SELECT 1 FROM json_each(data,'$.resolution') j WHERE json_extract(j.value,'$.state')='UNRESOLVED')"
    total=c.execute("SELECT count(*) FROM ("+sql+")",(rid,)).fetchone()[0]
    items=[]
    for r in c.execute(sql+" ORDER BY ordinal LIMIT ? OFFSET ?",(rid,limit,offset)):
        d=dict(r);d["resolution"]=json.loads(d.pop("data")).get("resolution",{});items.append(d)
    from .graph import resolution_summary
    return {"items":items,"total":total,"next_cursor":offset+limit if offset+limit<total else None,"summary":resolution_summary(c,rid),"runtime_verification":"NOT_INFERRED"}
