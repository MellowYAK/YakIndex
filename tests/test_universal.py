"""Headless universal interface and native temporary lifecycle acceptance."""
import json,subprocess,sys,tempfile,threading,time,unittest
from pathlib import Path
from yakindex.service import Service
from yakindex.access import Access
from yakindex.watch import watch

class Universal(unittest.TestCase):
    def test_headless(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);root=base/"project";root.mkdir();db=base/"state"/"index.sqlite3"
            (root/"nested").mkdir()
            for i in range(105):(root/f"a{i:03}.txt").write_text("data")
            f=root/"nested"/"zzz.py";f.write_text("def thing():\n    return 1\n")
            svc=Service(db);rid=svc.register(root)["id"];svc.index(rid);svc.close()
            acc=Access(db,[rid],"review")
            def invoke(op,**kw):
                r=acc.call(op,rid,**kw);self.assertEqual(r["status"],"ok",r);return r["data"]
            result=invoke("files_list",query="zzz",limit=1)
            self.assertEqual(result["total"],1);self.assertEqual(result["items"][0]["path"],"nested/zzz.py")
            asset=result["items"][0];aid=asset["id"];digest=asset["sha256"]
            self.assertEqual(invoke("files_list",direct_only=True)["directories"],[{"path":"nested","count":1}])
            self.assertEqual(invoke("files_list",directory="nested",direct_only=True)["total"],1)
            self.assertEqual(invoke("files_list",kind="source")["total"],1)
            self.assertEqual(invoke("files_list",offset=100)["total"],106)
            plan=invoke("analysis_plan");self.assertEqual(plan["pending_review_count"],1)
            self.assertTrue(plan["items"][0]["symbols"])
            batch=invoke("analysis_next")
            proposal={"component":"Fixture","responsibility":"Return an integer","name":"Thing computation","behavior":"Returns integer literal 1","expected":"1","confidence":"HIGH","unknowns":"Runtime not tested","links":[{"asset_id":aid,"sha256":digest,"start":1,"end":2,"purpose":"Function body"}]}
            prop=invoke("analysis_submit",batch_id=batch["batch_id"],basis_revision=batch["basis_revision"],proposal=proposal)
            cap=invoke("analysis_review",proposal_id=prop["proposal_id"],decision="CONFIRM")["capability_id"]
            self.assertEqual(invoke("analysis_plan")["pending_review_count"],1)
            self.assertEqual(Access(db,[rid],"write").call("coverage_record",rid,asset_id=aid,sha256=digest,state="COMPLETE",note="x")["status"],"error")
            invoke("coverage_record",asset_id=aid,sha256=digest,state="COMPLETE",note="Reviewed both lines and sole function.")
            self.assertEqual(invoke("analysis_next")["state"],"COMPLETE")
            version=invoke("version_record",capability_id=cap,label="1",changes="Initial source",expected_revision=batch["basis_revision"])
            self.assertEqual(invoke("version_history",capability_id=cap)["versions"][0]["id"],version["id"])
            f.write_text("def thing():\n    return 2\n")
            svc=Service(db);svc.index(rid);svc.close()
            plan=invoke("analysis_plan");self.assertEqual(plan["pending_review_count"],1)
            self.assertEqual(plan["items"][0]["reason"],"changed_since_mapping")
            self.assertEqual(plan["items"][0]["coverage"],"NOT_REVIEWED")
            self.assertEqual(acc.call("coverage_record",rid,asset_id=aid,sha256=digest,state="COMPLETE",note="stale")["status"],"error")
            history=invoke("asset_history",asset_id=aid)
            self.assertEqual(len(history),2);self.assertNotEqual(history[0]["sha256"],history[1]["sha256"])
            args=base/"args.json";args.write_text(json.dumps({"asset_id":aid}))
            cp=subprocess.run([sys.executable,"-m","yakindex","--db",str(db),"call","asset_history","--root",rid,"--args-file",str(args)],capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(cp.stdout)["data"],history)
            self.assertEqual(Access(db,[],"read").call("asset_history",rid,asset_id=aid)["status"],"error")
            args.write_text(json.dumps({"root_id":rid,"asset_id":aid}))
            cmd=[sys.executable,"-m","yakindex.mcp_client","--db",str(db),"--root",rid]
            cp=subprocess.run(cmd+["yakindex_asset_history","--args-file",str(args)],capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(cp.stdout)["data"],history)
            cp=subprocess.run(cmd+["yakindex_usage"],capture_output=True,text=True,check=True)
            self.assertIn("AGENTS.md",cp.stdout)
            self.assertIn("scope",json.loads(cp.stdout))
            cp=subprocess.run([sys.executable,"-m","yakindex","--db",str(db),"agent-config","--root",rid],capture_output=True,text=True,check=True)
            config=json.loads(cp.stdout)["mcpServers"]["yakindex"]
            self.assertEqual(config["command"],sys.executable)
            self.assertIn(rid,config["args"])
            print("HEADLESS PASS: 106 assets, global filters, per-hash coverage, stale rejection, version history, real CLI and MCP parity and onboarding")
    def test_native_temp_events(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);root=base/"source";root.mkdir();tmp=base/"work-temp";tmp.mkdir();db=base/"state"/"index.sqlite3"
            s=Service(db);main=s.register(root);temp=s.register(tmp,project_id=main["project_id"]);s.close()
            rid=temp["id"];stop=threading.Event();ready=threading.Event();errors=[]
            def worker():
                try:watch(db,rid,5,stop,lambda result:ready.set())
                except BaseException as e:errors.append(repr(e));ready.set()
            t=threading.Thread(target=worker);t.start()
            try:
                self.assertTrue(ready.wait(90));self.assertFalse(errors)
                f=tmp/"ephemeral.tmp";f.write_text("short lived");f.unlink()
                acc=Access(db,[rid],"read");end=time.monotonic()+4;events=[]
                while time.monotonic()<end:
                    events=acc.call("file_events",rid)["data"]["items"]
                    if {"created","deleted"}<={e["event_type"] for e in events if e["path"]=="ephemeral.tmp"}:break
                    time.sleep(.1)
                else:self.fail(str(events))
                self.assertEqual(acc.call("file_events",main["id"])["status"],"error")
                transient=acc.call("transient_list",rid)["data"]["items"];self.assertEqual(transient[0]["path"],"ephemeral.tmp");self.assertIsNone(transient[0]["sha256"])
                print("TEMP PASS:",[(e["event_type"],e["path"]) for e in events])
            finally:stop.set();t.join(100)
            self.assertFalse(t.is_alive());self.assertFalse(errors)
            events=acc.call("file_events",rid)["data"]["items"]
            self.assertEqual(events[-1]["event_type"],"session_stop")
if __name__=="__main__":unittest.main()
