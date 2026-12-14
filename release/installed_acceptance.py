"""Installed package acceptance on Windows and Linux, no source imports."""
import argparse,hashlib,json,os,pathlib,subprocess,socket,sys,urllib.request,urllib.error
from yakindex.sdk import Client
from yakindex.workspace import now
import yakindex

def main():
    p=argparse.ArgumentParser();p.add_argument("--repo",type=pathlib.Path,required=True);p.add_argument("--out",type=pathlib.Path,required=True);a=p.parse_args()
    assert "site-packages" in str(pathlib.Path(yakindex.__file__).resolve())
    base=a.out.resolve();base.mkdir(parents=True,exist_ok=False)
    db=base/"state"/"index.sqlite3";checks=[]
    def record(name,actual):
        checks.append({"check":name,"actual":actual,"result":"PASS","date":now()});print("PASS",name,actual,flush=True)
    def cmd(*args):
        env=dict(os.environ);env.pop("PYTHONPATH",None)
        result=subprocess.run([sys.executable,"-m",*map(str,args)],capture_output=True,text=True,encoding="utf-8",timeout=120,env=env)
        if result.returncode:raise RuntimeError(result.stderr[-4000:]+result.stdout[-2000:])
        return json.loads(result.stdout)
    with socket.socket() as sock:sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
    statefile=db.parent/(db.name+".run.json")
    try:
        record("installed module",str(pathlib.Path(yakindex.__file__).resolve()))
        d=cmd("yakindex","--db",db,"doctor");assert d["ui_bundled"] and d["integrity"]=="ok";record("doctor",d["version"])
        r=cmd("yakindex","--db",db,"init",a.repo.resolve(),"--name","YakIndex acceptance")["id"]
        index=cmd("yakindex","--db",db,"index",r);assert index["graph"]["state"]=="published";record("installed self-index",index)
        launch=cmd("yakindex.launcher","start","--db",db,"--port",port,"--no-browser");assert launch["state"]=="ACTIVE";record("launcher",launch)
        if os.name!="nt":assert statefile.stat().st_mode&0o777==0o600;record("private state","0600")
        state=json.loads(statefile.read_text(encoding="utf-8"));url=f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(url+"/") as response:html=response.read();assert b"YakIndex" in html
        record("bundled HTML",hashlib.sha256(html).hexdigest())
        sdk=Client(url,state["token"])
        status=sdk.call("project_status",r)["data"];assert status["generation"]["revision"]>=index["revision"];record("SDK",status["graph"]["head"]["engine"])
        results=sdk.call("search",r,query="scan")["data"];assert results;record("SDK search",len(results))
        try:urllib.request.urlopen(url+"/api/v1/health");raise AssertionError("unauthorized API accepted")
        except urllib.error.HTTPError as exc:assert exc.code==401;record("HTTP auth",exc.code)
        args=base/"args.json";args.write_text(json.dumps({"root_id":r}),encoding="utf-8")
        m=cmd("yakindex.mcp_client","--db",db,"--root",r,"yakindex_project_status","--args-file",args);assert m["status"]=="ok";record("installed MCP",m["basis_revision"])
        assert cmd("yakindex.launcher","stop","--db",db)["state"]=="STOPPED";record("stop","STOPPED")
        assert cmd("yakindex.launcher","status","--db",db)["state"]=="STOPPED";record("status after stop","STOPPED")
        env=dict(os.environ);env.pop("PYTHONPATH",None)
        regression=subprocess.run([sys.executable,"-m","unittest","discover","-s",str(a.repo.resolve()/"tests"),"-v"],cwd=base,env=env,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=900)
        (base/"regression.log").write_text(regression.stdout+"\n"+regression.stderr,encoding="utf-8")
        if regression.returncode:raise RuntimeError(regression.stdout[-8000:]+regression.stderr[-16000:])
        record("installed regression suite",regression.stderr[-1500:])
    finally:
        if statefile.exists():
            try:cmd("yakindex.launcher","stop","--db",db)
            except Exception as exc:print("CLEANUP ERROR",exc)
        (base/"report.json").write_text(json.dumps(checks,indent=2),encoding="utf-8")
if __name__=="__main__":main()
