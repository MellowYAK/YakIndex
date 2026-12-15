"""Explicit project/root registration, source provenance and stable identity."""
from pathlib import Path
from datetime import datetime,timezone
from uuid import uuid4
import platform
from urllib.parse import urlsplit
from .inventory import git

def now():
    return datetime.now(timezone.utc).isoformat()

def uid():
    return str(uuid4())

def git_meta(root):
    if not (root/".git").exists():
        return None,None,None
    def query(*args):
        try:
            return git(root,*args).decode("utf-8").strip()
        except Exception:
            return None
    remote=query("remote","get-url","origin")
    identity=None
    if remote:
        parsed=urlsplit(remote)
        if parsed.hostname and parsed.scheme in {"https","http","ssh","git"}:
            identity=parsed.hostname+parsed.path.removesuffix(".git")
        elif remote.startswith("git@") and ":" in remote:
            host,path=remote[4:].split(":",1)
            identity=host+"/"+path.removesuffix(".git")
    return identity,query("rev-parse","HEAD"),query("branch","--show-current")

def managed_root_kind(root,db):
    """Only identify verifiable product-owned data and installation/build artifacts.
    Ordinary user-selected projects under AppData or TEMP remain valid.
    """
    root=Path(root).resolve();data=Path(db).resolve().parent
    if root==data or root.is_relative_to(Path(str(Path(db).resolve())+".objects")):return "DATA"
    for folder in (root,*root.parents):
        if (folder/"installed.json").is_file() and (folder/"manifest.json").is_file() and (folder/"venv").is_dir():return "INSTALLATION"
        if (folder/"source.zip").is_file() and (folder/"source").is_dir() and (folder/"bundle").is_dir():return "BUILD"
        if (folder/".yakindex-staging").is_file():return "STAGING"
        if (folder/"pyvenv.cfg").is_file():return "TOOLCHAIN"
    return None

def register(conn,db,root,name=None,project_id=None):
    root=Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Root is not a directory")
    if managed_root_kind(root,db):
        raise ValueError("MANAGED_NON_SOURCE_ROOT")
    if Path(db).resolve().is_relative_to(root):
        raise ValueError("Database must be outside source roots")
    conn.execute("BEGIN IMMEDIATE")
    try:
        for existing in conn.execute("SELECT * FROM root"):
            other=Path(existing["path"])
            if root==other:
                if project_id and existing["project_id"]!=project_id:
                    raise ValueError("Root belongs to another project")
                conn.commit()
                return dict(existing)
            if root.is_relative_to(other) or other.is_relative_to(root):
                raise ValueError("Overlapping roots are not supported")
        identity,_,_=git_meta(root)
        if project_id:
            if not conn.execute("SELECT 1 FROM project WHERE id=?",(project_id,)).fetchone():
                raise ValueError("Unknown project")
        else:
            project_id=uid()
            conn.execute("INSERT INTO project VALUES(?,?,?,?)",(project_id,name or root.name,identity,now()))
        rid=uid()
        conn.execute("INSERT INTO root VALUES(?,?,?,?,?)",(rid,project_id,str(root),platform.node(),now()))
        conn.commit()
        return dict(conn.execute("SELECT * FROM root WHERE id=?",(rid,)).fetchone())
    except BaseException:
        conn.rollback()
        raise
