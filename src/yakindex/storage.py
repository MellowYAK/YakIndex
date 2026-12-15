"""Canonical SQLite store and versioned migration."""
import sqlite3
from pathlib import Path
import os
from .graph import SCHEMA as GRAPH_SCHEMA
from .semantics import SCHEMA as SEMANTIC_SCHEMA
from .jobs import SCHEMA as JOB_SCHEMA
from .ledger import SCHEMA as LEDGER_SCHEMA

SCHEMA = """
CREATE TABLE project(id TEXT PRIMARY KEY,name TEXT NOT NULL,repo_identity TEXT,created_at TEXT NOT NULL);
CREATE TABLE root(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES project(id),path TEXT NOT NULL UNIQUE,machine TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE generation(root_id TEXT NOT NULL REFERENCES root(id),revision INTEGER NOT NULL,commit_id TEXT,branch TEXT,scanned_at TEXT NOT NULL,PRIMARY KEY(root_id,revision));
CREATE TABLE asset(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),path TEXT NOT NULL,kind TEXT NOT NULL,origin TEXT NOT NULL,size INTEGER,sha256 TEXT,file_key TEXT,status TEXT NOT NULL,first_seen TEXT NOT NULL,last_seen TEXT NOT NULL,revision INTEGER NOT NULL);
CREATE UNIQUE INDEX active_asset_path ON asset(root_id,path) WHERE status!='deleted';
CREATE INDEX asset_root ON asset(root_id,status);
CREATE TABLE asset_history(asset_id TEXT NOT NULL REFERENCES asset(id),revision INTEGER NOT NULL,path TEXT NOT NULL,kind TEXT NOT NULL,origin TEXT NOT NULL,size INTEGER,sha256 TEXT,status TEXT NOT NULL,event TEXT NOT NULL,observed_at TEXT NOT NULL,PRIMARY KEY(asset_id,revision));
PRAGMA user_version=1;
"""

def default_db():
    base=Path(os.environ.get("LOCALAPPDATA",Path.home()/"AppData"/"Local")) if os.name=="nt" else Path(os.environ.get("XDG_DATA_HOME",Path.home()/".local"/"share"))
    return base/"YakIndex"/"index.sqlite3"

