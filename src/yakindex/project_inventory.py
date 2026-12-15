"""Incremental, evidence-linked project inventory in the canonical SQLite store.

Only allowlisted manifest fields and local package metadata are ingested. Never
execute project commands or import project packages. Missing observations are
not evidence that software is absent. Technical extraction is local; semantic
annotations remain explicit, scoped agent work.
"""
import hashlib
import json
import os
import re
import stat
import tomllib
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from collections import defaultdict,Counter
from .workspace import now
from .graph import _checked_bytes

PARSER = 5
MAX_INPUT = 8 * 1024 * 1024
MAX_FACTS = 20000
SCHEMA = (
    """CREATE TABLE project_input(root_id TEXT NOT NULL REFERENCES root(id),
        source_key TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL,
        parser INTEGER NOT NULL, facts TEXT NOT NULL, gaps TEXT NOT NULL,
        PRIMARY KEY(root_id,source_key))""",
    """CREATE TABLE project_record(root_id TEXT NOT NULL REFERENCES root(id),
        id TEXT NOT NULL, kind TEXT NOT NULL, ecosystem TEXT NOT NULL, scope TEXT NOT NULL,
        name TEXT NOT NULL, fingerprint TEXT NOT NULL, payload TEXT NOT NULL,
        updated_at TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(root_id,id))""",
    """CREATE TABLE project_record_history(seq INTEGER PRIMARY KEY, root_id TEXT NOT NULL,
        record_id TEXT NOT NULL, revision INTEGER NOT NULL, event TEXT NOT NULL,
        fingerprint TEXT NOT NULL, payload TEXT NOT NULL, observed_at TEXT NOT NULL)""",
    """CREATE TABLE project_record_annotation(root_id TEXT NOT NULL REFERENCES root(id),
        id TEXT NOT NULL, kind TEXT NOT NULL, ecosystem TEXT NOT NULL, scope TEXT NOT NULL,
        name TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(root_id,id))""",
    "CREATE INDEX project_record_kind ON project_record(root_id,kind,state,name)",
    "CREATE INDEX project_record_history_id ON project_record_history(root_id,record_id,seq)"
)
KINDS = {"dependency","application","runtime","sdk","driver","model","build_tool","service","database","api","mcp","configuration","version"}
from . import dependency_adapters
ECOSYSTEMS = {"python","npm","go","cargo","dotnet","maven","composer","container","system","product","generic"}|dependency_adapters.ECOSYSTEMS
CLASSES = {"required","optional","development","test","runtime","build","transitive","unknown"}
NAME = re.compile(r"^[A-Za-z0-9_@][A-Za-z0-9_.@/+~-]{0,199}$")
VERSION = re.compile(r"^[A-Za-z0-9 .,*<>=!~^+|_-]{1,120}$")
VER_TOKEN = re.compile(r"v?\d+\.\d+(?:\.\d+)*(?:[A-Za-z][A-Za-z0-9.-]*|[-+][A-Za-z0-9.-]+)?")
SECRET = re.compile(r"(?i)(?:password|passwd|secret|api[_-]?key|access[_-]?token|authorization)\s*[:=]|bearer\s+|://[^/\s]+@|-----BEGIN .*PRIVATE KEY|(?:ghp_|github_pat_|sk-[A-Za-z0-9])[A-Za-z0-9_-]{12,}")

def canon(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True)
def digest(value):
    return hashlib.sha256(canon(value).encode()).hexdigest()
def valid_name(value):
    return isinstance(value,str) and NAME.fullmatch(value) and ".." not in value.split("/")
def version(value):
    return value.strip() if isinstance(value,str) and VERSION.fullmatch(value.strip()) and not SECRET.search(value) else None
def constraint(value):
    # Ranges may use NuGet/Maven interval delimiters. Reject URLs, variable
    # expressions and arbitrary text; never ingest credential-like values.
    return value.strip() if isinstance(value,str) and re.fullmatch(r"[A-Za-z0-9 .,*<>=!~^+|_()\[\]-]{1,160}",value.strip()) and not SECRET.search(value) else None

def scope_of(path):
    p=PurePosixPath(path)
    if p.parent.name=="requirements" or (p.name=="modules.txt" and p.parent.name=="vendor"):return str(p.parent.parent)
    return str(p.parent)
def normalized(name,ecosystem):
    return re.sub(r"[-_.]+","-",name.lower()) if ecosystem=="python" else name.lower() if ecosystem=="npm" else name
def ident(kind,ecosystem,scope,name):
    return digest([kind,ecosystem,scope,normalized(name,ecosystem)])
def fact(kind,eco,scope,name,**fields):
    if not valid_name(name):return None
    return {"id":ident(kind,eco,scope,name),"kind":kind,"ecosystem":eco,"scope":scope,"name":normalized(name,eco),**fields}
def known(path):
    p=PurePosixPath(path);n=p.name.lower()
    return dependency_adapters.known(path) or (n in {"pyproject.toml","requirements.lock","package.json","package-lock.json","npm-shrinkwrap.json","poetry.lock","uv.lock","pipfile","pipfile.lock","composer.json","composer.lock","pom.xml","go.mod","go.sum","packages.lock.json","directory.packages.props","cargo.toml","cargo.lock",".python-version",".node-version",".nvmrc",".tool-versions","global.json","rust-toolchain.toml",".env.example",".env.sample",".env.template","dockerfile","compose.yaml","compose.yml","docker-compose.yaml","docker-compose.yml","changelog.md","versioninfo.md","releases.json"} or
            (n.startswith("requirements") and n.endswith((".txt",".in"))) or (p.parent.name=="requirements" and n.endswith((".txt",".in"))) or n.endswith((".csproj",".fsproj",".vbproj")))

