"""Conservative, owner-only CAS maintenance.

All retained history is a GC root. There is deliberately no age-based history
deletion. Preview and confirmation bind the exact candidates; recheck under
the same SQLite writer lock used by capture before unlinking any object.
"""
import hashlib,json,sqlite3,stat
from pathlib import Path
from . import recovery
from .workspace import now

POLICY="RETAIN_ALL_HISTORY"
def valid_hash(h):
    return isinstance(h,str) and len(h)==64 and all(x in "0123456789abcdef" for x in h)

def _no_links(path):
    st=path.lstat()
    if stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:
        raise ValueError("GC_LINK_OR_JUNCTION")
    return st

def _backup_roots(s):
    folder=s.db.parent/"backups"
    protected=set()
    if not folder.exists():return protected
    _no_links(folder)
    for p in folder.iterdir():
        st=_no_links(p)
        if p.name.startswith(".") and p.name.endswith(".partial"):
            raise ValueError("GC_BACKUP_IN_PROGRESS_OR_UNRESOLVED")
        if stat.S_ISDIR(st.st_mode):
            manifest=p/"manifest.json"
            if not manifest.is_file():raise ValueError("GC_BACKUP_MANIFEST_MISSING")
            _no_links(manifest)
            doc=json.loads(manifest.read_text(encoding="utf-8"))
            values=doc.get("objects")
            if doc.get("format") not in {1,2} or not isinstance(values,list) or not all(valid_hash(h) for h in values):
                raise ValueError("GC_BACKUP_MANIFEST_INVALID")
            protected.update(values)
        elif stat.S_ISREG(st.st_mode) and p.suffix==".sqlite3":
            # Older DB-only backup files may still need the live object store.
            c=sqlite3.connect(p.resolve().as_uri()+"?mode=ro",uri=True)
            try:
                if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_object'").fetchone():
                    values=[r[0] for r in c.execute("SELECT sha256 FROM source_object")]
                    if not all(valid_hash(h) for h in values):raise ValueError("GC_LEGACY_BACKUP_INVALID")
                    protected.update(values)
            finally:c.close()
        else:raise ValueError("GC_UNKNOWN_BACKUP_ENTRY")
    return protected

def _protected(s):
    c=s.conn
    # Asset history is intentionally retained even if no checkpoint captured
    # those bytes. Never delete a candidate based on only the current tree.
    keep=set()
    for sql in ("SELECT sha256 FROM checkpoint_file WHERE sha256 IS NOT NULL",
                "SELECT sha256 FROM asset WHERE sha256 IS NOT NULL",
                "SELECT sha256 FROM asset_history WHERE sha256 IS NOT NULL",
                "SELECT sha256 FROM capability_asset",
                "SELECT sha256 FROM future_feature_link WHERE sha256<>''",
                "SELECT json_extract(j.value,'$.sha256') FROM capability_version v,json_each(v.source_basis) j"):
        for row in c.execute(sql):
            if row[0] is not None:
                if not valid_hash(row[0]):raise ValueError("GC_REFERENCE_INVALID")
                keep.add(row[0])
    def visit(x):
        if isinstance(x,dict):
            for k,v in x.items():
                if k in {"sha256","current_sha256","target_sha256","old_sha256","new_sha256","source_sha256"} and v is not None:
                    if not valid_hash(v):raise ValueError("GC_JOURNAL_HASH_INVALID")
                    keep.add(v)
                else:visit(v)
        elif isinstance(x,list):
            for v in x:visit(v)
    for row in c.execute("SELECT plan FROM restore_event"):
        visit(json.loads(row[0]))
    for sql in ("SELECT assets FROM analysis_batch","SELECT payload FROM proposal","SELECT payload FROM functional_profile"):
        for row in c.execute(sql):visit(json.loads(row[0]))
    for row in c.execute("SELECT sha256 FROM analysis_coverage UNION SELECT sha256 FROM asset_annotation"):
        if row[0] is not None:
            if not valid_hash(row[0]):raise ValueError("GC_REFERENCE_INVALID")
            keep.add(row[0])
    tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table,column in (("deep_snapshot","sha256"),("symbol_snapshot","sha256")):
        if table in tables:
            for row in c.execute("SELECT "+column+" FROM "+table):
                if not valid_hash(row[0]):raise ValueError("GC_REFERENCE_INVALID")
                keep.add(row[0])
    for table,column in (("semantic_delta","payload"),("deep_review_impact_history","evidence")):
        if table in tables:
            for row in c.execute("SELECT "+column+" FROM "+table):visit(json.loads(row[0]))
    keep.update(_backup_roots(s))
    return keep

