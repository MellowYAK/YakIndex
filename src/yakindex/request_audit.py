"""Structured operation audit. Never store request bodies, tokens, paths or source."""
import time,uuid,os
from datetime import datetime,timezone,timedelta
from contextvars import ContextVar
current_request=ContextVar("yakindex_request_id",default=None)
source_read_bytes=ContextVar("yakindex_source_read_bytes",default=0)
def record_source_bytes(n):
    source_read_bytes.set(source_read_bytes.get()+max(0,int(n)))

from .workspace import uid,now

def identifier(value):
    try:return str(uuid.UUID(value)) if isinstance(value,str) else None
    except ValueError:return None

def code_for(result):
    if result.get("status")=="ok":return "OK"
    errors=result.get("errors") or []
    message=str(errors[0]) if errors else ""
    if "BATCH_NOT_PENDING" in message:return "BATCH_NOT_PENDING"
    if "outside scope" in message.lower() or "outside granted scope" in message.lower():return "SCOPE_DENIED"
    if "outside granted role" in message.lower() or "OWNER_LOCAL_OPERATION_REQUIRED" in message:return "ROLE_DENIED"
    if "stale" in message.lower():return "STALE_BASIS"
    if "shutting down" in message.lower() or "shutdown in progress" in message.lower():return "SHUTTING_DOWN"
    if message in {"LEASE_REQUIRED","LEASE_FENCED","LEASE_ACTIVE","BATCH_NOT_PENDING","BATCH_REVIEW_PENDING","BATCH_BASIS_CHANGED","LEASE_INVALID","BATCH_OUTSIDE_SCOPE"}:return message
    if "conflict" in message.lower():return "CONFLICT"
    if "invalid" in message.lower() or "required" in message.lower():return "VALIDATION_ERROR"
    return "OPERATION_ERROR"

def retention_days():
    # Owner-local configuration; unlimited retention by default.
    try:return max(0,int(os.environ.get("YAKINDEX_REQUEST_AUDIT_RETENTION_DAYS","0")))
    except (ValueError,OverflowError):return 0

def prune(c):
    days=retention_days()
    if not days:return
    try:cutoff=(datetime.now(timezone.utc)-timedelta(days=days)).isoformat()
    except OverflowError:return
    # Retain incomplete requests and job/batch correlations; never touch source or ledger.
    c.execute("DELETE FROM request_audit WHERE id IN (SELECT id FROM request_audit WHERE state IN ('COMPLETE','ERROR') AND finished_at<? AND job_id IS NULL AND batch_id IS NULL LIMIT 200)",(cutoff,))

def begin(db,op,rid,role,channel):
    from .storage import connect
    ident=uid();start=time.monotonic()
    c=connect(db)
    try:
        with c:c.execute("INSERT INTO request_audit(id,root_id,operation,role,channel,started_at,state) VALUES(?,?,?,?,?,?,'STARTED')",
                         (ident,rid,op,role,channel,now()))
    finally:c.close()
    return ident,start

def finish(db,ident,start,result,failed=False,read_bytes=0):
    import json
    try:response_bytes=len(json.dumps(result,ensure_ascii=False,separators=(",",":")).encode("utf-8"))
    except (TypeError,ValueError):response_bytes=None
    from .storage import connect
    data=result.get("data")
    data=data if isinstance(data,dict) else {}
    job=identifier(data.get("job_id")) or (identifier(data.get("id")) if data.get("state") in {"QUEUED","RUNNING","COMPLETE","PARTIAL","FAILED","CANCELLED","UNCONFIRMED"} else None)
    batch=identifier(data.get("batch_id"))
    c=connect(db)
    try:
        with c:c.execute("UPDATE request_audit SET finished_at=?,duration_ms=?,state=?,error_code=?,basis_revision=?,job_id=?,batch_id=?,response_json_bytes=?,source_read_bytes=? WHERE id=?",
            (now(),round((time.monotonic()-start)*1000), "ERROR" if failed or result.get("status")!="ok" else "COMPLETE",
             "INTERNAL_ERROR" if failed else code_for(result),result.get("basis_revision"),job,batch,response_bytes,read_bytes,ident))
        with c:prune(c)
    finally:c.close()

def listing(s,rid,limit=50,offset=0):
    s.root(rid)
    limit=min(200,max(1,int(limit)));offset=max(0,int(offset))
    rows=[dict(r) for r in s.conn.execute("SELECT * FROM request_audit WHERE root_id=? ORDER BY rowid DESC LIMIT ? OFFSET ?",(rid,limit+1,offset))]
    return {"items":rows[:limit],"next_cursor":offset+limit if len(rows)>limit else None,"scope":"AUTHORIZED_ROOT_ONLY","payloads_stored":False}
