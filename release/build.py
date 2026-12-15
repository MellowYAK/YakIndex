"""Build one portable wheel and Windows/Linux installer ZIP from committed source."""
from datetime import datetime,timezone
import argparse,hashlib,json,os,shutil,subprocess,sys,tempfile,tomllib,zipfile
from pathlib import Path
def run(*args,cwd=None):subprocess.run(list(map(str,args)),cwd=cwd,check=True)
def main():
    p=argparse.ArgumentParser();p.add_argument("--out",type=Path);p.add_argument("--archive-dir",type=Path);p.add_argument("--clean-staging",action="store_true");a=p.parse_args()
    repo=Path(__file__).resolve().parents[1]
    if subprocess.check_output(["git","status","--porcelain"],cwd=repo).strip():raise ValueError("Commit source before building")
    head=subprocess.check_output(["git","rev-parse","HEAD"],cwd=repo,text=True).strip()
    out=a.out.resolve() if a.out else Path(tempfile.mkdtemp(prefix="yakindex-build-"))
    if a.clean_staging and a.archive_dir is None:raise ValueError("Archive destination required before staging cleanup")
    if out.is_relative_to(repo) or repo.is_relative_to(out):raise ValueError("Build staging must be outside source")
    archive_dir=a.archive_dir.resolve() if a.archive_dir else None
    if archive_dir and (archive_dir.is_relative_to(out) or out.is_relative_to(archive_dir) or archive_dir.is_relative_to(repo)):raise ValueError("Archive must be separate from source and staging")
    if a.out:out.mkdir(parents=True,exist_ok=False)
    (out/".yakindex-staging").write_text(json.dumps({"kind":"release-build","source_commit":head,"owner":"YakIndex"}),encoding="utf-8")
    archive=out/"source.zip";run("git","archive","--format=zip","--output="+str(archive),"HEAD",cwd=repo)
    src=out/"source";src.mkdir()
    with zipfile.ZipFile(archive) as z:z.extractall(src)
    version=tomllib.loads((src/"pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    npm=shutil.which("npm.cmd" if os.name=="nt" else "npm")
    if not npm:raise RuntimeError("Node/npm required")
    run(npm,"ci",cwd=src/"ui");run(npm,"run","build",cwd=src/"ui")
    pkg=src/"src"/"yakindex"
    i18n=(src/"ui"/"src"/"i18n.ts").read_text(encoding="utf-8")
    resources=json.loads(i18n.split("export const dictionaries=",1)[1].split(" as const;",1)[0])
    (pkg/"native-i18n.json").write_text(json.dumps(resources,ensure_ascii=False),encoding="utf-8")
    shutil.copytree(src/"ui"/"dist",pkg/"web_static")
    shutil.copytree(src/"docs"/"licenses"/"graphify",pkg/"notices")
    shutil.copy2(src/"integration"/"AGENT_INSTRUCTIONS.md",pkg/"agent_instructions.md")
    built_at=datetime.now(timezone.utc).isoformat()
    (pkg/"build_info.json").write_text(json.dumps({"version":version,"source_commit":head,"built_at":built_at}),encoding="utf-8")
    bundle=out/"bundle";bundle.mkdir()
    shutil.copy2(pkg/"native-i18n.json",bundle/"native-i18n.json")
    run(sys.executable,"-m","pip","wheel","--no-deps","--no-build-isolation","--wheel-dir",bundle,".",cwd=src)
    for path in (src/"installer").iterdir():
        if path.is_file():
            if path.suffix==".sh":(bundle/path.name).write_bytes(path.read_bytes().replace(b"\r\n",b"\n"))
            else:shutil.copy2(path,bundle/path.name)
    for n in ("README.md","requirements.lock","CHANGELOG.md"):shutil.copy2(src/n,bundle/n)
    shutil.copytree(src/"integration",bundle/"integration")
    shutil.copytree(src/"docs",bundle/"docs",ignore=shutil.ignore_patterns("licenses"))
    shutil.copy2(pkg/"notices"/"NOTICE",bundle/"NOTICE.txt")
    files=[{"name":f.relative_to(bundle).as_posix(),"sha256":hashlib.sha256(f.read_bytes()).hexdigest(),"bytes":f.stat().st_size} for f in sorted(bundle.rglob("*")) if f.is_file()]
    (bundle/"manifest.json").write_text(json.dumps({"version":version,"source_commit":head,"built_at":built_at,"files":files},indent=2),encoding="utf-8")
    target=out/f"YakIndex-{version}-windows-linux.zip"
    with zipfile.ZipFile(target,"w",zipfile.ZIP_DEFLATED) as z:
        for f in sorted(bundle.rglob("*")):
            if f.is_file():z.write(f,f.relative_to(bundle))
    digest=hashlib.sha256(target.read_bytes()).hexdigest()
    if archive_dir:
        archive_dir.mkdir(parents=True,exist_ok=True);archived=archive_dir/target.name
        if archived.exists():raise ValueError("Archive already exists")
        with target.open("rb") as src,archived.open("xb") as dst:
            shutil.copyfileobj(src,dst);dst.flush();os.fsync(dst.fileno())
        if hashlib.sha256(archived.read_bytes()).hexdigest()!=digest:raise ValueError("Archive hash mismatch")
        target=archived
        if a.clean_staging:
            marker=json.loads((out/".yakindex-staging").read_text(encoding="utf-8"))
            if marker!={"kind":"release-build","source_commit":head,"owner":"YakIndex"}:raise ValueError("Staging ownership mismatch")
            shutil.rmtree(out)
    print(json.dumps({"source_commit":head,"zip":str(target),"sha256":digest,"staging_cleaned":bool(a.clean_staging)}))
if __name__=="__main__":main()
