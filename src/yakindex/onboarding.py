"""Universal instructions and explicit local client bootstrap."""
import sys
from pathlib import Path
from .service import Service

def instructions():
    here=Path(__file__).resolve()
    candidates=[here.parent/"agent_instructions.md",here.parents[2]/"integration"/"AGENT_INSTRUCTIONS.md"]
    for path in candidates:
        if path.is_file():return path.read_text(encoding="utf-8")
    raise ValueError("Agent instructions missing from installation")

def config(db,roots,role=None):
    from .access import DEFAULT_MCP_ROLE
    if role is None:role=DEFAULT_MCP_ROLE
    if role not in {"read","write","review"} or not roots:raise ValueError("Explicit root scope and supported role required")
    svc=Service(db)
    try:
        for rid in roots:svc.root(rid)
    finally:svc.close()
    args=["-m","yakindex.mcp_server","--db",str(Path(db).resolve()),"--role",role]
    for rid in roots:args.extend(["--root",rid])
    return {"mcpServers":{"yakindex":{"command":sys.executable,"args":args}}}


def agent_init(db,rid):
    """Explicit owner command only. Create a short marked workflow without replacing existing instructions."""
    import os,stat
    svc=Service(db)
    try:root=Path(svc.root(rid)["path"]).resolve(strict=True)
    finally:svc.close()
    p=root/"AGENTS.md";marker=b"<!-- YAKINDEX WORKFLOW -->"
    block=("\n\n<!-- YAKINDEX WORKFLOW -->\n## YakIndex project workflow\n"+"Before editing, discover YakIndex MCP (call yakindex_usage) or use the installed CLI `yakindex agent-instructions`. Resolve the registered root using projects_list. Search catalog and capabilities before creating code. After changes run work_prepare (or local yakindex call work_prepare --root ROOT_ID); let the local engine scan and build links. Submit only missing semantic names, descriptions, tags and functional mapping from bounded hash-bound context; review existing proposals first. Run work_audit to verify gaps, and record authorized review, coverage and tested versions. Report actual revision, changed files, pending coverage and verification; never claim complete if pending. If disconnected report it. A watcher updates files, not semantic interpretation. Do not bypass scopes or mark tests verified from claims.\n<!-- END YAKINDEX WORKFLOW -->\n").encode("utf-8")
    if p.exists() or p.is_symlink():
        st=p.lstat()
        if not stat.S_ISREG(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400 or st.st_size>1000000:raise ValueError("AGENTS.md not a regular bounded file")
        old=p.read_bytes()
        if marker in old:return {"path":str(p),"state":"ALREADY_PRESENT"}
        old.decode("utf-8-sig")
        with p.open("ab") as f:
            if p.read_bytes()!=old:raise ValueError("AGENTS.md changed; retry")
            f.write(block);f.flush();os.fsync(f.fileno())
    else:
        with p.open("xb") as f:f.write(block.lstrip());f.flush();os.fsync(f.fileno())
    return {"path":str(p),"state":"WRITTEN","root_id":rid,"requires_index_refresh":True}