def parse(path,raw):
    p=PurePosixPath(path);n=p.name.lower();scope=scope_of(path)
    rows=[];gaps=[]
    def add(kind,eco,name,**kw):
        if len(rows)>=MAX_FACTS:
            if "input_record_limit" not in gaps:gaps.append("input_record_limit")
            return
        r=fact(kind,eco,scope,name,**kw)
        if r:rows.append(r)
        else:gaps.append("unsupported_name")
    def dep(eco,name,req=None,category="required",locked=None,dependencies=None,conditional=False,location=None,declaration_kind=None):
        v=constraint(req) if req else None
        l=version(locked) if locked else None
        if req and not v:gaps.append("unresolved_constraint")
        if locked and not l:gaps.append("unresolved_lock_version")
        add("dependency",eco,name,required_version=v,locked_version=l,dependency_class=category,
            depends_on=sorted({normalized(x,eco) for x in (dependencies or []) if valid_name(x)})[:500],
            conditional=bool(conditional),location=location,declaration_kind=declaration_kind)
    def requirement(text,category="required",locked=False):
        if not isinstance(text,str):gaps.append("unsupported_requirement");return
        core=text.strip().split(";",1)[0].strip()
        m=re.match(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)(?:\[[A-Za-z0-9_,.-]+\])?\s*(.*)$",core)
        if not m or "@" in core or "://" in core or core.startswith("-"):
            gaps.append("unresolved_requirement");return
        spec=m[2].strip()
        if " --hash=" in spec:spec=spec.split(" --hash=",1)[0].strip()
        dep("python",m[1],None if locked else spec,category,spec[2:] if locked and spec.startswith("==") else None,conditional=";" in text)
    def release(v,role):
        if isinstance(v,str) and VER_TOKEN.fullmatch(v.strip()):
            add("version","product",v.strip().lstrip("v"),version_role=role)
    text=raw.decode("utf-8-sig")
    try:
        if dependency_adapters.known(path):
            def adapter_add(kind,eco,name,**kw):
                for field in ("required_version","installed_version","locked_version"):
                    if field in kw:
                        kw[field]=version(kw[field])
                return add(kind,eco,name,**kw)
            dependency_adapters.parse(path,text,dep,adapter_add,requirement,gaps)
        elif n=="pyproject.toml":
            d=tomllib.loads(text);pr=d.get("project",{})
            release(pr.get("version"),"source_declared")
            if pr.get("requires-python"):add("runtime","python","python",required_version=version(pr["requires-python"]),dependency_class="runtime")
            for x in pr.get("dependencies",[]):requirement(x)
            for group,items in pr.get("optional-dependencies",{}).items():
                cls="test" if group in {"test","tests"} else "development" if group in {"dev","development"} else "optional"
                for x in items:requirement(x,cls)
            for group,items in d.get("dependency-groups",{}).items():
                for x in items:requirement(x,"test" if group in {"test","tests"} else "development")
            for x in d.get("build-system",{}).get("requires",[]):requirement(x,"build")
            poetry=d.get("tool",{}).get("poetry",{})
            release(poetry.get("version"),"source_declared")
            for k,v in poetry.get("dependencies",{}).items():
                spec=v if isinstance(v,str) else v.get("version") if isinstance(v,dict) else None
                if k=="python":add("runtime","python","python",required_version=version(spec),dependency_class="runtime")
                else:dep("python",k,spec,"optional" if isinstance(v,dict) and v.get("optional") else "required")
        elif n=="pipfile":
            d=tomllib.loads(text)
            for group,cls in (("packages","required"),("dev-packages","development")):
                for name,v in d.get(group,{}).items():
                    spec=v if isinstance(v,str) else v.get("version") if isinstance(v,dict) else None
                    conditional=isinstance(v,dict) and bool(v.get("markers") or v.get("python_version") or v.get("platform"))
                    if isinstance(v,dict) and any(k in v for k in ("git","path","file","url")):gaps.append("unresolved_requirement")
                    dep("python",name,None if spec=="*" else spec,cls,conditional=conditional)
            req=d.get("requires",{})
            v=req.get("python_full_version") or req.get("python_version")
            if isinstance(v,str) and re.fullmatch(r"\d+\.\d+(?:\.\d+)?",v):
                add("runtime","python","python",required_version="=="+v+(".*" if v.count(".")==1 else ""),dependency_class="runtime")
        elif n=="pipfile.lock":
            d=json.loads(text)
            for group,cls in (("default","required"),("develop","development")):
                for name,v in d.get(group,{}).items():
                    if not isinstance(v,dict):continue
                    spec=v.get("version")
                    locked=spec[2:] if isinstance(spec,str) and spec.startswith("==") and "*" not in spec else None
                    if spec and not locked:gaps.append("unresolved_lock_version")
                    dep("python",name,category=cls,locked=locked,conditional=bool(v.get("markers")),declaration_kind="lock")
        elif n in {"poetry.lock","uv.lock"}:
            for x in tomllib.loads(text).get("package",[]):
                dependencies=x.get("dependencies",{})
                names=list(dependencies) if isinstance(dependencies,dict) else [v.get("name") for v in dependencies if isinstance(v,dict)]
                dep("python",x.get("name"),category="transitive",locked=x.get("version"),dependencies=names)
        elif n=="requirements.lock" or n.endswith((".txt",".in")) and (n.startswith("requirements") or p.parent.name=="requirements"):
            cls="test" if "test" in n else "development" if "dev" in n else "transitive" if n.endswith(".lock") else "required"
            for line in text.replace("\\\n"," ").splitlines():
                line=line.strip()
                if not line or line.startswith("#"):continue
                requirement(line.split(" #",1)[0],cls,n.endswith(".lock"))
        elif n=="package.json":
            d=json.loads(text);release(d.get("version"),"source_declared")
            for group,cls in [("dependencies","required"),("devDependencies","development"),("optionalDependencies","optional"),("peerDependencies","runtime")]:
                for k,v in d.get(group,{}).items():dep("npm",k,v,cls,conditional=group in {"optionalDependencies","peerDependencies"})
            if d.get("engines",{}).get("node"):add("runtime","npm","node",required_version=version(d["engines"]["node"]),dependency_class="runtime")
        elif n in {"package-lock.json","npm-shrinkwrap.json"}:
            d=json.loads(text)
            for loc,x in d.get("packages",{}).items():
                if not loc or not isinstance(x,dict) or "node_modules/" not in loc:continue
                name=x.get("name") or loc.rsplit("node_modules/",1)[-1]
                dep("npm",name,category="development" if x.get("dev") else "optional" if x.get("optional") else "transitive",locked=x.get("version"),dependencies=list(x.get("dependencies",{})),location=loc if re.fullmatch(r"[A-Za-z0-9_@./+-]{1,500}",loc) and ".." not in loc.split("/") else None)
            if not d.get("packages"):
                stack=[("",d.get("dependencies",{}),0)]
                while stack:
                    parent,group,depth=stack.pop()
                    if depth>64 or len(rows)>=MAX_FACTS:
                        gaps.append("input_record_limit");break
                    if not isinstance(group,dict):continue
                    for name,x in group.items():
                        if not isinstance(x,dict) or not valid_name(name):continue
                        loc=parent+"node_modules/"+name
                        dep("npm",name,category="development" if x.get("dev") else "optional" if x.get("optional") else "transitive",locked=x.get("version"),dependencies=list(x.get("requires",{})),location=loc)
                        if x.get("dependencies"):stack.append((loc+"/",x["dependencies"],depth+1))
        elif n=="go.sum":
            # A checksum observation is not proof of the selected build list.
            for line in text.splitlines():
                parts=line.split()
                if len(parts)==3 and not parts[1].endswith("/go.mod"):
                    add("dependency","go",parts[0],dependency_class="unknown",checksum_version=version(parts[1]),observation="go_sum_checksum")
        elif n=="packages.lock.json":
            d=json.loads(text)
            for framework,group in d.get("dependencies",{}).items():
                if not isinstance(group,dict):continue
                for name,x in group.items():
                    if not isinstance(x,dict):continue
                    typ=x.get("type")
                    dep("dotnet",name,req=x.get("requested"),category="required" if typ=="Direct" else "transitive" if typ=="Transitive" else "unknown",locked=x.get("resolved"),dependencies=list(x.get("dependencies",{})),conditional=True,location=framework if isinstance(framework,str) and re.fullmatch(r"[A-Za-z0-9_.+,-]{1,120}",framework) else None)
        elif n in {"composer.json","composer.lock"}:
            d=json.loads(text)
            if n=="composer.json":
                for group,cls in (("require","required"),("require-dev","development")):
                    for name,v in d.get(group,{}).items():
                        if name=="php" or name.startswith(("ext-","lib-")):
                            add("runtime","composer",name,required_version=constraint(v),dependency_class=cls)
                        else:dep("composer",name,v,cls)
                release(d.get("version"),"source_declared")
            else:
                for group,cls in (("packages","transitive"),("packages-dev","development")):
                    for v in d.get(group,[]):
                        if isinstance(v,dict):dep("composer",v.get("name"),category=cls,locked=v.get("version"),dependencies=list(v.get("require",{})),declaration_kind="lock")
        elif n=="pom.xml":
            import xml.etree.ElementTree as ET
            if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():return [],["xml_declaration_not_supported"]
            doc=ET.fromstring(text)
            def children(node,tag):return [x for x in node if x.tag.rsplit("}",1)[-1]==tag]
            def value(node,tag):
                a=children(node,tag);return a[0].text.strip() if a and a[0].text else None
            def maven_deps(node,conditional=False,managed=False):
                for group in children(node,"dependencies"):
                    for x in children(group,"dependency"):
                        g,a=value(x,"groupId"),value(x,"artifactId")
                        if not g or not a:gaps.append("unsupported_name");continue
                        scope=value(x,"scope") or "compile"
                        cls="unknown" if managed else "optional" if value(x,"optional")=="true" else {"test":"test","runtime":"runtime","provided":"build","system":"build","compile":"required"}.get(scope,"unknown")
                        dep("maven",g+"/"+a,value(x,"version"),cls,conditional=conditional or managed,declaration_kind="managed" if managed else "direct")
            maven_deps(doc)
            for managed in children(doc,"dependencyManagement"):maven_deps(managed,managed=True)
            for profiles in children(doc,"profiles"):
                for profile in children(profiles,"profile"):maven_deps(profile,conditional=True)
            release(value(doc,"version"),"source_declared")
        elif n in {".env.example",".env.sample",".env.template"}:
            # Only identifier names are retained. Never read the actual .env.
            for line in text.splitlines():
                m=re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]{0,127})\s*=",line)
                if m:add("configuration","generic",m[1],dependency_class="unknown",observation="template_name_only")
        elif n==".tool-versions":
            for line in text.splitlines():
                parts=line.split("#",1)[0].split()
                if len(parts)!=2:continue
                name,v=parts;eco={"python":"python","nodejs":"npm","node":"npm","golang":"go","go":"go","rust":"cargo","dotnet":"dotnet","java":"maven"}.get(name)
                if eco and version(v):add("runtime",eco,{"nodejs":"node","golang":"go"}.get(name,name),required_version=v,dependency_class="runtime")
                else:gaps.append("tool_version_requires_review")
        elif n=="global.json":
            sdk=json.loads(text).get("sdk",{})
            if sdk.get("version"):
                add("sdk","dotnet","dotnet-sdk",required_version=version(sdk["version"]),dependency_class="build",conditional=bool(sdk.get("rollForward") or sdk.get("allowPrerelease")))
        elif n=="rust-toolchain.toml":
            tool=tomllib.loads(text).get("toolchain",{})
            if tool.get("channel"):add("runtime","cargo","rust",required_version=version(tool["channel"]),dependency_class="build")
            for component in tool.get("components",[]):add("build_tool","cargo",component,dependency_class="build")
        elif n in {".python-version",".node-version",".nvmrc"}:
            eco="python" if n==".python-version" else "npm"
            v=version(text.strip())
            if eco=="python" and v and re.fullmatch(r"\d+\.\d+(?:\.\d+)?",v):v="=="+v+(".*" if v.count(".")==1 else "")
            add("runtime",eco,"python" if eco=="python" else "node",required_version=v,dependency_class="runtime")
        elif n=="go.mod":
            block=False;conditional_go=any(re.match(r"^\\s*(replace|exclude)\\s",line) for line in text.splitlines())
            for line in text.splitlines():
                clean=line.strip()
                if clean.startswith("go "):add("runtime","go","go",required_version=version(clean.split()[1]),dependency_class="runtime")
                elif clean=="require (":block=True
                elif clean==")":block=False
                elif block or clean.startswith("require "):
                    parts=clean.removeprefix("require ").split()
                    if len(parts)>=2:dep("go",parts[0],req=parts[1],category="transitive" if "// indirect" in clean else "required",conditional=conditional_go)
                elif clean.startswith("replace "):gaps.append("go_replace_requires_review")
        elif n in {"cargo.toml","cargo.lock"}:
            d=tomllib.loads(text)
            if n=="cargo.lock":
                for x in d.get("package",[]):dep("cargo",x.get("name"),category="transitive",locked=x.get("version"),dependencies=[v.split()[0] for v in x.get("dependencies",[]) if isinstance(v,str) and v.split()])
            else:
                release(d.get("package",{}).get("version"),"source_declared")
                for group,cls in [("dependencies","required"),("dev-dependencies","development"),("build-dependencies","build")]:
                    for k,v in d.get(group,{}).items():dep("cargo",k,v if isinstance(v,str) else v.get("version"),"optional" if isinstance(v,dict) and v.get("optional") else cls)
        elif n=="directory.packages.props" or n.endswith((".csproj",".fsproj",".vbproj")):
            import xml.etree.ElementTree as ET
            if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():return [],["xml_declaration_not_supported"]
            for e in ET.fromstring(text).iter():
                tag=e.tag.rsplit("}",1)[-1]
                if tag=="PackageReference":dep("dotnet",e.get("Include"),e.get("Version") or next((z.text for z in e if z.tag.rsplit("}",1)[-1]=="Version"),None))
                if tag=="PackageVersion":dep("dotnet",e.get("Include") or e.get("Update"),e.get("Version") or next((z.text for z in e if z.tag.rsplit("}",1)[-1]=="Version"),None),category="unknown",conditional=True)
                if tag=="TargetFramework" and e.text:add("runtime","dotnet","dotnet",required_version=version(e.text),dependency_class="runtime")
        elif n in {"compose.yaml","compose.yml","docker-compose.yaml","docker-compose.yml"}:
            import yaml
            # Reject anchors/aliases to bound recursive or amplified YAML.
            if re.search(r"(^|\s)[&*][A-Za-z0-9_-]+",text):return [],["compose_alias_requires_review"]
            d=yaml.safe_load(text) or {}
            for k,v in d.get("services",{}).items():
                if not isinstance(v,dict):continue
                ports=[x for x in v.get("ports",[]) if isinstance(x,(str,int)) and re.fullmatch(r"[0-9.:/-]+(?:tcp|udp)?",str(x))]
                env=v.get("environment",{})
                names=list(env) if isinstance(env,dict) else [x.split("=",1)[0] for x in env if isinstance(x,str)]
                names=[x for x in names if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}",x)]
                image=v.get("image")
                # Image names, not arbitrary URLs or credentials.
                image=image if isinstance(image,str) and re.fullmatch(r"[A-Za-z0-9_./-]+(?::[A-Za-z0-9_.-]+)?",image) else None
                deps=v.get("depends_on",[])
                add("service","container",k,dependency_class="runtime",ports=ports,image=image,depends_on=sorted(x for x in deps if valid_name(x)),config_names=sorted(set(names)))
                for x in names:add("configuration","container",x,used_by=k,dependency_class="runtime")
        elif n=="dockerfile":
            for line in text.splitlines():
                m=re.match(r"^\s*FROM\s+([A-Za-z0-9_./-]+)(?::([A-Za-z0-9_.-]+))?",line,re.I)
                if m:add("runtime","container",m[1],required_version=version(m[2]),dependency_class="build")
        elif n=="releases.json":
            d=json.loads(text)
            if isinstance(d,list):
                for x in d:
                    if isinstance(x,dict):release(x.get("version"),"release_documented")
        elif n in {"changelog.md","versioninfo.md"}:
            for line in text.splitlines():
                if line.startswith("#") or re.match(r"^(?:Active preview|Development version|Installed latest preview|Publication):",line,re.I):
                    m=VER_TOKEN.search(line)
                    if m:release(m[0],"documented")
    except (ValueError,TypeError,AttributeError,KeyError,IndexError,RecursionError,ImportError):
        return [],["manifest_parse_failed"]
    except Exception:
        # Never persist parser exceptions containing source content.
        return [],["manifest_parse_failed"]
    return rows,sorted(set(gaps))[:100]

