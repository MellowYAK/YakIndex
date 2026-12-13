"""Owner-local listener settings. Random means choose an OS-assigned free port now and persist it."""
import argparse,json,socket
from pathlib import Path
from .storage import default_db

def path(db):return db.with_name(db.name+".ports.json")
def engine_port(db):
    from .mcp_control import load
    return (load(path(db)) or {}).get("engine_port",8765)
def snapshot(db):
    from . import launcher,mcp_control
    config,_=mcp_control.paths(db);c=mcp_control.load(config)
    s=launcher.read_state(launcher.state_path(db));e=launcher.describe(s) if s else {"state":"STOPPED"}
    m=mcp_control.status(db)
    return {"engine":{"configured_port":engine_port(db),"active_port":e.get("port") if e["state"]=="ACTIVE" else None,"state":e["state"],"url":e.get("url") if e["state"]=="ACTIVE" else None},
            "mcp":{"configured_port":c["port"] if c else 8766,"active_port":int(m["url"].split(":")[-1].split("/")[0]) if m["state"]=="ACTIVE" else None,"state":m["state"],"configured":bool(c),"url":m["url"]}}
def free_port(value=0,exclude=()):
    for _ in range(32):
        with socket.socket() as sock:
            if hasattr(socket,"SO_EXCLUSIVEADDRUSE"):sock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            try:sock.bind(("127.0.0.1",value))
            except OSError:raise ValueError("PORT_IN_USE") from None
            port=sock.getsockname()[1]
        if port>=1024 and port not in exclude:return port
        if value:raise ValueError("PORT_CONFLICT")
    raise ValueError("NO_FREE_PORT")
def set_port(db,target,mode,port=None):
    from . import mcp_control
    if target not in {"engine","mcp"} or mode not in {"manual","random"}:raise ValueError("INVALID_PORT_SELECTION")
    if mode=="manual" and (type(port) is not int or not 1024<=port<=65535):raise ValueError("INVALID_PORT")
    db=Path(db).resolve();d=snapshot(db);own=d[target];other=d["mcp" if target=="engine" else "engine"]
    if target=="mcp" and own["state"] not in {"STOPPED","STALE"}:raise ValueError("STOP_MCP_FIRST")
    if target=="mcp" and not own["configured"]:raise ValueError("CONFIGURE_MCP_SCOPE_FIRST")
    exclude={other["configured_port"],other["active_port"]}
    if mode=="random":chosen=free_port(0,exclude|{own["configured_port"],own["active_port"]})
    elif port in exclude:raise ValueError("PORT_CONFLICT")
    elif port==own["active_port"]:chosen=port
    else:chosen=free_port(port,exclude)
    if target=="engine":mcp_control.private_write(path(db),{"engine_port":chosen})
    else:
        cp,rp=mcp_control.paths(db)
        if rp.exists() and not mcp_control.recover(rp,mcp_control.load(rp)):raise ValueError("STOP_MCP_FIRST")
        c=mcp_control.load(cp);c["port"]=chosen;mcp_control.private_write(cp,c)
    return snapshot(db)
def main():
    p=argparse.ArgumentParser();p.add_argument("action",choices=["status","set"]);p.add_argument("--db",type=Path,default=default_db());p.add_argument("--target",choices=["engine","mcp"]);p.add_argument("--mode",choices=["manual","random"]);p.add_argument("--port",type=int);a=p.parse_args()
    try:print(json.dumps(snapshot(a.db.resolve()) if a.action=="status" else set_port(a.db,a.target,a.mode,a.port)))
    except (ValueError,OSError,KeyError) as exc:raise SystemExit(str(exc))
if __name__=="__main__":main()
