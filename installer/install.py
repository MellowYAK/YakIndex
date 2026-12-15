"""Shared Windows/Linux installer; verify bundle before installation."""
import argparse,hashlib,json,os,shutil,subprocess,sys
from pathlib import Path
from datetime import datetime,timezone

def default_dir(version):
    # Per-user executable location, independent of LOCALAPPDATA data storage.
    base=Path.home()/(Path("Applications") if os.name=="nt" else Path(".local")/"opt")
    return base/"YakIndex"/version

def main():
    p=argparse.ArgumentParser();p.add_argument("--python",default=sys.executable);p.add_argument("--install-dir",type=Path);p.add_argument("--no-shortcut",action="store_true");p.add_argument("--activate-from",type=Path);p.add_argument("--db",type=Path);a=p.parse_args()
    source=Path(__file__).resolve().parent
    manifest=json.loads((source/"manifest.json").read_text(encoding="utf-8-sig"))
    version=manifest["version"]
    for f in manifest["files"]:
        rel=Path(f["name"])
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:raise ValueError("Unsafe manifest path")
        path=source/rel
        if not path.resolve().is_relative_to(source) or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=f["sha256"]:raise ValueError("Hash mismatch: "+str(rel))
    wheels=[f for f in manifest["files"] if f["name"].startswith("yakindex-") and f["name"].endswith(".whl")]
    if len(wheels)!=1:raise ValueError("Expected exactly one wheel")
    py=str(Path(a.python).resolve()) if Path(a.python).exists() else a.python
    if subprocess.check_output([py,"-c","import sys;print('.'.join(map(str,sys.version_info[:2])))"],text=True).strip()!="3.12":raise ValueError("Python 3.12 required")
    target=(a.install_dir or default_dir(version)).resolve()
    data_root=Path(os.environ.get("LOCALAPPDATA",Path.home()/"AppData"/"Local"))/"YakIndex" if os.name=="nt" else Path(os.environ.get("XDG_DATA_HOME",Path.home()/".local"/"share"))/"YakIndex"
    if target.is_relative_to(data_root.resolve()) or data_root.resolve().is_relative_to(target):raise ValueError("Installation must be separate from application data")
    if a.db is not None and a.db.resolve().is_relative_to(target):raise ValueError("Database inside installation")
    target.mkdir(parents=True,exist_ok=False)
    subprocess.run([py,"-m","venv",str(target/"venv")],check=True)
    vp=target/"venv"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    subprocess.run([str(vp),"-m","pip","install","-r",str(source/"requirements.lock")],check=True)
    subprocess.run([str(vp),"-m","pip","install","--no-deps",str(source/wheels[0]["name"])],check=True)
    subprocess.run([str(vp),"-m","pip","check"],check=True)
    for name in ("Start-YakIndex.ps1","Stop-YakIndex.ps1","YakIndex-Tray.ps1","YakIndex-Shortcut.ps1","YakIndex.ico","Uninstall-YakIndex.ps1","start.sh","stop.sh","uninstall.py","upgrade.py","README.md","requirements.lock","manifest.json","NOTICE.txt","native-i18n.json"):
        shutil.copy2(source/name,target/name)
    for name in ("Start-YakIndex.cmd","Stop-YakIndex.cmd","Uninstall-YakIndex.cmd"):
        if (source/name).is_file():shutil.copy2(source/name,target/name)
    if (source/"CHANGELOG.md").is_file():shutil.copy2(source/"CHANGELOG.md",target/"CHANGELOG.md")
    if (source/"docs").is_dir():shutil.copytree(source/"docs",target/"docs")
    if (source/"integration").is_dir():shutil.copytree(source/"integration",target/"integration")
    if os.name=="nt":
        compiler=Path(os.environ["WINDIR"])/"Microsoft.NET"/"Framework64"/"v4.0.30319"/"csc.exe"
        if not compiler.is_file():compiler=compiler.parents[2]/"Framework"/"v4.0.30319"/"csc.exe"
        if not compiler.is_file():raise RuntimeError("Windows .NET Framework C# compiler unavailable")
        subprocess.run([str(compiler),"/nologo","/target:winexe","/r:System.Windows.Forms.dll","/r:System.Drawing.dll","/r:System.Web.Extensions.dll","/r:Microsoft.CSharp.dll","/win32icon:"+str(target/"YakIndex.ico"),"/out:"+str(target/"YakIndex.exe"),str(source/"YakIndex-Windows.cs")],check=True)
    (target/"installed.json").write_text(json.dumps({"version":version,"source_commit":manifest["source_commit"],"wheel_sha256":wheels[0]["sha256"],"install_dir":str(target),"built_at":manifest.get("built_at"),"installed_at":datetime.now(timezone.utc).isoformat()}),encoding="utf-8")
    if a.activate_from:
        from upgrade import activate
        print(json.dumps(activate(a.activate_from,target,a.db,not a.no_shortcut),ensure_ascii=False))
    elif os.name=="nt" and not a.no_shortcut:
        subprocess.run([str(target/"YakIndex.exe"),"--shortcut"],check=True)
    print(f"Installed {version} to {target}")
if __name__=="__main__":main()
