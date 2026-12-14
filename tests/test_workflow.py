import tempfile,unittest
from pathlib import Path
from yakindex.service import Service
from yakindex.access import Access

class Workflow(unittest.TestCase):
    def test_prepare_audit_scope_and_reuse(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);root=base/"project";root.mkdir();(root/"hello.py").write_text("def hello():\n    return 42\n")
            db=base/"state"/"index.sqlite3";s=Service(db);rid=s.register(root)["id"];s.close()
            read=Access(db,[rid],"read");write=Access(db,[rid],"write")
            self.assertEqual(read.call("work_prepare",rid)["status"],"error")
            self.assertEqual(write.call("work_prepare","outside")["status"],"error")
            self.assertEqual(read.call("work_audit",rid)["data"]["state"],"TECHNICAL_REFRESH_REQUIRED")
            first=write.call("work_prepare",rid,request_key="first")["data"]
            self.assertEqual(first["job_state"],"COMPLETE")
            self.assertTrue(first["audit"]["technical"]["graph_current"])
            self.assertEqual(first["audit"]["semantic"]["coverage_pending"],1)
            self.assertEqual(first["audit"]["semantic"]["catalog_missing"],1)
            self.assertEqual(first["audit"]["state"],"SEMANTIC_WORK_PENDING")
            self.assertEqual(write.call("work_prepare",rid,request_key="first")["data"]["job_id"],first["job_id"])
            second=write.call("work_prepare",rid,request_key="second")["data"]
            self.assertEqual(second["local_work"]["revision"],first["local_work"]["revision"])
            self.assertEqual(second["local_work"]["graph"]["state"],"unchanged")
            self.assertEqual(read.call("work_audit",rid)["data"]["semantic"],first["audit"]["semantic"])
            self.assertEqual(write.call("work_audit",rid,limit=9)["status"],"error")
            (root/"README.md").write_text("A small fixture.")
            third=write.call("work_prepare",rid)["data"]
            self.assertTrue(third["audit"]["technical"]["graph_current"])
            self.assertEqual(third["local_work"]["graph"]["state"],"unchanged")
            self.assertEqual(third["audit"]["technical"]["unknown_graph_endpoints"],first["audit"]["technical"]["unknown_graph_endpoints"])
            a=third["audit"]["next"]["functional_candidates"][0]
            basis=third["audit"]["basis_revision"]
            item={"asset_id":a["asset_id"],"sha256":a["sha256"],"category":"fixture","summary":"Returns a constant.","tags":["constant"],"aliases":["Hello function"],"confidence":"HIGH","limitations":"Static source only"}
            sub=write.call("catalog_submit",rid,basis_revision=basis,items=[item])["data"][0]
            audit=read.call("work_audit",rid)["data"]
            self.assertEqual(audit["semantic"]["catalog_proposals"],1)
            self.assertEqual(audit["next"]["catalog_review"][0]["id"],sub["id"])
            self.assertEqual(write.call("catalog_review",rid,annotation_ids=[sub["id"]],decision="CONFIRM")["status"],"error")
            reviewer=Access(db,[rid],"review")
            self.assertEqual(reviewer.call("catalog_review",rid,annotation_ids=[sub["id"]],decision="CONFIRM")["status"],"ok")
            self.assertEqual(read.call("catalog_search",rid,query="Hello function")["data"]["items"][0]["summary"],"Returns a constant.")
            self.assertEqual(read.call("work_audit",rid)["data"]["semantic"]["catalog_proposals"],0)