def connect(db):
    db=Path(db).resolve()
    db.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(db,timeout=30)
    c.row_factory=sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA journal_mode=WAL")
    if c.execute("PRAGMA user_version").fetchone()[0]==30:return c
    c.execute("BEGIN IMMEDIATE")
    try:
        version=c.execute("PRAGMA user_version").fetchone()[0]
        if version==0:
            for stmt in SCHEMA.split(";"):
                if stmt.strip(): c.execute(stmt)
            version=1
        if version==1:
            for stmt in GRAPH_SCHEMA.split(";"):
                if stmt.strip(): c.execute(stmt)
            version=2
        if version==2:
            for stmt in SEMANTIC_SCHEMA.split(";"):
                if stmt.strip(): c.execute(stmt)
            version=3
        if version==3:
            for stmt in JOB_SCHEMA.split(";"):
                if stmt.strip(): c.execute(stmt)
            version=4
        if version==4:
            for stmt in LEDGER_SCHEMA.split(";"):
                if stmt.strip(): c.execute(stmt)
            version=5
        if version==5:
            c.execute('CREATE TABLE ui_control(control_id TEXT PRIMARY KEY,definition TEXT NOT NULL)')
            c.execute('CREATE TABLE ui_control_check(control_id TEXT NOT NULL REFERENCES ui_control(control_id),source_sha256 TEXT NOT NULL,artifact_sha256 TEXT NOT NULL,test_date TEXT NOT NULL,result TEXT NOT NULL,actual TEXT NOT NULL,PRIMARY KEY(control_id,source_sha256,artifact_sha256))')
            c.execute('PRAGMA user_version=6')
            version=6
        if version==6:
            c.execute('CREATE TABLE fs_event(id INTEGER PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),session_id TEXT NOT NULL,event_type TEXT NOT NULL,path TEXT,dest_path TEXT,observed_at TEXT NOT NULL,detail TEXT NOT NULL)')
            c.execute('CREATE INDEX fs_event_root ON fs_event(root_id,id)')
            c.execute('PRAGMA user_version=7')
            version=7
        if version==7:
            c.execute('CREATE TABLE analysis_coverage(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),asset_id TEXT NOT NULL REFERENCES asset(id),sha256 TEXT NOT NULL,state TEXT NOT NULL,note TEXT NOT NULL,actor TEXT NOT NULL,recorded_at TEXT NOT NULL)')
            c.execute('CREATE INDEX coverage_asset ON analysis_coverage(root_id,asset_id,sha256)')
            c.execute('PRAGMA user_version=8')
            version=8
        if version==8:
            c.execute("CREATE TABLE asset_annotation(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),asset_id TEXT NOT NULL REFERENCES asset(id),sha256 TEXT NOT NULL,basis_revision INTEGER NOT NULL,category TEXT NOT NULL,summary TEXT NOT NULL,tags TEXT NOT NULL,aliases TEXT NOT NULL,confidence TEXT NOT NULL,limitations TEXT NOT NULL,state TEXT NOT NULL,actor TEXT NOT NULL,created_at TEXT NOT NULL,reviewer TEXT,reviewed_at TEXT)")
            c.execute("CREATE INDEX annotation_asset ON asset_annotation(root_id,asset_id,sha256,state)")
            c.execute("CREATE VIRTUAL TABLE annotation_search USING fts5(annotation_id UNINDEXED,root_id UNINDEXED,category,summary,tags,aliases,tokenize='unicode61')")
            c.execute("PRAGMA user_version=9")
            version=9
        if version==9:
            from .recovery import SCHEMA as RECOVERY_SCHEMA
            for statement in RECOVERY_SCHEMA:c.execute(statement)
            c.execute("PRAGMA user_version=10")
            version=10
        if version==10:
            c.execute("CREATE TABLE index_activity(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES root(id),pid INTEGER NOT NULL,started_at TEXT NOT NULL,finished_at TEXT,state TEXT NOT NULL,result TEXT)")
            c.execute("CREATE INDEX activity_root ON index_activity(root_id,started_at)")
            c.execute("PRAGMA user_version=11")
            version=11
        if version==11:
            from .project_inventory import SCHEMA as INVENTORY_SCHEMA
            for statement in INVENTORY_SCHEMA:c.execute(statement)
            c.execute("ALTER TABLE index_job ADD COLUMN request_key TEXT")
            c.execute("ALTER TABLE index_job ADD COLUMN runner_pid INTEGER")
            c.execute("CREATE UNIQUE INDEX index_job_request ON index_job(root_id,request_key) WHERE request_key IS NOT NULL")
            c.execute("PRAGMA user_version=12")
            version=12
        if version==12:
            c.execute("ALTER TABLE source_object ADD COLUMN storage TEXT NOT NULL DEFAULT 'inline'")
            c.execute("CREATE TABLE source_revision(checkpoint_id TEXT PRIMARY KEY REFERENCES source_checkpoint(id),root_id TEXT NOT NULL REFERENCES root(id),revision INTEGER NOT NULL,summary TEXT NOT NULL)")
            c.execute("CREATE INDEX source_revision_root ON source_revision(root_id,revision)")
            c.execute("PRAGMA user_version=13")
            version=13
        if version==13:
            c.execute("CREATE TABLE watch_preference(root_id TEXT PRIMARY KEY REFERENCES root(id),enabled INTEGER NOT NULL CHECK(enabled IN (0,1)))")
            c.execute("PRAGMA user_version=14")
            version=14
        if version==14:
            c.execute("CREATE TABLE checkpoint_pin(checkpoint_id TEXT PRIMARY KEY REFERENCES source_checkpoint(id),pinned_at TEXT NOT NULL)")
            c.execute("PRAGMA user_version=15")
            version=15
        if version==15:
            c.execute("CREATE TABLE request_audit(id TEXT PRIMARY KEY,root_id TEXT REFERENCES root(id),operation TEXT NOT NULL,role TEXT NOT NULL,channel TEXT NOT NULL,started_at TEXT NOT NULL,finished_at TEXT,duration_ms INTEGER,state TEXT NOT NULL,error_code TEXT,basis_revision INTEGER,job_id TEXT,batch_id TEXT)")
            c.execute("CREATE INDEX request_audit_root ON request_audit(root_id,started_at)")
            c.execute("CREATE INDEX request_audit_job ON request_audit(job_id)")
            c.execute("PRAGMA user_version=16")
            version=16
        if version==16:
            from .future_features import SCHEMA as FEATURE_SCHEMA
            for statement in FEATURE_SCHEMA:c.execute(statement)
            c.execute("PRAGMA user_version=17")
            version=17
        if version==17:
            from .feature_images import SCHEMA as IMAGE_SCHEMA
            for statement in IMAGE_SCHEMA:c.execute(statement)
            c.execute("PRAGMA user_version=18")
            version=18
        if version==18:
            from .semantic_delta import SCHEMA as DELTA_SCHEMA
            for statement in DELTA_SCHEMA:c.execute(statement)
            for column in ("lease_generation INTEGER NOT NULL DEFAULT 0","lease_owner TEXT","lease_expires_at TEXT","heartbeat_at TEXT","attempt INTEGER NOT NULL DEFAULT 0","basis_revision INTEGER","request_id TEXT"):
                c.execute("ALTER TABLE index_job ADD COLUMN "+column)
            for column in ("lease_generation INTEGER NOT NULL DEFAULT 0","lease_owner TEXT","lease_expires_at TEXT","heartbeat_at TEXT","lease_seconds INTEGER","attempt INTEGER NOT NULL DEFAULT 0","request_id TEXT"):
                c.execute("ALTER TABLE analysis_batch ADD COLUMN "+column)
            c.execute("CREATE TABLE feature_reconciliation(feature_id TEXT PRIMARY KEY REFERENCES future_feature(id),root_id TEXT NOT NULL REFERENCES root(id),basis INTEGER NOT NULL,digest TEXT NOT NULL,payload TEXT NOT NULL)")
            c.execute("PRAGMA user_version=19")
            version=19
        if version==19:
            from .functional_profiles import SCHEMA as PROFILE_SCHEMA
            for statement in PROFILE_SCHEMA:c.execute(statement)
            c.execute("PRAGMA user_version=20")
            version=20
        if version==20:
            from .universal_workflow import SCHEMA as WORKFLOW_SCHEMA
            from .ledger_evidence import SCHEMA as EVIDENCE_SCHEMA
            for statement in WORKFLOW_SCHEMA+EVIDENCE_SCHEMA:c.execute(statement)
            c.execute("CREATE TABLE checkpoint_context(checkpoint_id TEXT PRIMARY KEY REFERENCES source_checkpoint(id),root_id TEXT NOT NULL REFERENCES root(id),basis INTEGER NOT NULL,capability_id TEXT REFERENCES capability(id),feature_id TEXT REFERENCES future_feature(id))")
            c.execute("CREATE TABLE work_session_feature(session_id TEXT NOT NULL REFERENCES work_session(id),feature_id TEXT NOT NULL REFERENCES future_feature(id),PRIMARY KEY(session_id,feature_id))")
            c.execute("PRAGMA user_version=21")
            version=21
        if version==21:
            c.execute("ALTER TABLE request_audit ADD COLUMN response_json_bytes INTEGER")
            c.execute("ALTER TABLE request_audit ADD COLUMN source_read_bytes INTEGER")
            c.execute("PRAGMA user_version=22")
            version=22
        if version==22:
            from .deep_review import SCHEMA as DEEP_SCHEMA
            for statement in DEEP_SCHEMA:c.execute(statement)
            c.execute("PRAGMA user_version=23")
            version=23
        if version==23:
            from .localized_metadata import SCHEMA as LOCALE_SCHEMA
            for statement in LOCALE_SCHEMA:c.execute(statement)
            c.execute("PRAGMA user_version=24")
            version=24
        if version==24:
            from .root_locations import SCHEMA as ROOT_SCHEMA
            for statement in ROOT_SCHEMA:c.execute(statement)
            c.execute("PRAGMA user_version=25")
            version=25
        if version==25:
            from .review_queue import SCHEMA as QUEUE_SCHEMA
            for statement in QUEUE_SCHEMA:c.execute(statement)
            c.execute("PRAGMA user_version=26")
            version=26
        if version==26:
            from .review_impact import SCHEMA as IMPACT_SCHEMA
            for statement in IMPACT_SCHEMA:c.execute(statement)
            c.execute("PRAGMA user_version=27")
            version=27
        if version==27:
            from .review_impact import HISTORY_SCHEMA
            for statement in HISTORY_SCHEMA:c.execute(statement)
            c.execute("PRAGMA user_version=28")
            version=28
        if version==28:
            from .review_queue import REQUEST_SCHEMA
            for statement in REQUEST_SCHEMA:c.execute(statement)
            c.execute("PRAGMA user_version=29")
            version=29
        if version==29:
            from .knowledge_merge import SCHEMA as MERGE_SCHEMA
            for statement in MERGE_SCHEMA:c.execute(statement)
            c.execute("PRAGMA user_version=30")
            version=30
        if version!=30:
            raise ValueError("Unsupported database schema")
        c.commit()
    except BaseException:
        c.rollback()
        c.close()
        raise
    return c
