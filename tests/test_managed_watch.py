import tempfile,time,unittest
from pathlib import Path
from yakindex.jobs import QueueWorker
from yakindex.managed_watch import ManagedWatchers
from yakindex.service import Service

def until(check,seconds=60):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        value=check()
        if value:return value
        time.sleep(.2)
    raise AssertionError("WATCH_ACCEPTANCE_TIMEOUT")

class ManagedWatchAcceptance(unittest.TestCase):
    def test_all_roots_registration_preferences_and_shutdown(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);db=base/"state"/"index.sqlite3"
            def register(name):
                root=base/name;root.mkdir()
                (root/"sample.txt").write_text(name,encoding="utf-8")
                s=Service(db)
                try:return root,s.register(root)["id"]
                finally:s.close()
            one,rid=register("one");two,oid=register("two")
            def captured(root_id):
                s=Service(db)
                try:
                    return s.conn.execute("SELECT 1 FROM source_revision WHERE root_id=?",(root_id,)).fetchone()
                finally:s.close()
            def observed(root_id,path):
                s=Service(db)
                try:return s.conn.execute("SELECT 1 FROM asset WHERE root_id=? AND path=? AND status='present'",(root_id,path)).fetchone()
                finally:s.close()
            with QueueWorker(db):
                manager=ManagedWatchers(db);manager.start()
                try:
                    until(lambda:all(manager.status(x)["phase"]=="WATCHING" for x in (rid,oid)))
                    until(lambda:captured(rid) and captured(oid))
                    self.assertEqual(len(manager.status()["roots"]),2)
                    (one/"new.txt").write_text("change",encoding="utf-8")
                    until(lambda:observed(rid,"new.txt"))
                    manager.set_enabled(rid,False)
                    until(lambda:not manager.status(rid)["running"])
                    self.assertFalse(manager.status(rid)["enabled"])
                    self.assertTrue(manager.status(oid)["running"])
                    three,tid=register("three")
                    until(lambda:manager.status(tid)["phase"]=="WATCHING")
                    until(lambda:captured(tid))
                finally:manager.close()
                self.assertFalse(manager.status()["running"])
                again=ManagedWatchers(db);again.start()
                try:
                    until(lambda:again.status(oid)["phase"]=="WATCHING")
                    self.assertFalse(again.status(rid)["enabled"])
                    self.assertFalse(again.status(rid)["running"])
                    again.set_enabled(rid,True)
                    until(lambda:again.status(rid)["phase"]=="WATCHING")
                finally:again.close()
                self.assertFalse(again.status()["running"])