def safe_bytes(root,p,limit=MAX_INPUT):
    try:
        if not p.resolve(strict=True).is_relative_to(root):return None
        for part in [p,*p.parents]:
            if part==root:break
            st=part.lstat()
            if stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:return None
        st=p.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size>limit:return None
        with p.open("rb") as f:
            raw=f.read(limit+1)
            end=os.fstat(f.fileno())
        if len(raw)>limit or (st.st_ino,st.st_size,st.st_mtime_ns)!=(end.st_ino,end.st_size,end.st_mtime_ns):return None
        return raw
    except (OSError,ValueError):return None

def runtime_inputs(root,scopes):
    """Known local project venvs and direct node_modules metadata, never PATH execution."""
    from email.parser import BytesHeaderParser
    for scope,npm_names in sorted(scopes.items()):
        folder=root if scope=="." else root/scope
        for name in (".venv","venv"):
            env=folder/name;cfg=env/"pyvenv.cfg";raw=safe_bytes(root,cfg,65536)
            if raw is None:continue
            def parse_cfg(raw,scope=scope,env=env):
                v=None
                for line in raw.decode("utf-8","replace").splitlines():
                    if line.partition("=")[0].strip().lower()=="version":v=version(line.partition("=")[2].strip())
                r=fact("runtime","python",scope,"python",installed_version=v,location=str(env.relative_to(root)),observation="venv_metadata")
                return [r],[ ] if v else ["python_version_unobserved"]
            yield cfg,raw,parse_cfg
            dirs=[env/"Lib"/"site-packages"]
            lib=env/"lib"
            if lib.is_dir() and not lib.is_symlink():
                dirs+=list(lib.glob("python*/site-packages"))[:20]
            for site in dirs:
                try:metadata=sorted(site.glob("*.dist-info/METADATA"))[:MAX_FACTS]
                except OSError:continue
                for file in metadata:
                    raw=safe_bytes(root,file,2*1024*1024)
                    if raw is None:continue
                    def parse_meta(raw,scope=scope,site=site):
                        msg=BytesHeaderParser().parsebytes(raw);name=msg.get("Name");v=version(msg.get("Version"))
                        from packaging.requirements import Requirement,InvalidRequirement
                        names=[];requires=[];unresolved=0
                        for x in msg.get_all("Requires-Dist",[])[:1000]:
                            try:
                                req=Requirement(x)
                                target=normalized(req.name,"python");names.append(target)
                                requires.append({"name":target,"constraint":constraint(str(req.specifier)) if req.specifier else None,"conditional":req.marker is not None,"external_reference":bool(req.url),"optional_extras":bool(req.extras)})
                            except (InvalidRequirement,ValueError):unresolved+=1
                        r=fact("dependency","python",scope,name,installed_version=v,location=str(site.relative_to(root)),observation="dist_info",depends_on=sorted(set(names))[:500],requires=requires[:500],requirement_gaps=unresolved+max(0,len(requires)-500))
                        return ([r] if r else []),([] if r and v else ["package_metadata_incomplete"])
                    yield file,raw,parse_meta
        for name in sorted(npm_names)[:MAX_FACTS]:
            file=folder/"node_modules"/name/"package.json";raw=safe_bytes(root,file,1024*1024)
            if raw is None:continue
            def parse_npm(raw,scope=scope,name=name,file=file):
                try:
                    d=json.loads(raw);v=version(d.get("version"))
                    if d.get("name")!=name:return [],["npm_metadata_name_mismatch"]
                    reqs=[]
                    for group,conditional in (("dependencies",False),("peerDependencies",True),("optionalDependencies",True)):
                        for target,spec in (d.get(group) or {}).items():
                            if valid_name(target):
                                clean=constraint(spec)
                                reqs.append({"name":normalized(target,"npm"),"constraint":clean,"conditional":conditional,"external_reference":bool(spec and not clean),"optional_extras":False})
                    return [fact("dependency","npm",scope,name,installed_version=v,location=str(file.parent.relative_to(root)),observation="package_metadata",requires=reqs[:500],depends_on=sorted({r["name"] for r in reqs})[:500],requirement_gaps=max(0,len(reqs)-500))],[] if v else ["npm_version_unobserved"]
                except (ValueError,AttributeError):return [],["npm_metadata_invalid"]
            yield file,raw,parse_npm

