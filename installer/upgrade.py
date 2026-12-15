"""Explicit owner-local activation of an installed YakIndex release.

Never replaces the live database from a backup automatically. The journal
records recovery location and actual activation stages, without credentials.
"""
import argparse,json,os,re,subprocess,uuid
from pathlib import Path
from datetime import datetime,timezone

def at():return datetime.now(timezone.utc).isoformat()
def read(path):return json.loads(path.read_text(encoding="utf-8-sig"))
def python(folder):return folder/"venv"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
def run_json(*args):
    p=subprocess.run(list(map(str,args)),check=True,capture_output=True,text=True,encoding="utf-8",errors="replace")
    return json.loads(p.stdout.strip())
def marker(folder):
    folder=Path(folder).resolve(strict=True)
    m=read(folder/"installed.json")
    if Path(m["install_dir"]).resolve()!=folder or not re.fullmatch(r"[0-9a-f]{40}",m["source_commit"]):raise ValueError("UPGRADE_INSTALL_IDENTITY")
    manifest=read(folder/"manifest.json")
    wheels=[v for v in manifest["files"] if v["name"].startswith("yakindex-") and v["name"].endswith(".whl")]
    if manifest["source_commit"]!=m["source_commit"] or manifest["version"]!=m["version"] or len(wheels)!=1 or wheels[0]["sha256"]!=m["wheel_sha256"]:raise ValueError("UPGRADE_INSTALL_IDENTITY")
    actual=run_json(python(folder),"-c","import json;from yakindex.about import details;d=details();print(json.dumps({k:d[k] for k in ('version','source_commit')}))")
    if actual!={k:m[k] for k in ("version","source_commit")}:raise ValueError("UPGRADE_INSTALL_IDENTITY")
    return folder,m

def status(py,db,module):return run_json(py,"-m","yakindex."+module,"status","--db",db)
def command(py,db,module,action,*args):
    return run_json(py,"-m","yakindex."+module,action,"--db",db,*args)

def activate(previous,target,db=None,shortcut=True):
    old,oldid=marker(previous);new,newid=marker(target)
    if old==new or old.is_relative_to(new) or new.is_relative_to(old):raise ValueError("UPGRADE_INSTALL_PATH")
    oldpy,newpy=python(old),python(new)
    if db is None:db=Path(subprocess.check_output([str(oldpy),"-c","from yakindex.storage import default_db;print(default_db())"],text=True).strip())
    db=Path(db).resolve(strict=True)
    if db.is_relative_to(old) or db.is_relative_to(new):raise ValueError("UPGRADE_DB_INSIDE_INSTALL")
    engine=status(oldpy,db,"launcher");mcp=status(oldpy,db,"mcp_control")
    for state in (engine,mcp):
        if state["state"] not in {"ACTIVE","STOPPED"} or state["state"]=="ACTIVE" and state["version"]!=oldid["version"]:raise ValueError("UPGRADE_ACTIVE_IDENTITY")
    folder=db.parent/"deployment-journal";folder.mkdir(exist_ok=True)
    lock=folder/"upgrade.lock";fd=os.open(lock,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    journal=folder/(uuid.uuid4().hex+".json")
    result={"schema":"yakindex.deployment/1","previous":oldid["version"],"target":newid["version"],"source_commit":newid["source_commit"],"wheel_sha256":newid["wheel_sha256"],"started_at":at(),"engine_was_active":engine["state"]=="ACTIVE","mcp_was_active":mcp["state"]=="ACTIVE","backup":None}
    def record(stage,**kw):
        result.update(kw,state=stage,updated_at=at())
        tmp=journal.with_suffix(".partial")
        with tmp.open("w",encoding="utf-8") as stream:
            json.dump(result,stream,ensure_ascii=False,indent=2);stream.flush();os.fsync(stream.fileno())
        os.replace(tmp,journal)
    try:
        with os.fdopen(fd,"w") as stream:stream.write(str(journal))
        if status(oldpy,db,"launcher")!=engine or status(oldpy,db,"mcp_control")!=mcp:raise ValueError("UPGRADE_STATE_CHANGED")
        record("PREPARED")
        if os.name=="nt" and (result["engine_was_active"] or result["mcp_was_active"]):
            subprocess.run([str(old/"YakIndex.exe"),"--close-existing","--db",str(db)],check=True)
        command(oldpy,db,"launcher","stop")
        if any(status(oldpy,db,m)["state"]!="STOPPED" for m in ("launcher","mcp_control")):raise ValueError("UPGRADE_SERVICES_NOT_STOPPED")
        record("SERVICES_STOPPED")
        backup=run_json(oldpy,"-m","yakindex","--db",db,"call","backup_export")
        if backup.get("status")!="ok" or not backup.get("data",{}).get("path"):raise ValueError("UPGRADE_BACKUP_REQUIRED")
        record("BACKUP_RECORDED",backup=backup["data"]["path"])
        schema=run_json(newpy,"-c","import json,sys;from pathlib import Path;from yakindex.storage import connect;c=connect(Path(sys.argv[1]));print(json.dumps(c.execute('PRAGMA user_version').fetchone()[0]));c.close()",db)
        record("SCHEMA_READY",database_schema=schema)
        if result["engine_was_active"]:
            actual=command(newpy,db,"launcher","start","--no-browser")
            if actual["state"]!="ACTIVE" or actual["version"]!=newid["version"]:raise ValueError("UPGRADE_ENGINE_IDENTITY")
            record("ENGINE_ACTIVE",engine_port=actual["port"])
        if result["mcp_was_active"]:
            actual=command(newpy,db,"mcp_control","start")
            if actual["state"]!="ACTIVE" or actual["version"]!=newid["version"] or actual["role"]!=mcp["role"] or actual["roots"]!=mcp["roots"]:raise ValueError("UPGRADE_MCP_IDENTITY")
            record("MCP_ACTIVE",mcp_url=actual["url"])
        if os.name=="nt" and shortcut:subprocess.run([str(new/"YakIndex.exe"),"--shortcut","--db",str(db)],check=True)
        if os.name=="nt" and result["engine_was_active"]:
            subprocess.Popen([str(new/"YakIndex.exe"),"--db",str(db)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        record("ACTIVATION_COMPLETE",finished_at=at(),customer_acceptance="NOT_RECORDED")
        return {**result,"journal":str(journal)}
    except BaseException as exc:
        record("RECOVERY_REQUIRED",failed_stage=result.get("state"),error_type=type(exc).__name__)
        raise
    finally:lock.unlink(missing_ok=True)

def main():
    p=argparse.ArgumentParser();p.add_argument("--previous",type=Path,required=True);p.add_argument("--target",type=Path,required=True);p.add_argument("--db",type=Path);p.add_argument("--no-shortcut",action="store_true")
    a=p.parse_args();print(json.dumps(activate(a.previous,a.target,a.db,not a.no_shortcut),ensure_ascii=False))
if __name__=="__main__":main()
