import tempfile,unittest,threading,time
from pathlib import Path
from yakindex.service import Service
from yakindex import graph
from yakindex.watch import watch

class GraphAcceptance(unittest.TestCase):
    def test_real_graph_delta_and_last_good(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);root=base/"source";root.mkdir()
            (root/"helper.py").write_text("def helper():\n    return 1\n")
            (root/"main.py").write_text("from helper import helper\ndef run():\n    return helper()\n")
            (root/"unknown.bin").write_bytes(b"\x00\xff")
            svc=Service(base/"state"/"db.sqlite3")
            rid=svc.register(root)["id"]
            try:
                first=svc.index(rid)
                print("FIRST",first)
                self.assertEqual(first["graph"]["state"],"published")
                nodes=graph.search(svc.conn,rid,"helper")
                self.assertTrue(any(n["label"]=="helper()" for n in nodes))
                target=next(n["id"] for n in nodes if n["label"]=="helper()")
                self.assertTrue(any(r["relation"]=="calls" for r in graph.impact(svc.conn,rid,target)))
                self.assertEqual(svc.index(rid)["graph"]["state"],"unchanged")
                (root/"helper.py").rename(root/"renamed.py")
                (root/"main.py").write_text("from renamed import helper\ndef run():\n    return helper()\n")
                result=svc.index(rid)
                print("RENAME",result)
                self.assertEqual(result["graph"]["state"],"published")
                self.assertFalse(svc.conn.execute("SELECT 1 FROM graph_node WHERE root_id=? AND source_file='helper.py'",(rid,)).fetchone())
                (root/"renamed.py").unlink()
                (root/"main.py").write_text("def replacement():\n    return 9\n")
                self.assertEqual(svc.index(rid)["graph"]["state"],"published")
                self.assertFalse(svc.conn.execute("SELECT 1 FROM graph_node WHERE root_id=? AND source_file='renamed.py'",(rid,)).fetchone())
                head=graph.status(svc.conn,rid)["head"]
                original=graph._checked_bytes
                def fail(*args):raise OSError("injected read failure at adapter boundary")
                graph._checked_bytes=fail
                try:
                    (root/"main.py").write_text("def new():\n    return 2\n")
                    self.assertEqual(svc.index(rid)["graph"]["state"],"stale")
                    self.assertEqual(graph.status(svc.conn,rid)["head"],head)
                finally:graph._checked_bytes=original
                stop=threading.Event();results=[]
                def observed(r):
                    results.append(r)
                    if len(results)==1:(root/"main.py").write_text("def watched():\n    return 3\n")
                    elif len(results)>=2:stop.set()
                t=threading.Thread(target=watch,args=(svc.db,rid,0.5,stop,observed))
                t.start();t.join(25)
                stop.set();t.join(5)
                self.assertFalse(t.is_alive())
                self.assertEqual(len(results),2)
                self.assertTrue(graph.search(svc.conn,rid,"watched"))
                print("WATCH",results)
            finally:svc.close()

if __name__=="__main__":unittest.main()
