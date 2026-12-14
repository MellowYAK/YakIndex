import tempfile,time,unittest
from pathlib import Path
from yakindex.access import Access
from yakindex.jobs import QueueWorker
from yakindex.service import Service

class DurableQueue(unittest.TestCase):
    def test_deferred_queue_survives_client_and_scope(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);root=base/"one";other=base/"two"
            root.mkdir();other.mkdir()
            (root/"a.py").write_text("def a(): return 1\n")
            db=base/"state"/"index.sqlite3";s=Service(db)
            rid=s.register(root)["id"];oid=s.register(other)["id"];s.close()
            writer=Access(db,[rid],"write")
            job=writer.call("index_refresh",rid,defer=True,request_key="original")["data"]
            self.assertEqual(job["state"],"QUEUED")
            self.assertEqual(writer.call("index_refresh",rid,defer=True)["data"]["id"],job["id"])
            self.assertEqual(writer.call("job_status",oid,job_id=job["id"])["status"],"error")
            del writer
            with QueueWorker(db,[rid]):
                deadline=time.monotonic()+60
                reader=Access(db,[rid],"read")
                while time.monotonic()<deadline:
                    state=reader.call("job_status",rid,job_id=job["id"])["data"]
                    if state["state"] not in {"QUEUED","RUNNING"}:break
                    time.sleep(.2)
                self.assertEqual(state["state"],"COMPLETE",state)
                self.assertTrue(state["started_at"])
                self.assertEqual(reader.call("job_list",rid)["data"]["items"][0]["id"],job["id"])
                self.assertEqual(reader.call("job_list",oid)["status"],"error")
                self.assertEqual(reader.call("work_audit",rid)["data"]["state"],"SEMANTIC_WORK_PENDING")
            s=Service(db)
            self.assertEqual(s.conn.execute("select count(*) from index_job where root_id=?",(rid,)).fetchone()[0],1)
            self.assertEqual(s.conn.execute("select count(*) from generation where root_id=?",(oid,)).fetchone()[0],0)
            self.assertEqual(s.conn.execute("pragma integrity_check").fetchone()[0],"ok")
            s.close()
