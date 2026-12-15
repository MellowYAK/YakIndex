"""Verified, self-contained backup of the canonical database and content objects."""
import hashlib,json,os,shutil,sqlite3
from pathlib import Path
import stat
from .release_evidence import checked_file,file_hash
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
            evidence_hashes=[r[0] for r in out.execute("SELECT DISTINCT artifact_sha256 FROM evidence WHERE trust='LOCAL_CHECK' AND artifact_sha256 IS NOT NULL")]
        finally:out.close()
        attachments=[]
        def add_file(source,name):
            if not source.is_file():raise ValueError("BACKUP_ATTACHMENT_MISSING")
            st=source.lstat()
            if stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:raise ValueError("BACKUP_ATTACHMENT_LINK")
            dest=staging/name;dest.parent.mkdir(parents=True,exist_ok=True)
            with source.open("rb") as src,dest.open("xb") as dst:
                shutil.copyfileobj(src,dst,recovery.CHUNK);dst.flush();os.fsync(dst.fileno())
            h=file_hash(dest);attachments.append({"name":name,"sha256":h})
            return h
        for h in evidence_hashes:
            if len(h)!=64 or any(x not in "0123456789abcdef" for x in h):raise ValueError("BACKUP_EVIDENCE_HASH")
            if add_file(s.db.parent/"evidence"/(h+".bin"),"evidence/"+h+".bin")!=h:raise ValueError("BACKUP_EVIDENCE_HASH")
        # These are owner-local snapshots, never returned as MCP payloads.
        for suffix in (".mcp-config.json",".ports.json",".ui-preferences.json"):
            source=s.db.with_name(s.db.name+suffix)
            if source.exists():add_file(source,"index.sqlite3"+suffix)
        oauth=s.db.with_name(s.db.name+".oauth.sqlite3")
        if oauth.exists():
            st=oauth.lstat()
            if not stat.S_ISREG(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:raise ValueError("BACKUP_ATTACHMENT_LINK")
            dest=staging/"index.sqlite3.oauth.sqlite3"
            src=sqlite3.connect(oauth.resolve().as_uri()+"?mode=ro",uri=True);dst=sqlite3.connect(dest)
            try:
                src.backup(dst)
                if dst.execute("PRAGMA integrity_check").fetchone()[0]!="ok":raise ValueError("BACKUP_OAUTH_INTEGRITY")
            finally:src.close();dst.close()
            attachments.append({"name":dest.name,"sha256":file_hash(dest)})
        with db.open("rb") as f:db_hash=hashlib.file_digest(f,"sha256").hexdigest()
        manifest={"format":2,"created_at":now(),"database":"index.sqlite3","database_sha256":db_hash,"objects":objects,"attachments":attachments,"sidecar_consistency":"SEPARATE_OWNER_LOCAL_SNAPSHOTS"}
        (staging/"manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
        staging.rename(target)
        return {"path":str(target),"integrity":"ok","created_at":manifest["created_at"],"objects":len(objects)}
    except BaseException:
        shutil.rmtree(staging,ignore_errors=True)
        raise

def verify(folder):
    folder=Path(folder)
    folder=folder.resolve(strict=True)
    manifest=json.loads(checked_file(folder,"manifest.json").read_text(encoding="utf-8"))
    if manifest["format"] not in {1,2} or manifest["database"]!="index.sqlite3":raise ValueError("BACKUP_FORMAT")
    db=checked_file(folder,"index.sqlite3")
    with db.open("rb") as f:
        if hashlib.file_digest(f,"sha256").hexdigest()!=manifest["database_sha256"]:raise ValueError("BACKUP_DATABASE_HASH")
    c=sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)
    c.row_factory=sqlite3.Row
    try:
        if c.execute("PRAGMA integrity_check").fetchone()[0]!="ok":raise ValueError("BACKUP_DATABASE_INTEGRITY")
        hashes=[r[0] for r in c.execute("SELECT sha256 FROM source_object ORDER BY sha256")]
        if hashes!=manifest["objects"]:raise ValueError("BACKUP_OBJECT_MANIFEST")
        for h in hashes:recovery.verify_object(c,h)
        attachments=manifest.get("attachments",[])
        names=set()
        for item in attachments:
            name=item["name"]
            if name in names:raise ValueError("BACKUP_ATTACHMENT_DUPLICATE")
            names.add(name)
            if not (name in {"index.sqlite3.mcp-config.json","index.sqlite3.ports.json","index.sqlite3.oauth.sqlite3","index.sqlite3.ui-preferences.json"} or (name.startswith("evidence/") and len(name)==len("evidence/")+64+4 and name.endswith(".bin"))):raise ValueError("BACKUP_ATTACHMENT_INVALID")
            if name.startswith("evidence/") and name[9:-4]!=item["sha256"]:raise ValueError("BACKUP_EVIDENCE_HASH")
            if file_hash(checked_file(folder,name))!=item["sha256"]:raise ValueError("BACKUP_ATTACHMENT_HASH")
        if manifest["format"]==2:
            expected={"evidence/"+r[0]+".bin" for r in c.execute("SELECT DISTINCT artifact_sha256 FROM evidence WHERE trust='LOCAL_CHECK' AND artifact_sha256 IS NOT NULL")}
            if not expected<=names:raise ValueError("BACKUP_ATTACHMENT_MISSING")
        return {"integrity":"ok","objects":len(hashes),"attachments":len(attachments),"format":manifest["format"]}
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


def materialize_knowledge(folder,destination,live_db=None):
    """Copy a verified knowledge backup into a new isolated directory, never activate it."""
    source=Path(folder).resolve(strict=True);verified=verify(source)
    dest=Path(destination)
    if not dest.is_absolute():raise ValueError("RECOVERY_ABSOLUTE_DESTINATION_REQUIRED")
    dest=dest.parent.resolve(strict=True)/dest.name
    if dest.exists() or dest.is_symlink() or dest.is_relative_to(source):raise ValueError("RECOVERY_DESTINATION_EXISTS_OR_INSIDE_BACKUP")
    if live_db is not None and dest.is_relative_to(Path(live_db).resolve().parent):raise ValueError("RECOVERY_DESTINATION_INSIDE_LIVE_STATE")
    manifest=json.loads((source/"manifest.json").read_text(encoding="utf-8"))
    from contextlib import closing
    with closing(sqlite3.connect((source/"index.sqlite3").as_uri()+"?mode=ro",uri=True)) as c:
        for row in c.execute("SELECT path FROM root"):
            if dest.is_relative_to(Path(row[0]).resolve()):raise ValueError("RECOVERY_DESTINATION_INSIDE_REGISTERED_ROOT")
    staging=dest.parent/(".yakindex-knowledge-"+uid()+".partial");staging.mkdir()
    try:
        names=["manifest.json","index.sqlite3"]+[x["name"] for x in manifest.get("attachments",[])]
        for name in names:
            target=staging/name;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(checked_file(source,name),target)
        with closing(sqlite3.connect((source/"index.sqlite3").as_uri()+"?mode=ro",uri=True)) as c:
            c.row_factory=sqlite3.Row
            for row in c.execute("SELECT sha256,storage FROM source_object WHERE storage='external'"):
                p=recovery.object_path(c,row["sha256"])
                rel=p.relative_to(source).as_posix()
                target=staging/rel;target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(checked_file(source,rel),target)
        verify(staging)
        if dest.exists() or dest.is_symlink():raise ValueError("RECOVERY_DESTINATION_EXISTS")
        staging.rename(dest)
        return {"path":str(dest),"state":"MATERIALIZED_NOT_ACTIVATED","integrity":verified["integrity"],"schema_migration":"OWNER_REQUIRED_ON_NEW_COPY"}
    except BaseException:
        # Retain partial output for explicit owner recovery; never overwrite a live database.
        raise