def merge(s,rid,revision):
    c=s.conn;groups={};manual={}
    for r in c.execute("SELECT * FROM project_record_annotation WHERE root_id=?",(rid,)):
        manual[r["id"]]=dict(r)
    for source in c.execute("SELECT * FROM project_input WHERE root_id=? ORDER BY source_key",(rid,)):
        for f in json.loads(source["facts"]):
            if not f:continue
            key=f["id"]
            row=groups.setdefault(key,{k:f[k] for k in ("id","kind","ecosystem","scope","name")})
            obs={k:v for k,v in f.items() if k not in ("id","kind","ecosystem","scope","name") and v is not None}
            row.setdefault("observations",[]).append({"path":source["path"],"sha256":source["sha256"],"data":obs})
    for key,m in manual.items():
        row=groups.setdefault(key,{k:m[k] for k in ("id","kind","ecosystem","scope","name")})
        row["annotation"]=json.loads(m["data"])
    old={r["id"]:dict(r) for r in c.execute("SELECT * FROM project_record WHERE root_id=?",(rid,))}
    changes=0;at=now()
    for key,row in sorted(groups.items()):
        row.setdefault("observations",[])
        row.setdefault("annotation",{})
        row["observations"]=sorted({canon(v):v for v in row["observations"]}.values(),key=lambda v:(v["path"],canon(v["data"])))
        # Provenance hash changes alone refresh evidence without creating false semantic history.
        fp=digest({**row,"observations":[{"path":v["path"],"data":v["data"]} for v in row["observations"]]})
        prior=old.pop(key,None);payload=canon(row)
        changed=not prior or prior["fingerprint"]!=fp or prior["state"]!="CURRENT"
        if changed:changes+=1
        if changed or prior["payload"]!=payload:
            c.execute("""INSERT INTO project_record VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(root_id,id) DO UPDATE SET fingerprint=excluded.fingerprint,payload=excluded.payload,updated_at=excluded.updated_at,state=excluded.state""",
                (rid,key,row["kind"],row["ecosystem"],row["scope"],row["name"],fp,payload,at if changed else prior["updated_at"],"CURRENT"))
        if changed:c.execute("INSERT INTO project_record_history(root_id,record_id,revision,event,fingerprint,payload,observed_at) VALUES(?,?,?,?,?,?,?)",(rid,key,revision,"created" if not prior else "changed",fp,payload,at))
    for key,prior in old.items():
        if prior["state"]=="CURRENT":
            changes+=1
            c.execute("UPDATE project_record SET state='REMOVED',updated_at=? WHERE root_id=? AND id=?",(at,rid,key))
            c.execute("INSERT INTO project_record_history(root_id,record_id,revision,event,fingerprint,payload,observed_at) VALUES(?,?,?,?,?,?,?)",(rid,key,revision,"removed",prior["fingerprint"],prior["payload"],at))
    return changes

