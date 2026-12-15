"""Bounded ecosystem-specific version comparisons, not dependency resolution."""
import re

MATCH="MATCHES_DECLARED_CONSTRAINTS"
OUTSIDE="OUTSIDE_DECLARED_CONSTRAINTS"
UNKNOWN="UNSUPPORTED_CONSTRAINTS"
OPS={">",">=","<","<=","=","!="}

def semver(value):
    if not isinstance(value,str):return None
    m=re.fullmatch(r"v?(0|[1-9][0-9]{0,8})[.](0|[1-9][0-9]{0,8})[.](0|[1-9][0-9]{0,8})(?:-([0-9A-Za-z.-]+))?(?:[+]([0-9A-Za-z.-]+))?",value.strip())
    if not m:return None
    pre=m[4]
    if pre:
        parts=pre.split(".")
        if any(not x or x.isdigit() and len(x)>1 and x[0]=="0" for x in parts):return None
        key=(0,tuple((0,int(x)) if x.isdigit() else (1,x) for x in parts))
    else:key=(1,())
    if m[5] and any(not x for x in m[5].split(".")):return None
    return (int(m[1]),int(m[2]),int(m[3]),key)

def stable(v):return (*v,(1,()))
def upper(v,n):
    return stable(tuple(v[i]+1 if i==n-1 else v[i] if i<n-1 else 0 for i in range(3)))

def cmp(v,op,b):
    return {">":v>b,">=":v>=b,"<":v<b,"<=":v<=b,"=":v==b,"!=":v!=b}[op]

def partial(value):
    full=semver(value)
    if full is not None:return full,3
    value=value.removeprefix("v")
    parts=value.split(".")
    if len(parts)>3:return None
    digits=[];wild=False
    for x in parts:
        if x in {"*","x","X"}:wild=True;continue
        if wild or not re.fullmatch(r"0|[1-9][0-9]{0,8}",x):return None
        digits.append(int(x))
    return stable(tuple(digits+[0]*(3-len(digits)))),len(digits)

def semver_item(op,v,n,eco,wild=False):
    if n==0:return [] if not op else None
    if op in OPS:
        if n==3:return [(op,v)]
        if op=="=":return [(">=",v),("<",upper(v,n))] if eco=="npm" else [(op,v)]
        if op=="!=":return None
        if eco=="cargo" and n<3:return None
        if op==">":return [(">=",upper(v,n))]
        if op=="<=":return [("<",upper(v,n))]
        return [(op,v)]
    if op=="^" or eco=="cargo" and not op and not wild:
        idx=next((i for i,x in enumerate(v[:3]) if x),n-1)
        return [(">=",v),("<",upper(v,idx+1))]
    if op=="~":
        top=min(n,2) if eco!="composer" else max(1,n-1)
        return [(">=",v),("<",upper(v,top))]
    if not op:
        if n==3 or eco=="composer" and not wild:return [("=",v)]
        return [(">=",v),("<",upper(v,n))]
    return None

def semver_branches(spec,eco):
    if not isinstance(spec,str) or len(spec)>160:return None
    # Aliases, VCS, workspace links, stability modifiers and branch names are
    # not version comparisons. Do not infer incompatibility.
    if any(x in spec for x in ("@",":","/","$")):return None
    if eco=="cargo" and "|" in spec:return None
    branches=[]
    for branch in re.split(r"[|]{1,2}" if eco=="composer" else r"[|]{2}",spec):
        branch=branch.strip()
        if not branch:return None
        if eco!="cargo" and (m:=re.fullmatch(r"([^ ]+) +[-] +([^ ]+)",branch)):
            a,b=partial(m[1]),partial(m[2])
            if not a or not b or not a[1] or not b[1]:return None
            checks=[(">=",a[0]),("<=",b[0])] if b[1]==3 else [(">=",a[0]),("<",upper(*b))]
        else:
            branch=re.sub(r"(>=|<=|!=|>|<|=|[~^]) +",lambda m:m[1],branch)
            if eco=="npm" and "," in branch:return None
            parts=branch.replace(","," ").split()
            if not parts or len(parts)>24:return None
            checks=[]
            for part in parts:
                m=re.fullmatch(r"(>=|<=|!=|>|<|=|[~^])?(.+)",part)
                a=partial(m[2]) if m else None
                if not a:return None
                sub=semver_item(m[1] or "",*a,eco,wild=any(x in m[2].split(".") for x in ("*","x","X")))
                if sub is None:return None
                checks.extend(sub)
        branches.append(checks)
    return branches

def semver_match(spec,value,eco):
    v=semver(value);branches=semver_branches(spec,eco)
    if v is None or branches is None:return None
    # npm/Cargo prerelease exclusion applies unless a comparator in the same
    # range explicitly admits a prerelease for that version core.
    # Composer stability is separate metadata, so avoid asserting a prerelease.
    if eco=="composer" and v[3][0]==0:return None
    def valid(branch):
        return (v[3][0]==1 or any(b[:3]==v[:3] and b[3][0]==0 for _,b in branch)) and all(cmp(v,op,b) for op,b in branch)
    return any(valid(b) for b in branches)

def numeric(value):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{1,9}(?:[.][0-9]{1,9}){0,3}",value.strip()):return None
    xs=tuple(int(x) for x in value.strip().split("."))
    return xs+(0,)*(4-len(xs))

