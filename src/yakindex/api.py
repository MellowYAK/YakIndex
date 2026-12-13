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
from .watch import watch
from .workspace import now,uid

def create_app(db,token,port=8765,ui_dir=None):
    if len(token)<32:raise ValueError("A random local API token is required")
    db=Path(db).resolve()
    lock=threading.Lock();job_lock=threading.Lock();workers={};state={"thread":None,"stop":None,"root_id":None,"error":None,"last_result":None,"phase":"STOPPED"}
    closing=threading.Event()
    def begin_shutdown():
        closing.set()
        with lock:
            if state["stop"]:state["phase"]="STOPPING";state["stop"].set()
    def watch_status():
        return {"running":bool(state["thread"] and state["thread"].is_alive()),"root_id":state["root_id"],"error":state["error"],"last_result":state["last_result"],"phase":state["phase"]}
    def stop_watch():
        with lock:
            if state["stop"]:state["phase"]="STOPPING";state["stop"].set()
            thread=state["thread"]
        if thread:thread.join(190)
        if not thread or not thread.is_alive():state["phase"]="STOPPED"
        return watch_status()
    @asynccontextmanager
    async def lifespan(app):
        yield
        begin_shutdown();stop_watch()
        thread=state["thread"]
        if thread:thread.join()
        with job_lock:active=list(workers.values())
        for worker in active:worker.join()
    app=FastAPI(title="YakIndex",version="1.0",docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
    app.state.begin_shutdown=begin_shutdown
    access=Access(db,[],"owner")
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
        return {"status":"ok","schema_version":"1.0","db_schema":schema,"engine":"graphifyy==0.9.129","storage":"SQLite","database":str(db),"remote_mcp":"NOT_RUN","watcher":watch_status()}
    @app.post("/api/v1/call/{operation}")
    def call(operation:str,body:dict):
        rid=body.get("root_id");args=body.get("args",{})
        if not isinstance(args,dict):raise HTTPException(400,"Invalid args")
        result=access.call(operation,rid,**args)
        return JSONResponse(result,200 if result["status"]=="ok" else 400)
    @app.post("/api/v1/index/start")
    def start_index(body:dict):
        from . import jobs
        rid=body.get("root_id");jid=body.get("job_id");request_key=body.get("request_key")
        svc=Service(db)
        try:
            with job_lock:
                if closing.is_set():raise HTTPException(503,"YakIndex is shutting down")
                svc.root(rid)
                job=jobs.status(svc,rid,jid) if jid else jobs.enqueue(svc,rid,request_key)
                jid=job["id"]
                if job["state"]=="QUEUED" and jid not in workers:
                    def worker():
                        local=None
                        try:
                            local=Service(db);jobs.refresh(local,rid,job_id=jid)
                        finally:
                            if local:local.close()
                            with job_lock:workers.pop(jid,None)
                    thread=threading.Thread(target=worker,name="YakIndexJob",daemon=False)
                    workers[jid]=thread;thread.start()
                return job
        except (ValueError,KeyError,OSError) as exc:raise HTTPException(400,str(exc))
        finally:svc.close()
    @app.post("/api/v1/register")
    def register(body:dict):
        svc=Service(db)
        try:return svc.register(Path(body["path"]),body.get("name"),body.get("project_id"))
        except (OSError,ValueError,KeyError) as exc:raise HTTPException(400,str(exc))
        finally:svc.close()
    @app.get("/api/v1/watch/status")
    def get_watch():return watch_status()
    @app.post("/api/v1/watch/start")
    def start_watch(body:dict):
        rid=body.get("root_id")
        svc=Service(db)
        try:svc.root(rid)
        except ValueError as exc:raise HTTPException(400,str(exc))
        finally:svc.close()
        with lock:
            if closing.is_set():raise HTTPException(503,"YakIndex is shutting down")
            if state["thread"] and state["thread"].is_alive():raise HTTPException(409,"Watcher already running")
            stop=threading.Event();state.update(stop=stop,root_id=rid,error=None,last_result=None,phase="STARTING")
            def worker():
                try:watch(db,rid,2,stop,lambda r:state.update(last_result=r),lambda:state.update(phase="WATCHING"))
                except Exception as exc:state.update(error=str(exc),phase="FAILED")
                finally:
                    if state["phase"]!="FAILED":state["phase"]="STOPPED"
            state["thread"]=threading.Thread(target=worker,name="YakIndexWatcher",daemon=True);state["thread"].start()
        return watch_status()
    @app.post("/api/v1/watch/stop")
    def end_watch():return stop_watch()
    @app.post("/api/v1/backup")
    def backup():
        svc=Service(db);folder=db.parent/"backups";folder.mkdir(parents=True,exist_ok=True);target=folder/(uid()+".sqlite3")
        try:
            out=sqlite3.connect(target)
            try:svc.conn.backup(out);check=out.execute("PRAGMA integrity_check").fetchone()[0]
            finally:out.close()
        finally:svc.close()
        return {"path":str(target),"integrity":check,"created_at":now()}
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
