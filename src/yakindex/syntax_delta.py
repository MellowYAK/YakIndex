"""Bounded local Tree-sitter syntax evidence; no project execution."""
from functools import lru_cache
from importlib import import_module, metadata
from pathlib import Path
import hashlib
from .inventory import language

GRAMMARS={
    "JavaScript":("javascript","language"),"TypeScript":("typescript","language_typescript"),
    "Go":("go","language"),"Rust":("rust","language"),"C":("c","language"),
    "C++":("cpp","language"),"C#":("c_sharp","language"),"Java":("java","language"),
    "Kotlin":("kotlin","language"),"Swift":("swift","language"),"Objective-C":("objc","language"),
    "PHP":("php","language_php"),"Ruby":("ruby","language"),"Lua":("lua","language"),
    "Shell":("bash","language"),"PowerShell":("powershell","language"),
    "Julia":("julia","language"),"Scala":("scala","language"),"Elixir":("elixir","language"),
    "Fortran":("fortran","language"),"Zig":("zig","language"),"Groovy":("groovy","language"),
    "Verilog":("verilog","language"),
    "HTML":("html","language"),"CSS":("css","language"),"Batch":("batch","language"),
}
DECLARATIONS=frozenset("""
function_definition function_declaration function_item function_signature_item
method_definition method_declaration method method_signature constructor_declaration
constructor_definition destructor_declaration local_function_statement
class_definition class_declaration class_specifier class struct_specifier struct_item
struct_declaration interface_declaration interface_definition interface_item trait_item
enum_item enum_declaration enum_specifier record_declaration union_specifier
namespace_definition namespace_declaration module module_definition module_declaration
mod_item type_alias_declaration type_declaration type_item type_spec impl_item
object_declaration protocol_declaration extension_declaration actor_declaration
singleton_method function_statement function_definition_statement subroutine
subroutine_definition function_subprogram subroutine_subprogram program
function_declaration_statement procedure_declaration package_declaration
""".split())
IMPORTS=frozenset("""import_statement import_declaration import_from_statement
import_header import_directive using_directive use_declaration use_statement
preproc_include include_statement require_statement package_clause
""".split())
CALLS=frozenset("""call_expression function_call invocation_expression
method_invocation call method_call_expression command_call call_statement
""".split())
COMMENTS=frozenset(("comment","line_comment","block_comment","documentation_comment"))
BODY_FIELDS=("body","block","value")
NAME_FIELDS=("name","declarator","identifier","type","pattern","left")
NAME_NODES=frozenset(("identifier","type_identifier","field_identifier","property_identifier",
    "simple_identifier","constant","name","namespace_name","qualified_identifier",
    "qualified_name","scoped_identifier","operator_name","destructor_name"))
MAX_NODES=250000
MAX_DEPTH=200

def grammar_spec(path):
    lang=language(path)
    spec=GRAMMARS.get(lang)
    ext=Path(path).suffix.lower()
    if lang=="TypeScript" and ext==".tsx":spec=("typescript","language_tsx")
    if lang=="Shell" and ext in {".fish",".zsh"}:return None
    if lang=="CSS" and ext!=".css":return None
    if lang=="C" and ext==".h":lang="C/C++ header";spec=("cpp","language")
    if lang=="Objective-C" and ext==".mm":return None
    if not spec:return None
    return lang,*spec

@lru_cache(maxsize=64)
def parser_identity(lang,module,entry):
    try:
        return "tree-sitter:"+lang+":"+module+":"+entry+":"+metadata.version("tree-sitter")+":"+metadata.version("tree-sitter-"+module.replace("_","-"))+":syntax-v1"
    except metadata.PackageNotFoundError:return None

def identity(path):
    spec=grammar_spec(path)
    ident=parser_identity(*spec) if spec else None
    return ident+":batch-line-normalization-v1" if ident and spec[0]=="Batch" else ident

def parser_bytes(data,path):
    # Only the parser input is normalized. Every original logical source line is
    # retained, including CRCRLF as two line breaks; original hashes remain unchanged.
    if language(path)!="Batch":return data
    return b"\n".join(data.splitlines())+(b"\n" if data.endswith((b"\r",b"\n")) else b"")

@lru_cache(maxsize=64)
def grammar(module,entry):
    from tree_sitter import Language
    return Language(getattr(import_module("tree_sitter_"+module),entry)())

def digest(*parts):
    h=hashlib.sha256()
    for part in parts:
        if isinstance(part,str):part=part.encode("utf-8")
        h.update(len(part).to_bytes(8,"big"));h.update(part)
    return h.hexdigest()