def refresh(s,rid,root,assets,revision):
    c=s.conn;cached={r["source_key"]:dict(r) for r in c.execute("SELECT * FROM project_input WHERE root_id=?",(rid,))}
    stats={"parsed":0,"reused":0,"removed_inputs":0,"record_changes":0};scopes=defaultdict(set)
    def cache(key,path,sha,reader):
        prev=cached.pop(key,None)
        if prev and prev["sha256"]==sha and prev["parser"]==PARSER and prev["path"]==path and "manifest_changed_or_unreadable" not in json.loads(prev["gaps"]):
            stats["reused"]+=1
            return json.loads(prev["facts"])
        rows,gaps=reader()
        c.execute("INSERT INTO project_input VALUES(?,?,?,?,?,?,?) ON CONFLICT(root_id,source_key) DO UPDATE SET path=excluded.path,sha256=excluded.sha256,parser=excluded.parser,facts=excluded.facts,gaps=excluded.gaps",
                  (rid,key,path,sha,PARSER,canon(rows),canon(gaps)))
        stats["parsed"]+=1
        return rows
    for a in assets:
        if not known(a["path"]):continue
        scopes[scope_of(a["path"])]
        if a["status"]!="present" or not a["sha256"] or a["size"]>MAX_INPUT:
            cache("asset:"+a["id"],a["path"],digest([a["status"],a["sha256"],a["size"]]),lambda:([],["manifest_unavailable_or_too_large"]))
            continue
        def read(a=a):
            try:return parse(a["path"],_checked_bytes(root,a))
            except (OSError,ValueError,UnicodeError):return [],["manifest_changed_or_unreadable"]
        rows=cache("asset:"+a["id"],a["path"],a["sha256"],read)
        for f in rows:
            if f and f["ecosystem"]=="npm" and f["kind"]=="dependency":scopes[f["scope"]].add(f["name"])
    for file,raw,reader in runtime_inputs(root,scopes):
        path=file.relative_to(root).as_posix()
        cache("environment:"+path,path,hashlib.sha256(raw).hexdigest(),lambda raw=raw,reader=reader:reader(raw))
    for key in cached:
        c.execute("DELETE FROM project_input WHERE root_id=? AND source_key=?",(rid,key))
        stats["removed_inputs"]+=1
    stats["record_changes"]=merge(s,rid,revision)
    return stats

