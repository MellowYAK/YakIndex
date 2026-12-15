"""Non-executing manifest adapters. Dynamic declarations remain explicit gaps."""
import json,re,tomllib
from pathlib import PurePosixPath

NAMES={"pnpm-lock.yaml","yarn.lock","gemfile.lock","pubspec.yaml","pubspec.lock","package.resolved","package.swift","renv.lock","description","environment.yml","environment.yaml","conda-lock.yml","conda-lock.yaml","gradle.lockfile","build.gradle","build.gradle.kts","vcpkg.json","conanfile.txt","conan.lock","project.toml","manifest.toml","mix.lock","mix.exs"}
ECOSYSTEMS={"ruby","dart","swift","r","conda","gradle","vcpkg","conan","julia","elixir"}

def known(path):
    p=PurePosixPath(path);return p.name.casefold() in NAMES or p.as_posix().endswith("/vendor/modules.txt") or p.as_posix()=="vendor/modules.txt"

def yaml_data(text):
    import yaml
    from yaml.tokens import AnchorToken,AliasToken
    for i,t in enumerate(yaml.scan(text)):
        if i>250000 or isinstance(t,(AnchorToken,AliasToken)):raise ValueError("bounded YAML")
    return yaml.safe_load(text) or {}

def parse(path,text,dep,add,requirement,gaps):
    p=PurePosixPath(path);n=p.name.casefold()
    def unresolved(reason="dynamic_dependency_requires_review"):
        if reason not in gaps:gaps.append(reason)
    if n=="pnpm-lock.yaml":
        d=yaml_data(text)
        for loc,record in d.get("packages",{}).items():
            key=str(loc).lstrip("/")
            m=re.match(r"^(@[^/]+/[^@/]+|[^@/]+)(?:@|/)([0-9][0-9A-Za-z.+-]*)(?:[(].*)?$",key)
            if not m:unresolved("pnpm_dependency_reference_requires_review");continue
            dep("npm",m[1],category="transitive",locked=m[2],conditional=True,declaration_kind="lock")
        for loc,imp in d.get("importers",{}).items():
            if not isinstance(imp,dict):continue
            for group,cls in (("dependencies","required"),("devDependencies","development"),("optionalDependencies","optional")):
                for name,rec in (imp.get(group) or {}).items():
                    if isinstance(rec,dict):dep("npm",name,rec.get("specifier"),cls,conditional=True)
                    else:unresolved("pnpm_importer_requires_review")
    elif n=="yarn.lock":
        selectors=[];found=0
        for line in text.splitlines():
            if line and not line[0].isspace() and line.endswith(":") and not line.startswith("#"):
                selectors=re.findall(r'"([^"]+)"|([^,]+)',line[:-1])
            elif selectors and (m:=re.match(r'^  version(?::)?\s+["\']?([0-9][0-9A-Za-z.+-]*)["\']?\s*$',line)):
                for a,b in selectors:
                    selector=(a or b).strip().strip('"')
                    s=re.match(r"^(@[^/]+/[^@]+|[^@]+)@(.+)$",selector)
                    if s:
                        spec=s[2].removeprefix("npm:")
                        dep("npm",s[1],spec,category="transitive",locked=m[1],conditional=True,declaration_kind="lock");found+=1
                selectors=[]
        if not found:unresolved("yarn_lock_format_requires_review")
    elif n=="gemfile.lock":
        section=""
        for line in text.splitlines():
            if line and not line[0].isspace():section=line.strip()
            elif section=="GEM" and (m:=re.match(r"^    ([A-Za-z0-9_.-]+) \(([^)]+)\)$",line)):
                dep("ruby",m[1],category="transitive",locked=m[2],declaration_kind="lock")
            elif section=="DEPENDENCIES" and (m:=re.match(r"^  ([A-Za-z0-9_.-]+)(?: \(([^)]+)\))?[!]?$",line)):
                dep("ruby",m[1],m[2])
        if re.search(r"^(GIT|PATH)$",text,re.M):unresolved("ruby_git_path_requires_review")
    elif n in {"pubspec.yaml","pubspec.lock"}:
        d=yaml_data(text)
        if n.endswith(".yaml"):
            for group,cls in (("dependencies","required"),("dev_dependencies","development")):
                for name,v in (d.get(group) or {}).items():
                    if isinstance(v,str):dep("dart",name,v,cls)
                    elif isinstance(v,dict):
                        dep("dart",name,v.get("version"),cls,conditional=True)
                        if any(k in v for k in ("git","path","sdk","hosted")):unresolved("dart_source_requires_review")
            for name,v in (d.get("environment") or {}).items():add("runtime","dart",name,required_version=v,dependency_class="runtime")
        else:
            for name,v in (d.get("packages") or {}).items():
                if isinstance(v,dict):dep("dart",name,category="transitive",locked=v.get("version"),conditional=v.get("source")!="hosted",declaration_kind="lock")
    elif n=="package.resolved":
        d=json.loads(text);pins=d.get("pins") or d.get("object",{}).get("pins",[])
        for v in pins:
            name=v.get("identity") or v.get("package");state=v.get("state",{})
            dep("swift",name,category="transitive",locked=state.get("version"),conditional=not bool(state.get("version")),declaration_kind="lock")
            if not state.get("version"):unresolved("swift_revision_requires_review")
    elif n=="package.swift":unresolved("swift_executable_manifest_requires_review")
    elif n=="renv.lock":
        d=json.loads(text);r=d.get("R",{}).get("Version")
        if r:add("runtime","r","R",required_version=r,dependency_class="runtime")
        for name,v in d.get("Packages",{}).items():
            if isinstance(v,dict):dep("r",name,category="transitive",locked=v.get("Version"),dependencies=v.get("Requirements",[]),conditional=v.get("Source") not in {None,"Repository"},declaration_kind="lock")
    elif n=="description":
        fields={};key=None
        for line in text.splitlines():
            m=re.match(r"^([A-Za-z][A-Za-z0-9_-]*):\s*(.*)$",line)
            if m:key=m[1];fields[key]=m[2]
            elif key and line[:1].isspace():fields[key]+=" "+line.strip()
        for k,cls in (("Depends","required"),("Imports","required"),("Suggests","optional"),("LinkingTo","build")):
            for item in fields.get(k,"").split(","):
                m=re.fullmatch(r"\s*([A-Za-z0-9_.-]+)(?:\s*\(([^)]+)\))?\s*",item)
                if not m:continue
                if m[1]=="R":add("runtime","r","R",required_version=m[2],dependency_class="runtime")
                else:dep("r",m[1],m[2],cls)
    elif n in {"environment.yml","environment.yaml"}:
        d=yaml_data(text)
        for v in d.get("dependencies",[]):
            if isinstance(v,dict):
                for r in v.get("pip",[]):requirement(r)
            elif isinstance(v,str):
                m=re.fullmatch(r"([A-Za-z0-9_.-]+)\s*(.*)",v.strip())
                if m:dep("conda",m[1],m[2] or None,conditional=True)
                else:unresolved("conda_channel_or_build_requires_review")
    elif n in {"conda-lock.yml","conda-lock.yaml"}:
        d=yaml_data(text)
        for v in d.get("package",[]):
            if not isinstance(v,dict):continue
            platform=v.get("platform");loc=platform if isinstance(platform,str) and re.fullmatch(r"[A-Za-z0-9_-]{1,60}",platform) else None
            dep("python" if v.get("manager")=="pip" else "conda",v.get("name"),category="transitive",locked=v.get("version"),conditional=True,location=loc,declaration_kind="lock")
    elif n=="gradle.lockfile":
        for line in text.splitlines():
            m=re.match(r"^([A-Za-z0-9_.-]+):([A-Za-z0-9_.-]+):([^=\s]+)=(.*)$",line)
            if m:dep("gradle",m[1]+"/"+m[2],category="transitive",locked=m[3],conditional=True,declaration_kind="lock")
    elif n in {"build.gradle","build.gradle.kts"}:
        for m in re.finditer(r'\b(implementation|api|compileOnly|runtimeOnly|testImplementation|classpath)\s*[(]?\s*["\']([A-Za-z0-9_.-]+):([A-Za-z0-9_.-]+):([0-9][0-9A-Za-z.+-]*)["\']',text):
            dep("gradle",m[2]+"/"+m[3],m[4],"test" if m[1]=="testImplementation" else "build" if m[1]=="classpath" else "required",conditional=True)
        unresolved("gradle_dynamic_declarations_require_review")
    elif n=="vcpkg.json":
        d=json.loads(text)
        for v in d.get("dependencies",[]):
            if isinstance(v,str):dep("vcpkg",v)
            elif isinstance(v,dict):dep("vcpkg",v.get("name"),(">="+v["version>="]) if isinstance(v.get("version>="),str) else None,conditional=bool(v.get("platform") or v.get("features")))
        for v in d.get("overrides",[]):
            if isinstance(v,dict):dep("vcpkg",v.get("name"),v.get("version") or v.get("version-string"),conditional=True,declaration_kind="managed")
    elif n in {"conanfile.txt","conan.lock"}:
        if n=="conan.lock":
            d=json.loads(text);values=d.get("requires",[])+d.get("build_requires",[]);locked=True
        else:
            values=[];section=""
            for line in text.splitlines():
                if line.startswith("["):section=line.strip()
                elif section in {"[requires]","[tool_requires]"} and line.strip() and not line.lstrip().startswith("#"):values.append(line.strip())
            locked=False
        for x in values:
            m=re.fullmatch(r"([A-Za-z0-9_.-]+)/([0-9][0-9A-Za-z.+-]*)(?:#[0-9A-Fa-f]+(?:%[0-9.]+)?)?",x)
            if m:dep("conan",m[1],None if locked else m[2],locked=m[2] if locked else None,conditional=True)
            else:unresolved("conan_reference_requires_review")
    elif n in {"project.toml","manifest.toml"}:
        d=tomllib.loads(text)
        if n=="project.toml":
            compat=d.get("compat",{})
            for name in d.get("deps",{}):dep("julia",name,compat.get(name))
            if compat.get("julia"):add("runtime","julia","julia",required_version=compat["julia"],dependency_class="runtime")
        else:
            for name,records in d.get("deps",{}).items():
                for v in records if isinstance(records,list) else [records]:
                    if isinstance(v,dict):dep("julia",name,category="transitive",locked=v.get("version"),dependencies=v.get("deps",[]),conditional=True,declaration_kind="lock")
    elif n=="mix.lock":
        for m in re.finditer(r'(?m)^\s*"([A-Za-z0-9_.-]+)"\s*=>\s*\{:hex,\s*:[A-Za-z0-9_.-]+,\s*"([^"]+)"',text):dep("elixir",m[1],category="transitive",locked=m[2],declaration_kind="lock")
        if "{:git," in text:unresolved("elixir_git_reference_requires_review")
    elif n=="mix.exs":unresolved("elixir_executable_manifest_requires_review")
    elif n=="modules.txt":
        for line in text.splitlines():
            m=re.match(r"^# ([^\s]+) (v[0-9][0-9A-Za-z.+-]*)(?:\s|$)",line)
            if m:add("dependency","go",m[1],installed_version=m[2],dependency_class="unknown",observation="vendor_manifest",conditional="=>" in line)