def _external(s):
    root=recovery.object_path(s.conn,"0"*64).parent.parent
    if not root.exists():return {}
    _no_links(root.parent);_no_links(root)
    result={}
    for prefix in root.iterdir():
        st=_no_links(prefix)
        if not stat.S_ISDIR(st.st_mode) or len(prefix.name)!=2 or not all(x in "0123456789abcdef" for x in prefix.name):
            continue
        for p in prefix.iterdir():
            st=_no_links(p)
            if not valid_hash(p.name) or p.name[:2]!=prefix.name or not stat.S_ISREG(st.st_mode):
                # Incomplete staging files are never GC candidates.
                continue
            result[p.name]={"bytes":st.st_size,"mtime_ns":st.st_mtime_ns}
    return result

def _plan(s):
    c=s.conn;keep=_protected(s);files=_external(s)
    rows={r["sha256"]:dict(r) for r in c.execute("SELECT sha256,storage,length(content) AS bytes FROM source_object")}
    if any(not valid_hash(h) or r["storage"] not in {"inline","external"} for h,r in rows.items()):
        raise ValueError("GC_OBJECT_RECORD_INVALID")
    items=[]
    for h in sorted((rows.keys()|files.keys())-keep):
        row=rows.get(h);file=files.get(h)
        # Keep unexpected duplicates until separately investigated.
        if row and row["storage"]=="inline" and file:continue
        if file:
            path=recovery.object_path(c,h)
            with path.open("rb") as f:
                if hashlib.file_digest(f,"sha256").hexdigest()!=h:continue
        if row and row["storage"]=="inline":
            try:recovery.verify_object(c,h)
            except ValueError:continue
        items.append({"sha256":h,"storage":row["storage"] if row else "unregistered",
                      "bytes":file["bytes"] if file else row["bytes"],"file":file})
    basis={"policy":POLICY,"items":items}
    proof=hashlib.sha256(json.dumps(basis,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return {**basis,"confirmation":"GC "+proof,"protected_hashes":len(keep),
            "pinned_checkpoints":c.execute("SELECT count(*) FROM checkpoint_pin").fetchone()[0],
            "candidate_bytes":sum(x["bytes"] for x in items),"candidate_objects":len(items)}

def preview(s):
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:return _plan(s)
    finally:c.rollback()

def pin(s,rid,cid,pinned):
    if type(pinned) is not bool:raise ValueError("GC_PIN_BOOLEAN_REQUIRED")
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        recovery.entries(s,rid,cid)
        if pinned:c.execute("INSERT OR IGNORE INTO checkpoint_pin(checkpoint_id,pinned_at) VALUES(?,?)",(cid,now()))
        else:c.execute("DELETE FROM checkpoint_pin WHERE checkpoint_id=?",(cid,))
        c.commit()
        return {"checkpoint_id":cid,"pinned":pinned,"policy":POLICY}
    except BaseException:c.rollback();raise

def collect(s,confirmation):
    c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        plan=_plan(s)
        if confirmation!=plan["confirmation"]:raise ValueError("GC_PLAN_CHANGED")
        items=plan["items"]
        # Commit removal of unreferenced records BEFORE unlinking bytes. A crash
        # leaves an unregistered blob, never a retained record with lost data.
        for item in items:
            c.execute("DELETE FROM source_object WHERE sha256=?",(item["sha256"],))
        c.commit()
    except BaseException:c.rollback();raise
    removed=[];skipped=[]
    c.execute("BEGIN IMMEDIATE")
    try:
        keep=_protected(s)
        for item in items:
            h=item["sha256"]
            if h in keep or c.execute("SELECT 1 FROM source_object WHERE sha256=?",(h,)).fetchone():
                skipped.append({"sha256":h,"reason":"GC_NEW_REFERENCE"});continue
            if item["file"] is not None:
                p=recovery.object_path(c,h)
                try:
                    _no_links(p.parent.parent.parent);_no_links(p.parent.parent);_no_links(p.parent)
                    st=_no_links(p)
                    if not stat.S_ISREG(st.st_mode) or {"bytes":st.st_size,"mtime_ns":st.st_mtime_ns}!=item["file"]:
                        raise ValueError("GC_OBJECT_CHANGED")
                    with p.open("rb") as f:
                        if hashlib.file_digest(f,"sha256").hexdigest()!=h:raise ValueError("GC_OBJECT_CHANGED")
                    p.unlink()
                except (OSError,ValueError) as exc:
                    skipped.append({"sha256":h,"reason":type(exc).__name__});continue
            removed.append(h)
        c.commit()
    except BaseException:c.rollback();raise
    return {"state":"PARTIAL" if skipped else "COMPLETE","policy":POLICY,
            "removed":removed,"skipped":skipped,"retained_history":True}