def rows(s,rid,kind="",query="",limit=100,offset=0,include_removed=False,include_localized=True,scope=None):
    limit=min(20000,max(1,int(limit)));offset=max(0,int(offset));query=str(query).casefold()[:200]
    kinds=set(kind.split(",")) if kind else set()
    result=[]
    sql="SELECT * FROM project_record WHERE root_id=?";args=[rid]
    if scope is not None:sql+=" AND scope=?";args.append(scope)
    for r in s.conn.execute(sql+" ORDER BY kind,ecosystem,scope,name",args):
        if (kinds and r["kind"] not in kinds) or (not include_removed and r["state"]!="CURRENT"):continue
        p=json.loads(r["payload"])
        from .localized_metadata import present
        loc=present(s,rid,"inventory",r["id"]) if include_localized and r["state"]=="CURRENT" else {}
        if query and query not in canon(p).casefold() and query not in canon(loc).casefold():continue
        result.append({**p,"localized":loc,"fingerprint":r["fingerprint"],"updated_at":r["updated_at"],"state":r["state"]})
    return {"items":result[offset:offset+limit],"total":len(result),"next_cursor":offset+limit if offset+limit<len(result) else None}

def history(s,rid,record_id,limit=50):
    return [{**dict(r),"payload":json.loads(r["payload"])} for r in s.conn.execute("SELECT * FROM project_record_history WHERE root_id=? AND record_id=? ORDER BY seq DESC LIMIT ?",(rid,record_id,min(200,max(1,int(limit)))))]

def safe_text(value,maximum=1200):
    if not isinstance(value,str) or len(value)>maximum or SECRET.search(value) or any(ord(c)<32 for c in value):raise ValueError("Invalid text or possible secret; never record credentials")
    return value

def put(s,rid,record,expected_fingerprint=None):
    """Authorized metadata assertion, not a runtime verification."""
    if not isinstance(record,dict):raise ValueError("Invalid record")
    kind=record.get("kind");eco=record.get("ecosystem","generic");scope=record.get("scope",".");name=record.get("name")
    if kind not in KINDS or eco not in ECOSYSTEMS or not valid_name(name) or not isinstance(scope,str) or len(scope)>500 or "\\" in scope or PurePosixPath(scope).is_absolute() or ".." in PurePosixPath(scope).parts:raise ValueError("Invalid record identity")
    key=ident(kind,eco,scope,name)
    data=record.get("annotation",{})
    if not isinstance(data,dict):raise ValueError("Invalid annotation")
    clean={}
    for k,v in data.items():
        if k in {"description","role","publisher","license","lifecycle","installation_path","package_manager","system_requirements","permissions","install_instructions","update_instructions","remove_instructions","restore_instructions","known_limitations","os","compatible_version","active_version","verification_note","product_version","required_version","installed_version","version_role","build_state","publication_state","installation_state"}:
            clean[k]=safe_text(v)
        elif k=="dependency_class":
            if v not in CLASSES:raise ValueError("Invalid dependency class")
            clean[k]=v
        elif k in {"official_url","download_url"}:
            u=urlsplit(safe_text(v)); 
            if u.scheme!="https" or not u.hostname or u.username or u.password or u.query or u.fragment:raise ValueError("Only public HTTPS URLs without credentials or query strings")
            clean[k]=v
        elif k in {"depends_on_ids","capability_ids","tags","asset_ids","symbol_ids","config_names","install_argv","start_argv","stop_argv","healthcheck_argv","ports"}:
            if not isinstance(v,list) or len(v)>100:raise ValueError("Invalid list")
            clean[k]=[safe_text(x,500) for x in v]
            if k=="config_names" and not all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}",x) for x in v):raise ValueError("Configuration names only, never values")
            if k=="ports" and not all(x.isdigit() and 1<=int(x)<=65535 for x in v):raise ValueError("Invalid port")
            if k.endswith("_argv") and any(re.search(r"(?i)(?:--?(?:password|token|secret|api-key)|://[^/]+@)",x) for x in v):raise ValueError("Credentials in commands are prohibited")
        else:raise ValueError("Unsupported annotation field")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        old=c.execute("SELECT fingerprint FROM project_record WHERE root_id=? AND id=?",(rid,key)).fetchone()
        if (old["fingerprint"] if old else None)!=expected_fingerprint:raise ValueError("Record changed; reload fingerprint before updating")
        for target in clean.get("depends_on_ids",[]):
            if not c.execute("SELECT 1 FROM project_record WHERE root_id=? AND id=? AND state='CURRENT'",(rid,target)).fetchone():raise ValueError("Dependency outside current scope")
        for target in clean.get("capability_ids",[]):
            if not c.execute("SELECT 1 FROM capability WHERE root_id=? AND id=?",(rid,target)).fetchone():raise ValueError("Capability outside current scope")
        for key2,table in (("asset_ids","asset"),("symbol_ids","graph_node")):
            for target in clean.get(key2,[]):
                if not c.execute("SELECT 1 FROM "+table+" WHERE root_id=? AND id=?",(rid,target)).fetchone():raise ValueError("Reference outside current scope")
        previous=c.execute("SELECT data FROM project_record_annotation WHERE root_id=? AND id=?",(rid,key)).fetchone()
        if previous:clean={**json.loads(previous["data"]),**clean}
        clean["assertion"]="AGENT_RECORDED_NOT_RUNTIME_VERIFIED"
        c.execute("INSERT INTO project_record_annotation VALUES(?,?,?,?,?,?,?) ON CONFLICT(root_id,id) DO UPDATE SET data=excluded.data",(rid,key,kind,eco,scope,normalized(name,eco),canon(clean)))
        revision=c.execute("SELECT coalesce(max(revision),0) FROM generation WHERE root_id=?",(rid,)).fetchone()[0]
        merge(s,rid,revision);c.commit()
        r=c.execute("SELECT * FROM project_record WHERE root_id=? AND id=?",(rid,key)).fetchone()
        return {**json.loads(r["payload"]),"fingerprint":r["fingerprint"],"state":r["state"]}
    except BaseException:c.rollback();raise

