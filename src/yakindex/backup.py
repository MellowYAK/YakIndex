"""Verified, self-contained backup of the canonical database and content objects."""
import hashlib,json,os,shutil,sqlite3
from pathlib import Path
from . import recovery
from .workspace import uid,now

def export(s):
    folder=s.db.parent/"backups"
    folder.mkdir(parents=True,exist_ok=True)
    name=uid()
    staging=folder/("."+name+".partial")
    target=folder/name
    staging.mkdir()
    try:
        db=staging/"index.sqlite3"
        out=sqlite3.connect(db)
        out.row_factory=sqlite3.Row
        try:
            s.conn.backup(out)
            if out.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
                raise ValueError("BACKUP_DATABASE_INTEGRITY")
            objects=[]
            for row in out.execute("SELECT sha256,storage FROM source_object ORDER BY sha256"):
                h=row["sha256"]
                if row["storage"]=="external":
                    dest=recovery.object_path(out,h)
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    with recovery.object_path(s.conn,h).open("rb") as src,dest.open("xb") as dst:
                        shutil.copyfileobj(src,dst,recovery.CHUNK)
                        dst.flush();os.fsync(dst.fileno())
                recovery.verify_object(out,h)
                objects.append(h)
        finally:out.close()
        with db.open("rb") as f:db_hash=hashlib.file_digest(f,"sha256").hexdigest()
        manifest={"format":1,"created_at":now(),"database":"index.sqlite3","database_sha256":db_hash,"objects":objects}
        (staging/"manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
        staging.rename(target)
        return {"path":str(target),"integrity":"ok","created_at":manifest["created_at"],"objects":len(objects)}
    except BaseException:
        shutil.rmtree(staging,ignore_errors=True)
        raise

def verify(folder):
    folder=Path(folder)
    manifest=json.loads((folder/"manifest.json").read_text(encoding="utf-8"))
    if manifest["format"]!=1 or manifest["database"]!="index.sqlite3":raise ValueError("BACKUP_FORMAT")
    db=folder/"index.sqlite3"
    with db.open("rb") as f:
        if hashlib.file_digest(f,"sha256").hexdigest()!=manifest["database_sha256"]:raise ValueError("BACKUP_DATABASE_HASH")
    c=sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)
    c.row_factory=sqlite3.Row
    try:
        if c.execute("PRAGMA integrity_check").fetchone()[0]!="ok":raise ValueError("BACKUP_DATABASE_INTEGRITY")
        hashes=[r[0] for r in c.execute("SELECT sha256 FROM source_object ORDER BY sha256")]
        if hashes!=manifest["objects"]:raise ValueError("BACKUP_OBJECT_MANIFEST")
        for h in hashes:recovery.verify_object(c,h)
        return {"integrity":"ok","objects":len(hashes)}
    finally:c.close()

def materialize(folder,rid,cid,destination):
    """Verify the isolated backup before reconstructing any files."""
    verify(folder)
    db=Path(folder)/"index.sqlite3"
    c=sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)
    c.row_factory=sqlite3.Row
    try:
        from .materialize import materialize as restore_copy
        return restore_copy(c,rid,cid,destination)
    finally:c.close()
