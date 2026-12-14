"""Immutable complete-revision export to a new, owner-chosen directory."""
import json,stat
from pathlib import Path
from . import recovery
from .workspace import uid,now

def materialize(c,rid,cid,destination):
    root=c.execute("SELECT path FROM root WHERE id=?",(rid,)).fetchone()
    if not root:raise ValueError("RECOVERY_ROOT_UNKNOWN")
    row=c.execute("SELECT p.kind,r.summary FROM source_checkpoint p JOIN source_revision r ON r.checkpoint_id=p.id WHERE p.id=? AND p.root_id=? AND r.root_id=?",(cid,rid,rid)).fetchone()
    if not row or row["kind"]!="AUTO_PROJECT" or json.loads(row["summary"]).get("state")!="COMPLETE":
        raise ValueError("RECOVERY_COMPLETE_REVISION_REQUIRED")
    files=[dict(f) for f in c.execute("SELECT path,sha256,mode FROM checkpoint_file WHERE checkpoint_id=? ORDER BY path",(cid,))]
    if len(files)!=json.loads(row["summary"])["files"]:raise ValueError("RECOVERY_MANIFEST_MISMATCH")
    dest=Path(destination)
    if not dest.is_absolute():raise ValueError("RECOVERY_ABSOLUTE_DESTINATION_REQUIRED")
    parent=dest.parent.resolve(strict=True)
    dest=parent/dest.name
    if dest.exists() or dest.is_symlink():raise ValueError("RECOVERY_DESTINATION_EXISTS")
    db=Path(c.execute("PRAGMA database_list").fetchone()[2]).resolve()
    if dest.is_relative_to(db.parent):raise ValueError("RECOVERY_DESTINATION_INSIDE_STATE")
    for r in c.execute("SELECT path FROM root"):
        if dest.is_relative_to(Path(r[0]).resolve()):
            raise ValueError("RECOVERY_DESTINATION_INSIDE_REGISTERED_ROOT")
    for f in files:
        if f["sha256"] is None:raise ValueError("RECOVERY_MANIFEST_MISMATCH")
        recovery.verify_object(c,f["sha256"])
    # Exclusive destination creation: never overwrite a pre-existing directory.
    # A sibling journal survives interruption and marks incomplete output.
    jid=uid()
    journal=parent/(".yakindex-materialize-"+jid+".json")
    entry={"id":jid,"checkpoint_id":cid,"destination":str(dest),"files":len(files),"state":"PENDING","created_at":now()}
    with journal.open("x",encoding="utf-8") as stream:json.dump(entry,stream)
    try:
        dest.mkdir(exist_ok=False)
        for f in files:
            recovery.write(c,dest,f["path"],f["sha256"],f["mode"],None,None)
        for f in files:
            if recovery.inspect_file(dest,f["path"])[:2]!=(f["sha256"],f["mode"]):
                raise ValueError("RECOVERY_READBACK_FAILED")
        entry["state"]="COMPLETE"
    except BaseException:
        entry["state"]="INCOMPLETE"
        raise
    finally:
        entry["updated_at"]=now()
        tmp=journal.with_suffix(".tmp")
        with tmp.open("x",encoding="utf-8") as stream:json.dump(entry,stream)
        tmp.replace(journal)
    return {**entry,"journal":str(journal),"runtime_reverification_required":True}
