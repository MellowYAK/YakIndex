"""Actual process checks across three source versions; no synthetic PASS claims."""
import tempfile,unittest,subprocess,sys,json
from pathlib import Path
from yakindex.service import Service
from yakindex import semantics,ledger
from yakindex.workspace import now

class LedgerAcceptance(unittest.TestCase):
    def test_actual_lineage(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);root=base/"source";root.mkdir();source=root/"compute.py"
            db=base/"state"/"index.sqlite3";svc=Service(db)
            rid=svc.register(root)["id"]
            def map_version(value,label):
                source.write_text(f"def compute():\n    return {value}\nif __name__=='__main__': print(compute())\n",encoding="utf-8")
                gen=svc.index(rid)
                asset=next(a for a in svc.assets(rid) if a["path"]=="compute.py")
                batch=semantics.next_batch(svc,rid,1,[asset["id"]])
                payload={"component":"Arithmetic","responsibility":"Return a computed value","name":"Compute result","behavior":"compute returns a value and CLI prints it","expected":"2","confidence":"HIGH","unknowns":"Runtime requires actual check","links":[{"asset_id":asset["id"],"sha256":asset["sha256"],"start":1,"end":3,"purpose":"Observed compute implementation"}]}
                prop=semantics.submit(svc,rid,batch["batch_id"],gen["revision"],payload,"fixture-author")
                cap=semantics.review(svc,rid,prop["proposal_id"],"CONFIRM","fixture-review")["capability_id"]
                ver=ledger.version_record(svc,rid,cap,label,"Change value to "+str(value),"Fixture only",gen["revision"])
                return cap,ver["id"]
            def run(vid):
                start=now();p=subprocess.run([sys.executable,str(source)],capture_output=True,timeout=10);end=now()
                actual=p.stdout.decode().strip()
                artifact=json.dumps({"stdout":actual,"stderr":p.stderr.decode(),"exit_code":p.returncode,"started":start,"finished":end}).encode()
                result=ledger.local_check(svc,rid,vid,"compute actual process","2",actual,start,end,p.returncode,artifact)
                print("ACTUAL",actual,result)
                return result
            try:
                cid,v1=map_version(2,"1")
                claim=ledger.external_evidence(svc,rid,v1,"untrusted claim","2","2","external")
                self.assertEqual(claim["verification"],"NOT_RUN")
                self.assertEqual(run(v1)["verification"],"VERIFIED")
                cid2,v2=map_version(3,"2")
                self.assertEqual(cid,cid2)
                hist=ledger.history(svc,rid,cid)
                self.assertEqual(hist["versions"][0]["states"]["verification"],"STALE")
                self.assertEqual(hist["versions"][0]["evidence"][-1]["result"],"PASS")
                failed=run(v2);self.assertEqual(failed["verification"],"REGRESSION")
                defect=ledger.defect_record(svc,rid,v2,failed["evidence_id"],"Actual result 3, expected 2","Changed return value")
                cid3,v3=map_version(2,"3")
                self.assertEqual(cid,cid3)
                fixed=run(v3);self.assertEqual(fixed["verification"],"VERIFIED")
                ledger.repair_record(svc,rid,defect["defect_id"],v3,fixed["evidence_id"])
            finally:svc.close()
            svc=Service(db)
            try:
                h=ledger.history(svc,rid,cid)
                self.assertEqual([v["human_version"] for v in h["versions"]],["1","2","3"])
                self.assertEqual(h["versions"][1]["parent_id"],v1)
                self.assertEqual(h["versions"][2]["parent_id"],v2)
                self.assertEqual(h["defects"][0]["repairs"][0]["fix_version_id"],v3)
                self.assertEqual(h["versions"][2]["states"]["acceptance"],"NOT_ACCEPTED")
                print("PERSISTED",[(v["human_version"],v["states"],[e["result"] for e in v["evidence"]]) for v in h["versions"]])
            finally:svc.close()
if __name__=="__main__":unittest.main()
