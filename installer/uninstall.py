"""Explicit local installation removal, preserving external state."""
import argparse,json,os,shutil,subprocess,sys
from pathlib import Path
def main():
    p=argparse.ArgumentParser();p.add_argument("--confirm-remove",action="store_true",required=True);p.add_argument("--db",type=Path);a=p.parse_args()
    root=Path(__file__).resolve().parent
    marker=json.loads((root/"installed.json").read_text(encoding="utf-8"))
    if Path(marker["install_dir"]).resolve()!=root:raise ValueError("Installation marker mismatch")
    py=root/"venv"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    if a.db is None:
        a.db=Path(subprocess.check_output([str(py),"-c","from yakindex.storage import default_db;print(default_db())"],text=True).strip())
    if a.db.resolve().is_relative_to(root):raise ValueError("Database inside installation")
    for module in ("launcher","mcp_control"):
        active=json.loads(subprocess.check_output([str(py),"-m","yakindex."+module,"status","--db",str(a.db)],text=True))
        if active["state"] not in {"ACTIVE","STOPPED"} or active["state"]=="ACTIVE" and active["version"]!=marker["version"]:
            raise ValueError("Different or unreachable active installation; stop it explicitly before removal")
    if os.name=="nt" and (root/"YakIndex.exe").is_file():
        subprocess.run([str(root/"YakIndex.exe"),"--close-existing","--db",str(a.db)],check=True)
        subprocess.run([str(root/"YakIndex.exe"),"--remove-shortcut"],check=True)
    subprocess.run([str(py),"-m","yakindex.launcher","stop","--db",str(a.db)],check=True)
    if Path(sys.executable).resolve().is_relative_to(root):raise ValueError("Run using external Python")
    os.chdir(root.parent);shutil.rmtree(root)
    print("Removed application; external data retained.")
if __name__=="__main__":main()
