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

def config(db,roots,role):
    if role not in {"read","write","review"} or not roots:raise ValueError("Explicit root scope and supported role required")
    svc=Service(db)
    try:
        for rid in roots:svc.root(rid)
    finally:svc.close()
    args=["-m","yakindex.mcp_server","--db",str(Path(db).resolve()),"--role",role]
    for rid in roots:args.extend(["--root",rid])
    return {"mcpServers":{"yakindex":{"command":sys.executable,"args":args}}}