def intervals(spec,eco):
    # Maven and NuGet share bracket notation, but bare versions have distinct
    # semantics. A Maven bare version is a recommendation, not a hard range.
    raw=spec.strip();v=numeric(raw)
    if v is not None:return [[(">=",v)]] if eco=="dotnet" else None
    if eco=="dotnet" and re.fullmatch(r"[0-9]+(?:[.][0-9]+){0,2}[.][*]",raw):
        digits=[int(x) for x in raw.split(".")[:-1]]
        lo=tuple(digits+[0]*(4-len(digits)));digits[-1]+=1;hi=tuple(digits+[0]*(4-len(digits)))
        return [[(">=",lo),("<",hi)]]
    if raw=="*" and eco=="dotnet":return [[]]
    pattern=r"(\[|\()([^,\]\)]*)(?:,([^\]\)]*))?(\]|\))"
    found=list(re.finditer(pattern,raw))
    if not found or raw[:found[0].start()].strip() or raw[found[-1].end():].strip():return None
    if any(raw[a.end():b.start()].strip()!="," for a,b in zip(found,found[1:])):return None
    if eco=="dotnet" and len(found)!=1:return None
    out=[]
    for m in found:
        a,b=m[2].strip(),m[3]
        if b is None:
            v=numeric(a)
            if m[1]!="[" or m[4]!="]" or v is None:return None
            out.append([("=",v)]);continue
        b=b.strip();lo=numeric(a) if a else None;hi=numeric(b) if b else None
        if a and lo is None or b and hi is None or not a and not b:return None
        if lo is not None and hi is not None and lo>hi:return None
        out.append(([(">=" if m[1]=="[" else ">",lo)] if lo is not None else [])+([("<=" if m[4]=="]" else "<",hi)] if hi is not None else []))
    return out

def numeric_match(spec,value,eco,kind):
    v=numeric(value)
    if v is None:return None
    if kind!="dependency":
        target=numeric(spec)
        return v==target if target is not None else None
    if eco=="maven" and numeric(spec) is not None:
        return True if numeric(spec)==v else None
    ranges=intervals(spec,eco)
    return any(all(cmp(v,op,b) for op,b in branch) for branch in ranges) if ranges is not None else None

def go_match(spec,value,kind):
    if kind=="runtime":
        a,b=numeric(spec),numeric(value)
        return b>=a if a is not None and b is not None else None
    a,b=semver(spec),semver(value)
    return b>=a if a is not None and b is not None else None

def numeric_expression(spec,value,eco):
    if eco=="r":value=value.replace("-",".")
    v=numeric(value)
    if v is None:return None
    checks=[]
    for part in spec.split(","):
        m=re.fullmatch(r"\s*(~>|>=|<=|!=|==|>|<|=)?\s*([0-9]+(?:[.-][0-9]+){0,3})\s*",part)
        if not m:return None
        raw=m[2].replace("-",".") if eco=="r" else m[2];target=numeric(raw)
        if target is None:return None
        op=m[1] or "="
        if op=="~>":
            if eco!="ruby":return None
            n=max(1,len(raw.split("."))-1)
            hi=tuple(target[i]+1 if i==n-1 else target[i] if i<n-1 else 0 for i in range(4))
            checks.extend([(">=",target),("<",hi)])
        else:checks.append(("=" if op=="==" else op,target))
    return all(cmp(v,op,b) for op,b in checks)

def assess(eco,required,versions,conditional,kind="dependency"):
    if not required:return "NOT_RECORDED"
    if not versions:return "NOT_OBSERVED"
    if conditional or len(versions)!=1:return "MULTIPLE_VERSION_CONTEXTS"
    v=versions[0];values=[]
    for spec in required:
        if eco in {"npm","cargo","composer","dart","swift","elixir"}:
            # Dart/Swift/Elixir have distinct advanced constraints. Only
            # explicitly supported comparator syntax is evaluated.
            if eco in {"dart","swift","elixir"}:
                if eco=="elixir" and "~>" in spec:return UNKNOWN
                if eco=="swift" and not re.fullmatch(r"v?[0-9]+[.][0-9]+[.][0-9]+",spec):return UNKNOWN
                value=semver_match(spec,v,"npm")
            else:value=semver_match(spec,v,eco)
        elif eco in {"dotnet","maven","gradle"}:value=numeric_match(spec,v,"maven" if eco=="gradle" else eco,kind)
        elif eco=="go":value=go_match(spec,v,kind)
        elif eco in {"ruby","r"}:value=numeric_expression(spec,v,eco)
        elif eco=="julia":
            values_for_union=[semver_match(x.strip(),v,"cargo") for x in spec.split(",")]
            value=None if any(x is None for x in values_for_union) else any(values_for_union)
        else:
            # Equality is useful as metadata evidence, not proof of dependency
            # semantics for a platform-specific or unknown version scheme.
            value=None
        values.append(value)
    return UNKNOWN if any(x is None for x in values) else MATCH if all(values) else OUTSIDE

def normalized(eco,value):
    if eco in {"npm","cargo","composer","go","dart","swift","elixir"}:return semver(value)
    if eco in {"dotnet","maven","gradle"}:return numeric(value)
    return None

METHODS={"npm":"SEMVER_RANGE_WITH_PRERELEASE","cargo":"CARGO_SEMVER_RANGE","composer":"COMPOSER_STABLE_RANGE","go":"GO_MINIMUM_VERSION_EVIDENCE","dotnet":"NUGET_STABLE_INTERVAL","maven":"MAVEN_NUMERIC_INTERVAL","gradle":"GRADLE_MAVEN_NUMERIC_SUBSET","dart":"DART_SEMVER_SUBSET","swift":"SWIFT_EXACT_VERSION_SUBSET","elixir":"ELIXIR_COMPARATOR_SUBSET","ruby":"RUBYGEMS_NUMERIC_CONSTRAINTS","r":"R_NUMERIC_CONSTRAINTS","julia":"JULIA_CARET_UNION_SUBSET"}
