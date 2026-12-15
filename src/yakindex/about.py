"""Offline product release history; no remote lookup or fabricated timestamps."""
import argparse,json,sys
from datetime import datetime,timezone
from pathlib import Path
from . import __version__
from .storage import default_db

def read_json(p):
    try:return json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError,ValueError):return None

def marker(folder):
    m=read_json(folder/"installed.json")
    if not isinstance(m,dict) or not m.get("version") or not m.get("install_dir"):return None
    if Path(m["install_dir"]).resolve()!=folder.resolve():return None
    return {k:m.get(k) for k in ("version","source_commit","installed_at","built_at","wheel_sha256")}

def deployments(home):
    """Local journal summary; never expose backup paths or credential sidecars."""
    directory=home/"deployment-journal"
    if not directory.is_dir():return []
    rows=[]
    for p in directory.glob("*.json"):
        try:
            if p.is_symlink() or p.stat().st_size>65536:continue
            m=read_json(p)
            if not isinstance(m,dict) or m.get("schema")!="yakindex.deployment/1":continue
            fields=("previous","target","source_commit","state","started_at","updated_at","finished_at","database_schema","failed_stage","customer_acceptance")
            row={k:m.get(k) for k in fields}
            row["id"]=p.stem
            row["backup_recorded"]=bool(m.get("backup"))
            rows.append(row)
        except OSError:continue
    return sorted(rows,key=lambda r:str(r.get("updated_at") or ""),reverse=True)[:50]

def details(db=None):
    package=Path(__file__).resolve().parent
    releases=read_json(package/"releases.json") or []
    build=read_json(package/"build_info.json") or {}
    install=marker(Path(sys.prefix).parent)
    if install and install["version"]!=__version__:install=None
    home=Path(db or default_db()).resolve().parent
    folders=set((home/"app").glob("*"))
    if install:folders.update(Path(sys.prefix).parent.parent.glob("*"))
    installed=[m for p in folders if p.is_dir() and (m:=marker(p))]
    def install_time(x):
        try:
            t=datetime.fromisoformat(x.get("installed_at") or "");return t.timestamp() if t.tzinfo else float("-inf")
        except (ValueError,OverflowError,TypeError):return float("-inf")
    installed.sort(key=install_time,reverse=True)
    by_version={}
    for m in reversed(installed):by_version[m["version"]]=m
    history=[{**r,"installed_at":by_version.get(r["version"],{}).get("installed_at"),"built_at":(build.get("built_at") if r["version"]==__version__ else by_version.get(r["version"],{}).get("built_at")),"installed":r["version"] in by_version} for r in releases]
    return {"product":"YakIndex","version":__version__,"installed_at":install.get("installed_at") if install else None,"built_at":build.get("built_at"),"source_commit":build.get("source_commit") or (install.get("source_commit") if install else None),"history":history,"installed_versions":installed,"deployment_history":deployments(home),"wheel_sha256":install.get("wheel_sha256") if install else None,"history_scope":"Bundled offline release history; not an online latest-version check."}

def main():
    p=argparse.ArgumentParser();p.add_argument("--db",type=Path,default=default_db());a=p.parse_args();print(json.dumps(details(a.db),ensure_ascii=True))
if __name__=="__main__":main()
