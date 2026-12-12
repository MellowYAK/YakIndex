import json,tempfile,unittest,sys,subprocess
from pathlib import Path
from yakindex.service import Service
from yakindex.access import Access
from yakindex import recovery

class RecoveryTest(unittest.TestCase):
    def test_selective_restore_and_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);root=base/"project";root.mkdir();db=base/"state"/"index.sqlite3"
            a=root/"first.txt";b=root/"other.txt";a.write_bytes(b"working");b.write_bytes(b"unchanged")
            s=Service(db);rid=s.register(root)["id"]
            try:
                s.index(rid)
                cp=recovery.create(s,rid,"Known good")["checkpoint_id"]
                a.write_bytes(b"broken");b.write_bytes(b"new unrelated work")
                p=recovery.compare(s,rid,cp,["first.txt"])
                a.write_bytes(b"later edit")
                with self.assertRaises(ValueError):recovery.restore(s,rid,cp,["first.txt"],p["confirmation"])
                p=recovery.compare(s,rid,cp,["first.txt"])
                denied=Access(db,[rid],"read").call("checkpoint_restore",rid,checkpoint_id=cp,paths=["first.txt"],confirmation=p["confirmation"])
                self.assertEqual(denied["status"],"error")
                denied=Access(db,[],"review").call("checkpoint_compare",rid,checkpoint_id=cp)
                self.assertEqual(denied["status"],"error")
                result=recovery.restore(s,rid,cp,["first.txt"],p["confirmation"])
                self.assertEqual(result["state"],"RESTORED");self.assertEqual(a.read_bytes(),b"working");self.assertEqual(b.read_bytes(),b"new unrelated work")
                safety=result["safety_checkpoint_id"];p=recovery.compare(s,rid,safety,["first.txt"])
                self.assertEqual(recovery.restore(s,rid,safety,["first.txt"],p["confirmation"])["state"],"RESTORED")
                self.assertEqual(a.read_bytes(),b"later edit");self.assertEqual(len(recovery.events(s,rid)),2)
                with self.assertRaises(ValueError):recovery.compare(s,rid,cp,["../other.txt"])
                def run(*args):
                    p=subprocess.run([sys.executable,"-m",*args],capture_output=True,text=True,encoding="utf-8",timeout=25)
                    self.assertEqual(p.returncode,0,p.stderr);return json.loads(p.stdout)
                cli=run("yakindex","--db",str(db),"call","checkpoints_list","--root",rid)
                args=base/"args.json";args.write_text(json.dumps({"root_id":rid}),encoding="utf-8")
                mcp=run("yakindex.mcp_client","--db",str(db),"--root",rid,"yakindex_checkpoints_list","--args-file",str(args))
                self.assertEqual(cli["data"],mcp["data"])
                print("PASS selective restore, stale plan, role/scope, unrelated bytes, undo, actual CLI/MCP parity")
            finally:s.close()