def parse(data,path):
    from tree_sitter import Parser
    spec=grammar_spec(path)
    if not spec:return {"state":"UNKNOWN","reason":"PARSER_UNSUPPORTED","symbols":{}}
    lang,module,entry=spec
    try:
        data.decode("utf-8","strict")
        data=parser_bytes(data,path)
        tree=Parser(grammar(module,entry)).parse(data)
    except (ImportError,AttributeError,ValueError,TypeError,UnicodeError):
        return {"state":"UNKNOWN","reason":"PARSER_UNAVAILABLE_OR_ENCODING","symbols":{}}
    root=tree.root_node
    if root.has_error:return {"state":"UNKNOWN","reason":"PARSER_FAILED","symbols":{}}
    symbols={};ambiguous=set();imports=[];calls=[];unmapped=0;visited=0
    def raw(n):return data[n.start_byte:n.end_byte]
    def short(n):
        v=raw(n)
        return v.decode("utf-8") if len(v)<=240 else None
    def find_name(n,depth=0):
        if n is None or depth>16:return None
        if n.type in NAME_NODES or n.type in {"word","function_name","alias"}:return short(n)
        for field in NAME_FIELDS:
            child=n.child_by_field_name(field)
            if child is not None:
                v=find_name(child,depth+1)
                if v:return v
        for child in n.named_children:
            if child.type in NAME_NODES or child.type in {"word","function_name","alias"}:
                v=short(child)
                if v:return v
        return None
    def declaration(n):
        nonlocal unmapped
        if n==root:return None,None
        if lang=="Elixir" and n.type=="call":
            target=n.child_by_field_name("target")
            keyword=short(target) if target is not None else None
            if keyword in {"defmodule","defprotocol","defimpl","def","defp","defmacro","defmacrop","defguard","defguardp"}:
                args=next((a for a in n.named_children if a.type=="arguments"),None)
                head=args.named_children[0] if args is not None and args.named_children else None
                name=find_name(head.child_by_field_name("target") if head is not None and head.type=="call" else head)
                if not name:unmapped+=1
                return name,n
        if lang=="Fortran" and n.type in {"function","subroutine","module","program"}:
            header=next((a for a in n.named_children if a.type in {"function_statement","subroutine_statement","module_statement","program_statement"}),None)
            name=find_name(header)
            if not name:unmapped+=1
            return name,n
        if lang=="Fortran" and n.type in {"function_statement","subroutine_statement","module_statement","program_statement"}:
            return None,None
        if n.type=="variable_declarator":
            v=n.child_by_field_name("value")
            if v is not None and v.type in {"arrow_function","function_expression","class"}:
                return find_name(n),v
        if n.type not in DECLARATIONS:return None,None
        name=find_name(n)
        if not name and lang=="Julia":
            header=next((a for a in n.named_children if a.type=="signature"),None)
            if header is not None and header.named_children:name=find_name(header.named_children[0])
        if not name and lang=="Verilog":
            header=next((a for a in n.named_children if a.type.endswith("_header")),None)
            name=find_name(header)
        if not name:
            unmapped+=1
            return None,None
        if n.type in {"method_definition","method_declaration","function_item"}:
            receiver=n.child_by_field_name("receiver")
            if receiver is not None:name=(short(receiver) or "?")+"."+name
        return name,n
    def walk(n,parents=(),depth=0):
        nonlocal visited
        visited+=1
        if visited>MAX_NODES or depth>MAX_DEPTH:raise OverflowError
        if n.type in COMMENTS:return None
        name,decl=declaration(n)
        scope=(*parents,name) if name else parents
        children=[]
        for i,child in enumerate(n.children):
            fp=walk(child,scope,depth+1)
            if fp is not None:children.append((n.field_name_for_child(i) or "",fp))
        fp=digest(n.type,*(v for pair in children for v in pair)) if children else digest(n.type,raw(n) if n.child_count==0 else b"")
        if n.type in IMPORTS and len(imports)<128:
            imports.append({"kind":n.type,"start":n.start_point.row+1,"end":n.end_point.row+1,"fingerprint":fp})
        if n.type in CALLS and len(calls)<128:
            target=n.child_by_field_name("function") or n.child_by_field_name("name")
            calls.append({"target":short(target) if target is not None else None,"start":n.start_point.row+1})
        if name:
            key=".".join(scope)
            body=next((b for field in BODY_FIELDS if (b:=decl.child_by_field_name(field)) is not None),None)
            end=body.start_byte if body is not None else decl.end_byte
            # Signature includes exact header bytes: conservative on formatting changes.
            sig=digest(n.type,data[n.start_byte:end])
            if key in symbols:ambiguous.add(key)
            symbols[key]={"kind":n.type,"start":n.start_point.row+1,"end":n.end_point.row+1,
                          "signature":sig,"fingerprint":fp,"parents":list(parents)}
        return fp
    try:module_fp=walk(root)
    except (OverflowError,RecursionError):return {"state":"UNKNOWN","reason":"PARSER_RESOURCE_LIMIT","symbols":{}}
    return {"state":"PARSED","symbols":symbols,"ambiguous":sorted(ambiguous),
            "module_fingerprint":module_fp,"imports":imports,"call_hints":calls,
            "unmapped_declarations":unmapped,"language":lang,
            "symbol_coverage":"PARTIAL_STATIC_SYNTAX","parser_scope_assumption":"CPP_GRAMMAR_FOR_AMBIGUOUS_HEADER" if lang=="C/C++ header" else None,"runtime_verification":"NOT_RUN"}
