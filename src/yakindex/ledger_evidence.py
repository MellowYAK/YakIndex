"""Evidence provenance and scoped search; external reports cannot advance trusted axes."""
from . import ledger
from .workspace import uid,now
SCHEMA=(
    """CREATE TABLE evidence_provenance(evidence_id TEXT PRIMARY KEY REFERENCES evidence(id),root_id TEXT NOT NULL REFERENCES root(id),kind TEXT NOT NULL,commit_id TEXT,source_ref TEXT,artifact_sha256 TEXT,observed_at TEXT NOT NULL,metadata TEXT NOT NULL)""",
    """CREATE INDEX evidence_provenance_root ON evidence_provenance(root_id,observed_at)""",
)
KINDS={"BUILD","CI","LOCAL_CHECK","DEPLOYMENT","ACTIVATION","CUSTOMER_ACCEPTANCE","OTHER"}
def claim(s,rid,vid,check_name,expected,actual,actor,metadata=None):
    v=ledger._version(s,rid,vid);m=metadata or {}
    if not isinstance(m,dict) or set(m)-{"kind","commit_id","source_ref","artifact_sha256","observed_at","exit_code"}:raise ValueError("Invalid evidence metadata")
    kind=m.get("kind","OTHER")
    if kind not in KINDS:raise ValueError("Invalid evidence kind")
    for k in ("commit_id","source_ref","artifact_sha256","observed_at"):
        if m.get(k) is not None and (not isinstance(m[k],str) or len(m[k])>500):raise ValueError("Invalid evidence metadata")
    h=m.get("artifact_sha256")
    if h is not None and (len(h)!=64 or any(x not in "0123456789abcdef" for x in h)):raise ValueError("Invalid artifact hash")
    if m.get("exit_code") is not None and type(m["exit_code"]) is not int:raise ValueError("Invalid exit code")
    eid=uid();at=now()
    with s.conn:
        s.conn.execute("INSERT INTO evidence VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(eid,vid,"EXTERNAL_CLAIM",check_name,ledger.js(expected),ledger.js(actual),"UNVERIFIED",None,None,at,None,ledger.js({}),actor))
        s.conn.execute("INSERT INTO evidence_provenance VALUES(?,?,?,?,?,?,?,?)",(eid,rid,kind,m.get("commit_id"),m.get("source_ref"),h,at,ledger.js(m)))
    return {"evidence_id":eid,"result":"UNVERIFIED","verification":ledger._state(s.conn,vid)["verification"],"version_commit":v["commit_id"]}
def search(s,rid,query="",version_id=None,limit=50,offset=0):
    s.root(rid);limit=min(200,max(1,int(limit)));offset=max(0,int(offset));q=str(query).casefold()[:200]
    if version_id:ledger._version(s,rid,version_id)
    rows=[]
    sql="""SELECT e.*,v.commit_id,v.capability_id,p.kind AS evidence_kind,p.source_ref,p.metadata AS provenance FROM evidence e JOIN capability_version v ON v.id=e.version_id JOIN capability k ON k.id=v.capability_id LEFT JOIN evidence_provenance p ON p.evidence_id=e.id AND p.root_id=k.root_id WHERE k.root_id=?"""
    args=[rid]
    if version_id:sql+=" AND e.version_id=?";args.append(version_id)
    for r in s.conn.execute(sql+" ORDER BY e.rowid DESC",args):
        d=dict(r)
        if not q or q in " ".join(str(d.get(k) or "") for k in ("check_name","result","trust","evidence_kind","source_ref","commit_id")).casefold():rows.append(d)
    return {"items":rows[offset:offset+limit],"total":len(rows),"next_cursor":offset+limit if offset+limit<len(rows) else None}
