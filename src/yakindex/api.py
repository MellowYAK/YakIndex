"""Local FastAPI projection of the canonical access and UI."""
import argparse,os,secrets,threading,sqlite3
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI,Request,HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from .access import Access
from .storage import default_db
from .service import Service
from .workspace import now,uid

def create_app(db,token,port=8765,ui_dir=None):
    if len(token)<32:raise ValueError("A random local API token is required")
    db=Path(db).resolve()
    from .jobs import QueueWorker
    from .managed_watch import ManagedWatchers
    queue=QueueWorker(db)
    watchers=ManagedWatchers(db)
    closing=threading.Event()
    def begin_shutdown():
        closing.set();queue.stop.set();watchers.begin_shutdown()
    @asynccontextmanager
    async def lifespan(app):
        try:
            watchers.start();queue.start();yield
        finally:
            begin_shutdown();watchers.close();queue.close()
    app=FastAPI(title="YakIndex",version="1.0",docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
    app.state.begin_shutdown=begin_shutdown
    access=Access(db,[],"owner","api")
    @app.middleware("http")
    async def guard(request:Request,call_next):
        host=request.headers.get("host","");origin=request.headers.get("origin")
        allowed={f"127.0.0.1:{port}",f"localhost:{port}"}
        if host not in allowed or (origin and origin not in {"http://"+x for x in allowed}):
            return JSONResponse({"error":"Forbidden origin or host"},403)
        if request.url.path.startswith("/api/"):
            if not secrets.compare_digest(request.headers.get("authorization",""),"Bearer "+token):
                return JSONResponse({"error":"Authorization required"},401)
            try:
                if int(request.headers.get("content-length","0"))>131072:return JSONResponse({"error":"Request too large"},413)
            except ValueError:return JSONResponse({"error":"Invalid request size"},400)
        if closing.is_set() and request.method not in {"GET","HEAD"} and request.url.path!="/api/v1/shutdown":return JSONResponse({"error":"YakIndex is shutting down"},503)
        response=await call_next(request)
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
        return response
    @app.get("/api/v1/preferences")
    def ui_preferences():
        from .preferences import language
        return {"language":language(db)}
    @app.post("/api/v1/preferences")
    def update_preferences(body:dict):
        from .preferences import set_language
        try:return set_language(db,body.get("language"))
        except ValueError:raise HTTPException(400,"INVALID_LANGUAGE")
    @app.get("/api/v1/connection")
    def connection_status():
        from .mcp_control import status
        from . import __version__
        m=status(db)
        # No secrets, raw config, access token or other filesystem locations.
        return {"engine_version":__version__,"mcp":{k:m.get(k) for k in ("state","version","role","roots","auth_mode","transport_profile","url","public_url")},"contract_compatibility":"CLIENT_CATALOG_UNOBSERVED","discovery_operation":"yakindex_discovery"}
    @app.get("/api/v1/ports")
    def port_status():
        from .ports import snapshot
        value=snapshot(db)
        value["engine"].update(active_port=port,state="ACTIVE",url=f"http://127.0.0.1:{port}/")
        return value
    @app.post("/api/v1/ports")
    def port_update(body:dict):
        from .ports import set_port
        try:
            value=set_port(db,body.get("target"),body.get("mode"),body.get("port"))
            value["engine"].update(active_port=port,state="ACTIVE",url=f"http://127.0.0.1:{port}/")
            return value
        except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc))
    @app.get("/api/v1/about")
    def about():
        from .about import details
        return details(db)
    @app.get("/api/v1/activity")
    def activity_status():
        from .activity import snapshot
        return snapshot(db)
    @app.get("/api/v1/health")
    def health():
        svc=Service(db)
        try:schema=svc.conn.execute("PRAGMA user_version").fetchone()[0]
        finally:svc.close()
        return {"status":"ok","schema_version":"1.0","db_schema":schema,"engine":"graphifyy==0.9.129","storage":"SQLite","database":str(db),"remote_mcp":"NOT_RUN","watcher":watchers.status()}
    @app.post("/api/v1/call/{operation}")
    def call(operation:str,body:dict):
        rid=body.get("root_id");args=body.get("args",{})
        if not isinstance(args,dict):raise HTTPException(400,"Invalid args")
        result=access.call(operation,rid,**args)
        return JSONResponse(result,200 if result["status"]=="ok" else 400)
    @app.post("/api/v1/index/start")
    def start_index(body:dict):
        rid=body.get("root_id");jid=body.get("job_id");request_key=body.get("request_key")
        if closing.is_set():raise HTTPException(503,"YakIndex is shutting down")
        result=access.call("job_status",rid,job_id=jid) if jid else access.call("index_refresh",rid,defer=True,request_key=request_key)
        if result["status"]!="ok":return JSONResponse(result,400)
        return {**result["data"],"request_id":result["request_id"]}
    @app.post("/api/v1/register")
    def register(body:dict):
        svc=Service(db)
        try:return svc.register(Path(body["path"]),body.get("name"),body.get("project_id"))
        except (OSError,ValueError,KeyError) as exc:raise HTTPException(400,str(exc))
        finally:svc.close()
    @app.get("/api/v1/watch/status")
    def get_watch(root_id:str|None=None):return watchers.status(root_id)
    @app.post("/api/v1/watch/start")
    def start_watch(body:dict):
        rid=body.get("root_id")
        try:return watchers.set_enabled(rid,True)
        except ValueError as exc:raise HTTPException(400,str(exc))
        except RuntimeError as exc:raise HTTPException(503,str(exc))
    @app.post("/api/v1/watch/stop")
    def end_watch(body:dict|None=None):
        rid=(body or {}).get("root_id")
        if rid is None:
            roots=watchers.preferences()
            if len(roots)!=1:raise HTTPException(400,"WATCH_ROOT_REQUIRED")
            rid=next(iter(roots))
        try:return watchers.set_enabled(rid,False)
        except ValueError as exc:raise HTTPException(400,str(exc))
        except RuntimeError as exc:raise HTTPException(503,str(exc))
    @app.post("/api/v1/backup")
    def backup():
        result=access.call("backup_export")
        if result["status"]!="ok":return JSONResponse(result,400)
        return result["data"]
    ui=Path(ui_dir or os.environ.get("YAKINDEX_UI_DIR") or Path(__file__).parent/"web_static")
    if (ui/"index.html").is_file():app.mount("/",StaticFiles(directory=ui,html=True),name="ui")
    return app

def main():
    p=argparse.ArgumentParser();p.add_argument("--db",type=Path,default=default_db());p.add_argument("--port",type=int,default=8765);p.add_argument("--ui-dir",type=Path);a=p.parse_args()
    token=os.environ.get("YAKINDEX_API_TOKEN","")
    import uvicorn
    from .lifecycle import Session
    with Session(a.db,"standalone-api",a.port) as session:
        app=create_app(a.db,token,a.port,a.ui_dir);server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=a.port,log_level="warning"))
        def stop():app.state.begin_shutdown();server.should_exit=True
        session.monitor(stop);server.run()
if __name__=="__main__":main()
