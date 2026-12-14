import tempfile,unittest
from pathlib import Path
from yakindex.service import Service
from yakindex import recovery
from yakindex.access import Access

class AutomaticRecovery(unittest.TestCase):
    def test_revisions_dedup_and_restore(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);root=base/"project";root.mkdir();db=base/"state"/"index.sqlite3"
            (root/"a.txt").write_bytes(b"original")
            (root/"b.txt").write_bytes(b"same")
            (root/"nested").mkdir();(root/"nested"/"c.txt").write_bytes(b"same")
            (root/".env").write_bytes(b"secret")
            s=Service(db);rid=s.register(root)["id"]
            try:
                a=s.index(rid)["recovery"];self.assertEqual(a["state"],"COMPLETE")
                self.assertEqual(a["new_objects"],2);self.assertEqual(a["files"],3)
                self.assertEqual(len(list((db.parent/(db.name+".objects")).glob("sha256/*/*"))),2)
                again=s.index(rid)["recovery"];self.assertEqual(again["checkpoint_id"],a["checkpoint_id"]);self.assertEqual(again["new_bytes"],0)
                (root/"a.txt").write_bytes(b"changed");(root/"b.txt").rename(root/"renamed.txt")
                (root/"nested"/"c.txt").unlink();(root/"nested").rmdir()
                (root/"new.txt").write_bytes(b"new")
                b=s.index(rid)["recovery"];self.assertEqual(b["new_objects"],2)
                (root/"a.txt").write_bytes(b"original")
                c=s.index(rid)["recovery"];self.assertEqual(c["new_objects"],0)
                self.assertEqual(Access(db,[rid],"read").call("project_status",rid)["data"]["recovery"]["checkpoint_id"],c["checkpoint_id"])
                plan=recovery.compare(s,rid,a["checkpoint_id"])
                paths=[f["path"] for f in plan["files"]]
                self.assertEqual(plan["scope"],"COMPLETE_INDEXED_REVISION")
                self.assertEqual(recovery.restore(s,rid,a["checkpoint_id"],paths,plan["confirmation"])["state"],"RESTORED")
                self.assertEqual((root/"a.txt").read_bytes(),b"original")
                self.assertEqual((root/"b.txt").read_bytes(),b"same")
                self.assertEqual((root/"nested"/"c.txt").read_bytes(),b"same")
                self.assertFalse((root/"new.txt").exists());self.assertFalse((root/"renamed.txt").exists())
                self.assertEqual((root/".env").read_bytes(),b"secret")
                # Corrupt objects must block recovery rather than fabricate bytes.
                h=recovery.digest(b"original");recovery.object_path(s.conn,h).write_bytes(b"bad")
                with self.assertRaises(ValueError):recovery.compare(s,rid,a["checkpoint_id"],["a.txt"])
                fixed=s.index(rid)["recovery"];self.assertEqual(fixed["state"],"COMPLETE")
                self.assertEqual(recovery.object_bytes(s.conn,h),b"original")
                (root/"large.bin").write_bytes(b"x"*(recovery.MAX_FILE+1))
                partial=s.index(rid)["recovery"];self.assertEqual(partial["state"],"PARTIAL")
                self.assertTrue(any(x["path"]=="large.bin" for x in partial["gaps"]))
            finally:s.close()