def manifest(s,rid,limit=500,include_usage=True,scope=None,target_os=None,offset=0):
    limit=min(20000,max(1,int(limit)));offset=max(0,int(offset))
    if scope is not None and (not isinstance(scope,str) or not scope or len(scope)>500 or PurePosixPath(scope).is_absolute() or ".." in PurePosixPath(scope).parts or chr(92) in scope):raise ValueError("INVALID_INVENTORY_SCOPE")
    if target_os not in {None,"windows","linux","macos"}:raise ValueError("INVALID_INVENTORY_OS")
    from . import dependency_evidence
    from .localized_metadata import present
    c=s.conn;data=rows(s,rid,limit=20000,include_localized=False,scope=scope);items=data["items"];by_id={r["id"]:r for r in items}
    page_ids={r["id"] for r in items[offset:offset+limit]}
    observed=dependency_evidence.recorded_release_evidence(c,rid) if include_usage else None
    usage=dependency_evidence.usage(c,rid,{r["id"] for r in items[offset:offset+limit] if r["kind"]=="dependency"}) if include_usage else {"state":"NOT_REQUESTED","items":{},"truncated":False}
    summary=Counter()
    lookup={(r["ecosystem"],r["scope"],r["name"]):r["id"] for r in items if r["kind"] in {"dependency","service","runtime"}}
    gaps=[];edges={};entries=[]
    for r in items:
        obs=[x["data"] for x in r["observations"]];a=r["annotation"]
        required=sorted({x["required_version"] for x in obs if x.get("required_version")})
        locked=sorted({x["locked_version"] for x in obs if x.get("locked_version")})
        installed=sorted({x["installed_version"] for x in obs if x.get("installed_version")})
        installed_locations={x.get("location") for x in obs if x.get("installed_version") and x.get("location")}
        lock_locations={x.get("location") for x in obs if x.get("locked_version") and x.get("location")}
        conditional=any(x.get("conditional") for x in obs) or len(installed_locations)>1 or len(lock_locations)>1
        assessed=dependency_evidence.assessments(r["ecosystem"],required,locked,installed,conditional,r["kind"])
        if conditional:
            locations=sorted({x.get("location") for x in obs if x.get("location") and (x.get("locked_version") or x.get("installed_version"))})
            contexts=[]
            for loc in locations[:100]:
                subset=[x for x in obs if x.get("location")==loc]
                rq=sorted({x["required_version"] for x in subset if x.get("required_version")})
                lk=sorted({x["locked_version"] for x in subset if x.get("locked_version")})
                iv=sorted({x["installed_version"] for x in subset if x.get("installed_version")})
                if rq and r["ecosystem"]=="dotnet":
                    contexts.append({"location":loc,"required":rq,"locked":lk,"installed":iv,"assessment":dependency_evidence.assessments(r["ecosystem"],rq,lk,iv,False,r["kind"])})
            assessed["contexts"]=contexts
            assessed["contexts_truncated"]=len(locations)>100
        # Compare installed package requirements against observed dependency
        # versions in the same indexed scope. Do not infer runtime resolution.
        transitive=[];seen_requirements=set();transitive_gaps=0
        for observation in obs:
            transitive_gaps+=int(observation.get("requirement_gaps",0))
            for req in observation.get("requires",[]):
                key=(req["name"],req.get("constraint"),bool(req.get("conditional")),bool(req.get("external_reference")),observation.get("location"))
                if key in seen_requirements:continue
                seen_requirements.add(key)
                target=by_id.get(lookup.get((r["ecosystem"],r["scope"],req["name"])))
                target_obs=[x["data"] for x in target["observations"]] if target else []
                if r["ecosystem"]=="python" and observation.get("location"):
                    target_obs=[x for x in target_obs if x.get("location")==observation["location"]]
                target_versions=sorted({x["installed_version"] for x in target_obs if x.get("installed_version")})
                if req.get("conditional") or req.get("external_reference") or req.get("optional_extras"):
                    state="CONDITIONAL_OR_EXTERNAL_REQUIREMENT"
                elif not target_versions:state="NOT_OBSERVED"
                elif req.get("constraint"):
                    state=dependency_evidence.assessments(r["ecosystem"],[req["constraint"]],[],target_versions,len(target_versions)>1)["installed_constraints"]
                else:state="VERSION_OBSERVED_NO_CONSTRAINT"
                if len(transitive)<500:transitive.append({"name":req["name"],"required":req.get("constraint"),"installed":target_versions,"record_id":target["id"] if target else None,"state":state,"location":observation.get("location"),"runtime_verification":"NOT_RUN"})
                else:transitive_gaps+=1
        assessed["transitive_requirements"]=transitive
        assessed["transitive_gaps"]=transitive_gaps
        lock_state=assessed["lock_comparison"]
        npm_exact={v for v in required if r["ecosystem"]=="npm" and re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?",v)}
        if conditional or len(installed)>1 or len(locked)>1:state="MULTIPLE_VERSION_CONTEXTS" if installed else "NOT_OBSERVED"
        elif assessed.get("exact_conflict"):state="CONFLICTING_EXACT_REQUIREMENTS"
        elif not installed:state="NOT_OBSERVED"
        elif lock_state=="LOCK_VERSION_DIFFERS":state="LOCK_VERSION_DIFFERS"
        elif assessed["installed_constraints"]=="MATCHES_DECLARED_CONSTRAINTS":state="CONSTRAINTS_MATCHED"
        elif assessed["installed_constraints"]=="OUTSIDE_DECLARED_CONSTRAINTS":state="CONSTRAINTS_MISMATCH"
        elif len(npm_exact)==1 and len(required)==1 and installed==list(npm_exact):state="MATCHED_EXACT"
        else:state="INSTALLED_UNCHECKED"
        declared=any((x.get("required_version") or x.get("dependency_class") in {"required","optional","development","test","build","runtime"} and not x.get("observation") and not x.get("locked_version")) and x.get("declaration_kind") not in {"managed","lock"} for x in obs)
        declaration_state="DECLARED" if declared else "CONSTRAINT_ONLY" if any(x.get("declaration_kind")=="managed" for x in obs) else "NOT_RECORDED"
        evidence_states={"declaration":declaration_state,"lock":"LOCKED" if locked else "NOT_RECORDED","installation":"OBSERVED_METADATA" if installed else "NOT_OBSERVED","activation":"NOT_OBSERVED","compatibility":"UNKNOWN","verification":"NOT_OBSERVED","lock_comparison":lock_state,"conditional":conditional}
        evidence_states["installed_constraints"]=assessed["installed_constraints"]
        evidence_states["locked_constraints"]=assessed["locked_constraints"]
        if r["kind"] in {"dependency","runtime"}:
            summary["records"]+=1
            summary["declared"]+=declaration_state=="DECLARED"
            summary["locked"]+=bool(locked)
            summary["installed_metadata"]+=bool(installed)
            summary["constraints_matched"]+=assessed["installed_constraints"]=="MATCHES_DECLARED_CONSTRAINTS"
            summary["constraints_mismatch"]+=assessed["installed_constraints"]=="OUTSIDE_DECLARED_CONSTRAINTS"
            summary["lock_constraint_mismatch"]+=assessed["locked_constraints"]=="OUTSIDE_DECLARED_CONSTRAINTS"
            summary["lock_version_mismatch"]+=lock_state=="LOCK_VERSION_DIFFERS"
        if assessed["locked_constraints"]=="OUTSIDE_DECLARED_CONSTRAINTS":gaps.append({"record_id":r["id"],"kind":"lock_constraints_mismatch"})
        deps=set(a.get("depends_on_ids",[]))
        for x in obs:
            for name in x.get("depends_on",[]):
                target=lookup.get((r["ecosystem"],r["scope"],name))
                if target and target!=r["id"]:deps.add(target)
                elif not target:gaps.append({"record_id":r["id"],"kind":"unresolved_dependency","name":name})
        missing=deps-by_id.keys()
        if missing:gaps.append({"record_id":r["id"],"kind":"dependency_target_unavailable","record_ids":sorted(missing)})
        edges[r["id"]]=set(deps)
        cls=sorted({x.get("dependency_class") for x in obs if x.get("dependency_class")} | ({a["dependency_class"]} if a.get("dependency_class") else set()))
        if r["kind"] not in {"version","configuration"} and state in {"NOT_OBSERVED","VERSION_MISMATCH","CONFLICTING_EXACT_REQUIREMENTS","LOCK_VERSION_DIFFERS","INSTALLED_UNCHECKED","MULTIPLE_VERSION_CONTEXTS","CONSTRAINTS_MISMATCH"}:gaps.append({"record_id":r["id"],"kind":state.lower()})
        official=("https://pypi.org/project/"+r["name"]+"/" if r["ecosystem"]=="python" and r["kind"]=="dependency" else "https://www.npmjs.com/package/"+r["name"] if r["ecosystem"]=="npm" and r["kind"]=="dependency" else None)
        observed_active=sorted({x["active_version"] for x in obs if x.get("active_version")})
        if r["id"] not in page_ids:continue
        os_claim=a.get("os")
        # Only recognize simple explicit annotation tokens; do not discard a
        # requirement merely because the OS is unknown or an assertion differs.
        aliases={"windows":"windows","win":"windows","linux":"linux","macos":"macos","darwin":"macos","osx":"macos"}
        os_tokens=[aliases.get(t) for t in re.split(r"[,/; ]+",str(os_claim or "").casefold().strip()) if t]
        os_state="NOT_REQUESTED" if target_os is None else "UNKNOWN" if not os_tokens or None in os_tokens else "ASSERTED_MATCH" if target_os in os_tokens else "ASSERTED_OTHER_OS"
        release_links=dependency_evidence.record_release_links(r,observed) if observed is not None else {"state":"NOT_REQUESTED","items":[],"current_activation_confirmed":False}
        r["localized"]=present(s,rid,"inventory",r["id"])
        anchors=[]
        for o in r["observations"]:
            asset=c.execute("SELECT id,sha256,status FROM asset WHERE root_id=? AND path=?",(rid,o["path"])).fetchone()
            anchors.append({"path":o["path"],"sha256":o["sha256"],"asset_id":asset["id"] if asset else None,"freshness":"CURRENT" if asset and asset["status"]=="present" and asset["sha256"]==o["sha256"] else "UNCONFIRMED"})
        entries.append({**r,"target_os_state":os_state,"release_evidence":release_links,"version_assessment":assessed,"usage_evidence":usage["items"].get(r["id"],{"references":[],"reference_count":0,"truncated":False}),"evidence_states":evidence_states,"source_anchors":anchors,"active_versions":observed_active,"compatibility":"UNKNOWN","runtime_verification":"NOT_OBSERVED","external_claims":{k:a[k] for k in ("installed_version","active_version","compatible_version","verification_note") if k in a},"metadata":{k:a.get(k) for k in ("role","description","tags","license","os","installation_path","install_instructions","update_instructions","remove_instructions","restore_instructions","capability_ids","asset_ids","symbol_ids")},"required_versions":required,"locked_versions":locked,"installed_versions":installed,"dependency_classes":cls,"installation_state":state,"official_url":a.get("official_url",official),"url_evidence":"USER_ASSERTION" if a.get("official_url") else "REGISTRY_PATH_UNVERIFIED" if official else "NOT_RECORDED","depends_on_ids":sorted(deps)})
    order=[];pending={k:set(v) for k,v in edges.items()}
    while pending:
        ready=sorted(k for k,v in pending.items() if not v)
        if not ready:break
        order+=ready
        for k in ready:pending.pop(k)
        for v in pending.values():v.difference_update(ready)
    if pending:gaps.append({"kind":"dependency_cycle_or_blocked","record_ids":sorted(pending)})
    for r in c.execute("SELECT path,gaps FROM project_input WHERE root_id=?",(rid,)):
        if scope is None or scope_of(r["path"])==scope:
            for gap in json.loads(r["gaps"]):gaps.append({"kind":gap,"path":r["path"]})
    if data["total"]>len(items):gaps.append({"kind":"manifest_record_limit","total":data["total"]})
    g=c.execute("SELECT * FROM generation WHERE root_id=? ORDER BY revision DESC LIMIT 1",(rid,)).fetchone()
    return {"schema":"yakindex.installation-manifest/1","root_id":rid,"basis":dict(g) if g else None,
            "records":entries,"record_count":data["total"],"truncated":data["total"]>len(entries),
            "scope":scope,"target_os":target_os,"offset":offset,"next_cursor":offset+len(entries) if entries and offset+len(entries)<len(items) else None,
            "available_scopes":[r[0] for r in c.execute("SELECT DISTINCT scope FROM project_record WHERE root_id=? AND state='CURRENT' ORDER BY scope LIMIT 1000",(rid,))],
            "release_observations":observed["latest"] if observed else {},"release_observations_truncated":observed["truncated"] if observed else False,"evidence_summary":dict(summary),"usage_state":{k:v for k,v in usage.items() if k!="items"},"install_order":order,"gaps":gaps[:2000],"gap_count":len(gaps),
            "complete":False,"status":"OBSERVED_REQUIREMENTS_NOT_AN_INSTALLATION",
            "limitations":["Current indexed source basis only; historical release manifests are not synthesized.","PEP 440 and bounded stable SemVer constraint comparisons use recorded metadata only; unsupported ranges, external installations, active/published versions and undocumented infrastructure need explicit evidence.","Installation commands are metadata only; never executed by this inventory."]}
