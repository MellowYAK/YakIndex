import hashlib,tempfile,unittest
from pathlib import Path
from yakindex.access import Access
from yakindex.service import Service
from yakindex import recovery,retention,backup

class RetentionAcceptance(unittest.TestCase):
    def test_confirmed_cleanup_preserves_history_pins_and_backups(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);root=base/"project";root.mkdir()
            (root/"a.txt").write_bytes(b"old")
            db=base/"state"/"index.sqlite3";s=Service(db);rid=s.register(root)["id"]
            try:
                old=s.index(rid)["recovery"]["checkpoint_id"]
                (root/"a.txt").write_bytes(b"new")
                s.index(rid)
                retained=recovery.digest(b"old")
                retention.pin(s,rid,old,True)
                self.assertEqual(recovery.list_checkpoints(s,rid)[-1]["pinned"],1)
                def external(data,registered):
                    h=hashlib.sha256(data).hexdigest()
                    p=recovery.object_path(s.conn,h);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
                    if registered:
                        with s.conn:s.conn.execute("INSERT INTO source_object(sha256,content,storage) VALUES(?,?,'external')",(h,b""))
                    return h,p
                protected,p1=external(b"backup reference",True)
                saved=backup.export(s)
                self.assertEqual(backup.verify(saved["path"])["integrity"],"ok")
                orphan,p2=external(b"orphan",True)
                stray,p3=external(b"aborted capture",False)
                owner=Access(db,[],"owner")
                plan=owner.call("retention_preview")["data"]
                self.assertEqual({x["sha256"] for x in plan["items"]},{orphan,stray})
                self.assertEqual(plan["pinned_checkpoints"],1)
                self.assertEqual(Access(db,[rid],"review").call("retention_collect",rid,confirmation=plan["confirmation"])["status"],"error")
                self.assertEqual(owner.call("retention_collect",confirmation="GC invalid")["status"],"error")
                self.assertTrue(p2.exists() and p3.exists())
                result=owner.call("retention_collect",confirmation=plan["confirmation"])["data"]
                self.assertEqual(result["state"],"COMPLETE")
                self.assertEqual(set(result["removed"]),{orphan,stray})
                self.assertFalse(p2.exists() or p3.exists())
                self.assertTrue(p1.exists())
                recovery.verify_object(s.conn,retained)
                self.assertEqual(backup.verify(saved["path"])["integrity"],"ok")
                self.assertEqual(s.conn.execute("PRAGMA integrity_check").fetchone()[0],"ok")
                # Creating another orphan invalidates an older preview.
                plan=retention.preview(s)
                extra,p4=external(b"new candidate",False)
                with self.assertRaises(ValueError):retention.collect(s,plan["confirmation"])
                self.assertTrue(p4.exists())
            finally:s.close()
