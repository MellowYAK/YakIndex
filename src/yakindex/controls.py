"""Local control inventory and append-only real browser check evidence."""
import hashlib,json
from pathlib import Path
from .storage import connect
def record(db,manifest,report,source):
    raw=Path(report).read_bytes()
    r=json.loads(raw)
    if not r.get("passed"):raise ValueError("Failed browser report")
    digest=hashlib.sha256(raw).hexdigest()
    results={x["id"]:x for x in r["checks"]}
    c=connect(db)
    try:
        with c:
            for item in json.loads(Path(manifest).read_text(encoding="utf-8")):
                control=item["id"];check=results.get(item["check"])
                c.execute("INSERT INTO ui_control(control_id,definition) VALUES(?,?) ON CONFLICT(control_id) DO UPDATE SET definition=excluded.definition",(control,json.dumps(item)))
                if check:
                    c.execute("INSERT OR IGNORE INTO ui_control_check(control_id,source_sha256,artifact_sha256,test_date,result,actual) VALUES(?,?,?,?,?,?)",(control,source,digest,check["at"],check["result"],check["actual"]))
        return {"controls":c.execute("SELECT count(*) FROM ui_control").fetchone()[0],"covered":c.execute("SELECT count(DISTINCT control_id) FROM ui_control_check WHERE source_sha256=? AND result='PASS'",(source,)).fetchone()[0],"report_sha256":digest}
    finally:c.close()
