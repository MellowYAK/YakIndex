"""Metadata enrichment and headless local search acceptance."""
import json,sys,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from yakindex.service import Service
from yakindex.access import Access

class Catalog(unittest.TestCase):
    def test_catalog(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);root=base/"project";root.mkdir();other=base/"other";other.mkdir();db=base/"index.sqlite3"
            f=root/"a.py";f.write_text("def x():\n    return 1\n")
            (root/"b.py").write_text("def y():\n    return 2\n")
            (other/"private.py").write_text("def z(): pass\n")
            s=Service(db);rid=s.register(root)["id"];other_id=s.register(other)["id"];s.index(rid);s.index(other_id);s.close()
            access=Access(db,[rid],"review")
            def call(op,**kw):
                r=access.call(op,rid,**kw);self.assertEqual(r["status"],"ok",r);return r["data"]
            plan=call("catalog_plan")
            self.assertEqual(plan["pending_count"],2)
            assets={a["path"]:a for a in plan["items"]}
            def item(path,category,summary,tags,aliases):
                a=assets[path]
                return {"asset_id":a["asset_id"],"sha256":a["sha256"],"category":category,"summary":summary,"tags":tags,"aliases":aliases,"confidence":"HIGH","limitations":"Fixture metadata; no runtime proof."}
            he="גרפיקה"
            items=[item("a.py","Graphics","Draws the scene and renders display widgets",["Rendering","GPU"],[he]),item("b.py","System","Handles network connections",["Network","Socket"],["Connectivity"])]
            proposed=call("catalog_submit",basis_revision=plan["basis_revision"],items=items)
            self.assertEqual(call("catalog_search",query="rendering")["items"],[])
            self.assertEqual(call("catalog_plan")["pending_proposals"],2)
            self.assertEqual(Access(db,[rid],"write").call("catalog_review",rid,annotation_ids=[x["id"] for x in proposed],decision="CONFIRM")["status"],"error")
            self.assertTrue(call("catalog_submit",basis_revision=plan["basis_revision"],items=items)[0]["duplicate"])
            call("catalog_review",annotation_ids=[x["id"] for x in proposed],decision="CONFIRM")
            with patch.object(Service,"file_read",side_effect=AssertionError("Search must not read source")):
                for query in ("rendering","display widgets",he):
                    result=call("catalog_search",query=query)
                    self.assertEqual(result["items"][0]["path"],"a.py")
                    self.assertEqual(result["items"][0]["freshness"],"CURRENT")
                self.assertEqual(call("catalog_search",tag="socket")["items"][0]["path"],"b.py")
                self.assertEqual(call("catalog_search",category="Graphics")["total"],1)
                self.assertEqual(call("catalog_search",query="doesnotexist")["total"],0)
            self.assertEqual(call("catalog_plan")["pending_count"],0)
            self.assertEqual(access.call("catalog_search",other_id,query="private")["status"],"error")
            aid=assets["a.py"]["asset_id"]
            args=base/"args.json";args.write_text(json.dumps({"query":"rendering"}))
            cli=subprocess.run([sys.executable,"-m","yakindex","--db",str(db),"call","catalog_search","--root",rid,"--args-file",str(args)],capture_output=True,text=True,check=True)
            args.write_text(json.dumps({"root_id":rid,"query":"rendering"}))
            mcp=subprocess.run([sys.executable,"-m","yakindex.mcp_client","--db",str(db),"--root",rid,"yakindex_catalog_search","--args-file",str(args)],capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(cli.stdout)["data"],json.loads(mcp.stdout)["data"])
            f.write_text("def x():\n    return 99\n")
            s=Service(db);s.index(rid);s.close()
            self.assertEqual(call("catalog_search",query="rendering")["total"],0)
            self.assertEqual(call("catalog_search",query="rendering",include_stale=True)["items"][0]["freshness"],"STALE")
            self.assertEqual(call("catalog_get",asset_id=aid)["annotations"][0]["freshness"],"STALE")
            self.assertEqual(call("catalog_plan")["pending_count"],1)
            self.assertEqual(access.call("catalog_submit",rid,basis_revision=plan["basis_revision"],items=items[:1])["status"],"error")
            print("CATALOG PASS: keywords, short descriptions, Hebrew aliases, category/tag, local/no-source search, review scope, duplicate, stale exclusion, history and real CLI/MCP parity")
if __name__=="__main__":unittest.main()
