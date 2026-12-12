"""Local FastAPI projection of the same scoped Access facade."""
import argparse,os,secrets
from pathlib import Path
from fastapi import FastAPI,Request,HTTPException
from fastapi.responses import JSONResponse
from .access import Access
from .storage import default_db
from .service import Service

def create_app(db,token,port=8765):
    if len(token)<32:raise ValueError("A random local API token is required")
    app=FastAPI(title="YakIndex",version="1.0",docs_url=None,redoc_url=None,openapi_url=None)
    access=Access(db,[],"owner")
    @app.middleware("http")
    async def guard(request:Request,call_next):
        host=request.headers.get("host","");origin=request.headers.get("origin")
        allowed={f"127.0.0.1:{port}",f"localhost:{port}"}
        if host not in allowed or (origin and origin not in {"http://"+x for x in allowed}):
            return JSONResponse({"error":"Forbidden origin or host"},403)
        if not secrets.compare_digest(request.headers.get("authorization",""),"Bearer "+token):
            return JSONResponse({"error":"Authorization required"},401)
        if int(request.headers.get("content-length","0"))>131072:return JSONResponse({"error":"Request too large"},413)
        return await call_next(request)
    @app.get("/api/v1/health")
    def health():
        return {"status":"ok","schema_version":"1.0","engine":"graphifyy==0.9.129","storage":"SQLite","remote_mcp":"NOT_RUN"}
    @app.post("/api/v1/call/{operation}")
    def call(operation:str,body:dict):
        rid=body.get("root_id");args=body.get("args",{})
        if not isinstance(args,dict):raise HTTPException(400,"Invalid args")
        result=access.call(operation,rid,**args)
        return JSONResponse(result,200 if result["status"]=="ok" else 400)
    @app.post("/api/v1/register")
    def register(body:dict):
        svc=Service(db)
        try:return svc.register(Path(body["path"]),body.get("name"),body.get("project_id"))
        except (OSError,ValueError,KeyError) as exc:raise HTTPException(400,str(exc))
        finally:svc.close()
    return app

def main():
    p=argparse.ArgumentParser();p.add_argument("--db",type=Path,default=default_db());p.add_argument("--port",type=int,default=8765);a=p.parse_args()
    token=os.environ.get("YAKINDEX_API_TOKEN","")
    import uvicorn
    uvicorn.run(create_app(a.db,token,a.port),host="127.0.0.1",port=a.port,log_level="warning")
if __name__=="__main__":main()
