"""Owner-local, identity-preserving source relocation. No filesystem deletion."""
import platform
from pathlib import Path
from .workspace import git_meta,managed_root_kind,uid,now

SCHEMA=(
    "CREATE TABLE root_location(root_id TEXT PRIMARY KEY REFERENCES root(id),role TEXT NOT NULL CHECK(role IN ('SOURCE','ARCHIVED')),state TEXT NOT NULL CHECK(state IN ('ACTIVE','REINDEX_REQUIRED','ARCHIVED')),changed_at TEXT NOT NULL)",
    "CREATE TABLE root_location_event(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),old_path TEXT NOT NULL,new_path TEXT NOT NULL,role TEXT NOT NULL,repo_identity TEXT NOT NULL,source_commit TEXT NOT NULL,recorded_at TEXT NOT NULL)",
    "CREATE INDEX root_location_event_root ON root_location_event(root_id,recorded_at)",
)

def rebind(s,rid,expected_path,destination,displaced_root_id=None,archive_path=None):
    c=s.conn;destination=Path(destination).resolve(strict=True)
    if not destination.is_dir() or managed_root_kind(destination,s.db) or s.db.is_relative_to(destination):
        raise ValueError("INVALID_SOURCE_DESTINATION")
    archive=Path(archive_path).resolve(strict=True) if archive_path else None
    if bool(displaced_root_id)!=bool(archive):raise ValueError("ARCHIVE_SOURCE_REQUIRED")
    if archive and (not archive.is_dir() or archive==destination or archive.is_relative_to(destination) or destination.is_relative_to(archive) or managed_root_kind(archive,s.db) or s.db.is_relative_to(archive)):
        raise ValueError("INVALID_ARCHIVE_DESTINATION")
    c.execute("BEGIN IMMEDIATE")
    try:
        root=c.execute("SELECT r.*,p.repo_identity FROM root r JOIN project p ON p.id=r.project_id WHERE r.id=?",(rid,)).fetchone()
        if not root or Path(root["path"]).resolve()!=Path(expected_path).resolve():raise ValueError("STALE_ROOT_LOCATION")
        if root["machine"]!=platform.node():raise ValueError("ROOT_MACHINE_MISMATCH")
        identity,commit,_=git_meta(destination)
        if not identity or not commit or not root["repo_identity"] or identity.casefold()!=root["repo_identity"].casefold():raise ValueError("ROOT_REPOSITORY_MISMATCH")
        other=None;archive_commit=None
        if displaced_root_id:
            other=c.execute("SELECT * FROM root WHERE id=?",(displaced_root_id,)).fetchone()
            if not other or other["id"]==rid or other["project_id"]!=root["project_id"] or other["machine"]!=root["machine"] or Path(other["path"]).resolve()!=destination:raise ValueError("ROOT_DISPLACEMENT_MISMATCH")
            ai,archive_commit,_=git_meta(archive)
            if not ai or not archive_commit or ai.casefold()!=identity.casefold():raise ValueError("ARCHIVE_REPOSITORY_MISMATCH")
        ids={rid,*([displaced_root_id] if displaced_root_id else [])}
        for row in c.execute("SELECT id,path FROM root"):
            if row["id"] in ids:continue
            path=Path(row["path"]).resolve()
            for candidate in (destination,archive):
                if candidate and (path==candidate or path.is_relative_to(candidate) or candidate.is_relative_to(path)):
                    raise ValueError("OVERLAPPING_ROOT_LOCATION")
        for ident in ids:
            if c.execute("SELECT 1 FROM index_job WHERE root_id=? AND state IN ('QUEUED','RUNNING')",(ident,)).fetchone():raise ValueError("ROOT_INDEX_JOB_ACTIVE")
            if c.execute("SELECT 1 FROM restore_event WHERE root_id=? AND state IN ('PENDING','PARTIAL_RECOVERY_REQUIRED')",(ident,)).fetchone():raise ValueError("ROOT_RESTORE_ACTIVE")
            if c.execute("SELECT 1 FROM analysis_batch WHERE root_id=? AND state IN ('PENDING','CLAIMED','PROPOSED')",(ident,)).fetchone():raise ValueError("ROOT_ANALYSIS_ACTIVE")
            if c.execute("SELECT 1 FROM watch_preference WHERE root_id=? AND enabled=1",(ident,)).fetchone():raise ValueError("ROOT_WATCH_ACTIVE")
        def move(row,path,role,state,revision):
            c.execute("UPDATE root SET path=? WHERE id=?",(str(path),row["id"]))
            c.execute("INSERT INTO root_location VALUES(?,?,?,?) ON CONFLICT(root_id) DO UPDATE SET role=excluded.role,state=excluded.state,changed_at=excluded.changed_at",(row["id"],role,state,now()))
            c.execute("INSERT INTO root_location_event VALUES(?,?,?,?,?,?,?,?)",(uid(),row["id"],row["path"],str(path),role,identity,revision,now()))
        if other:move(other,archive,"ARCHIVED","ARCHIVED",archive_commit)
        move(root,destination,"SOURCE","REINDEX_REQUIRED",commit)
        c.commit()
        return {"root_id":rid,"path":str(destination),"source_commit":commit,"archived_root_id":displaced_root_id,"archive_path":str(archive) if archive else None,"state":"REINDEX_REQUIRED","preserved_root_ids":sorted(ids),"source_history_merged":False}
    except BaseException:c.rollback();raise
