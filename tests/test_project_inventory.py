import tempfile,unittest,os,json
from pathlib import Path
from yakindex.service import Service
from yakindex.access import Access

class ProjectInventoryTest(unittest.TestCase):
 def test_hash_cache_history_and_manifest(self):
  with tempfile.TemporaryDirectory() as td:
   base=Path(td);root=base/"project";root.mkdir();db=base/"db.sqlite3"
   p=root/"pyproject.toml";p.write_text('[project]\nname="fixture"\nversion="1.2.3"\nrequires-python=">=3.12"\ndependencies=["alpha==1.0","beta>=2","private @ https://user:secret@example.invalid/a"]\n')
   (root/"package.json").write_text(json.dumps({"name":"demo","version":"1.2.3","dependencies":{"left-pad":"1.3.0"},"devDependencies":{"vite":"^8.0.0"}}))
   (root/"package-lock.json").write_text(json.dumps({"packages":{"":{"name":"demo"},"node_modules/left-pad":{"version":"1.3.0","dependencies":{"other":"^1"}},"node_modules/other":{"version":"1.1.0"}}}))
   (root/".env").write_text("API_KEY=must-not-appear")
   site=root/".venv"/"Lib"/"site-packages"/"alpha-1.0.dist-info";site.mkdir(parents=True)
   (root/".venv"/"pyvenv.cfg").write_text("version = 3.12.5\n")
   (site/"METADATA").write_text("Name: alpha\nVersion: 1.0\nRequires-Dist: beta>=2\n")
   svc=Service(db);rid=svc.register(root)["id"];first=svc.index(rid);self.assertGreaterEqual(first["dependency_stats"]["parsed"],5)
   a=Access(db,[rid],"write")
   def call(op,**kw):
    r=a.call(op,rid,**kw);self.assertEqual(r["status"],"ok",r);return r["data"]
   all_rows=call("inventory_list",limit=500)["items"]
   alpha=next(r for r in all_rows if r["name"]=="alpha")
   manifest=call("installation_manifest")
   self.assertNotIn("must-not-appear",json.dumps(manifest));self.assertNotIn("user:secret",json.dumps(manifest))
   self.assertEqual(next(r for r in manifest["records"] if r["name"]=="alpha")["installation_state"],"MATCHED_EXACT")
   order=manifest["install_order"];other=next(r for r in all_rows if r["name"]=="other");left=next(r for r in all_rows if r["name"]=="left-pad")
   self.assertLess(order.index(other["id"]),order.index(left["id"]))
   unchanged=svc.index(rid);self.assertEqual(unchanged["revision"],first["revision"]);self.assertEqual(unchanged["dependency_stats"]["parsed"],0);self.assertEqual(unchanged["dependency_stats"]["record_changes"],0)
   saved=call("inventory_put",record={"kind":"dependency","ecosystem":"python","scope":".","name":"alpha","annotation":{"description":"fixture package","install_argv":["python","-m","pip","install","alpha==1.0"]}},expected_fingerprint=alpha["fingerprint"])
   self.assertEqual(saved["id"],alpha["id"]);self.assertNotEqual(saved["fingerprint"],alpha["fingerprint"])
   self.assertEqual(a.call("inventory_put",rid,record={"kind":"dependency","ecosystem":"python","name":"alpha","annotation":{"description":"stale"}},expected_fingerprint=alpha["fingerprint"])["status"],"error")
   st=p.stat();p.write_text(p.read_text().replace("alpha==1.0","alpha==2.0"));os.utime(p,ns=(st.st_atime_ns,st.st_mtime_ns))
   changed=svc.index(rid);self.assertEqual(changed["dependency_stats"]["parsed"],1)
   manifest=call("installation_manifest");self.assertEqual(next(r for r in manifest["records"] if r["name"]=="alpha")["installation_state"],"VERSION_MISMATCH")
   self.assertGreaterEqual(len(call("inventory_history",record_id=alpha["id"])),3)
   self.assertEqual(Access(db,[],"read").call("inventory_list",rid)["status"],"error")
   self.assertEqual(Access(db,[rid],"read").call("inventory_put",rid,record={})["status"],"error")
   svc.close()
