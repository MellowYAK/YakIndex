"""Owner-local launch/stop lifecycle. Only loopback, no agent dependency."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import urllib.request
import webbrowser
from .storage import default_db
from . import __version__
from .runtime_recovery import orphaned,recover

def state_path(db):
    return db.resolve().parent / (db.name + ".run.json")

def read_state(path):
    try: return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except (FileNotFoundError,json.JSONDecodeError): return None

def request(state, path, method="GET"):
    req=urllib.request.Request(
        f"http://127.0.0.1:{state['port']}/api/v1/{path}",
        data=b"{}" if method=="POST" else None, method=method,
        headers={"Authorization":"Bearer "+state["token"],"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=2) as resp:
        return json.load(resp)

def describe(state):
    identity=None
    try:
        candidate=request(state,"instance")
        if candidate.get("instance_id")==state["instance_id"]:identity=candidate
    except (OSError,ValueError,KeyError):pass
    return {"version":identity.get("version") if identity else None,"launcher_version":__version__,"pid":state["pid"],"port":state["port"],
            "url":f"http://127.0.0.1:{state['port']}/","state":"ACTIVE" if identity else "STALE" if orphaned(state) else "UNREACHABLE"}

def serve(db,port):
    from .lifecycle import Session
    with Session(db,"managed-api",port) as session:return _serve(db,port,session)

def _serve(db,port,session):
    from .api import create_app
    import uvicorn
    db=db.resolve();db.parent.mkdir(parents=True,exist_ok=True)
    p=state_path(db);state={"pid":os.getpid(),"port":port,"token":secrets.token_urlsafe(48),"instance_id":os.environ.pop("YAKINDEX_START_INSTANCE",None) or secrets.token_hex(16)}
    # Exclusive ownership. A stale state is not silently overwritten.
    with os.fdopen(os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w",encoding="utf-8") as f:json.dump(state,f)
    try:
        app=create_app(db,state["token"],port)
        server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=port,log_level="warning"))
        # Register routes before catch-all static mount.
        from fastapi.routing import APIRoute
        async def identity():
            return {"instance_id":state["instance_id"],"version":__version__}
        async def shutdown():
            app.state.begin_shutdown();server.should_exit=True
            return {"instance_id":state["instance_id"],"state":"STOPPING"}
        app.router.routes.insert(0,APIRoute("/api/v1/instance",identity,methods=["GET"]))
        app.router.routes.insert(0,APIRoute("/api/v1/shutdown",shutdown,methods=["POST"]))
        def stop():app.state.begin_shutdown();server.should_exit=True
        session.monitor(stop)
        server.run()
    finally:
        if read_state(p)==state:p.unlink(missing_ok=True)

def ready(state):
    try:return request(state,"instance").get("instance_id")==state["instance_id"]
    except (OSError,ValueError,KeyError):return False

def main():
    p=argparse.ArgumentParser(prog="yakindex-launch");p.add_argument("action",choices=["start","status","stop","open","serve"])
    p.add_argument("--db",type=Path,default=default_db());p.add_argument("--port",type=int);p.add_argument("--no-browser",action="store_true")
    a=p.parse_args()
    db=a.db.resolve();statefile=state_path(db)
    from .ports import engine_port
    if a.port is None:a.port=engine_port(db)
    if not 1024<=a.port<=65535:p.error("Port must be 1024..65535")
    if a.action=="serve":serve(db,a.port);return
    state=read_state(statefile)
    if a.action=="status":
        print(json.dumps(describe(state) if state else {"version":__version__,"state":"STOPPED"}));return
    if a.action in {"start","stop"} and state and not ready(state) and recover(statefile,state):state=None
    if a.action=="open":
        if not state or not ready(state):raise SystemExit("Owned server not reachable")
        if not webbrowser.open(f"http://127.0.0.1:{state['port']}/#token={state['token']}"):raise SystemExit("Browser launch failed")
        print(json.dumps(describe(state)));return
    if a.action=="stop":
        from .lifecycle import shutdown
        try:print(json.dumps(shutdown(db)))
        except (ValueError,OSError,KeyError) as exc:raise SystemExit(str(exc))
        return
    if state:
        if not ready(state):raise SystemExit("Stale or starting run record; inspect it locally. No overwrite.")
    else:
        from .lifecycle import ensure_open
        ensure_open(db)
        db.parent.mkdir(parents=True,exist_ok=True)
        logs=db.parent/"logs";logs.mkdir(exist_ok=True)
        instance=secrets.token_hex(16)
        env=dict(os.environ,YAKINDEX_START_INSTANCE=instance)
        from .diagnostic_logs import rotate_before_start
        rotate_before_start(logs/'server.log')
        with (logs/"server.log").open("ab") as log:
            child=subprocess.Popen([sys.executable,"-m","yakindex.launcher","serve","--db",str(db),"--port",str(a.port)],
                                   env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),start_new_session=os.name!="nt")
        for _ in range(200):
            if child.poll() is not None:raise SystemExit("Server exited; inspect local server.log")
            state=read_state(statefile)
            if state and state["instance_id"]==instance and ready(state):break
            time.sleep(.1)
        else:raise SystemExit("Server readiness not confirmed; inspect local status")
    if not a.no_browser:webbrowser.open(f"http://127.0.0.1:{state['port']}/#token={state['token']}")
    print(json.dumps(describe(state)))

if __name__=="__main__":main()
