import tempfile,unittest,json,subprocess,sys
from pathlib import Path
from yakindex.service import Service
from yakindex.access import Access
from yakindex import graph
class ExplorerTest(unittest.TestCase):
 def test_real_graph_paths_and_scope(self):
  with tempfile.TemporaryDirectory() as td:
   base=Path(td);root=base/'project';root.mkdir();other=base/'other';other.mkdir();db=base/'state'/'index.sqlite3'
   (root/'main.py').write_text('def leaf():\n    return 1\ndef middle():\n    return leaf()\ndef start():\n    return middle()\n')
   svc=Service(db);rid=svc.register(root)['id'];oid=svc.register(other)['id'];svc.index(rid);svc.close();a=Access(db,[rid],'read')
   def call(**kw):
    r=a.call('graph_query',rid,**kw);self.assertEqual(r['status'],'ok',r);return r['data']
   d=call(limit=500);self.assertGreater(len(d['edges']),0);ids={x['label']:x['id'] for x in d['nodes']};start=ids['start()'];leaf=ids['leaf()'];middle=ids['middle()']
   p=call(node_id=start,target_id=leaf,depth=3,direction='outgoing',relation='calls');self.assertEqual(p['path'],[start,middle,leaf]);self.assertEqual(p['path_state'],'FOUND');self.assertEqual(len(p['path_edges']),2);self.assertTrue(set(p['path_edges']).issubset({e['id'] for e in p['edges']}))
   self.assertEqual(call(node_id=leaf,target_id=start,depth=3,direction='outgoing',relation='calls')['path_state'],'NOT_FOUND_WITHIN_BOUNDS')
   self.assertEqual(call(node_id=leaf,target_id=start,depth=3,direction='incoming',relation='calls')['path'],[leaf,middle,start]);self.assertEqual(call(node_id=start,target_id=leaf,depth=1,direction='outgoing',relation='calls')['path_state'],'NOT_FOUND_WITHIN_BOUNDS')
   self.assertTrue(call(limit=1)['truncated']);self.assertEqual(a.call('graph_query',oid)['status'],'error');self.assertEqual(a.call('graph_query',rid,node_id='missing')['status'],'error')
   self.assertEqual(call(view='functionality')['nodes'],[])
   args=base/'args.json';args.write_text(json.dumps({'root_id':rid,'node_id':start,'target_id':leaf,'depth':3,'direction':'outgoing','relation':'calls'}),encoding='utf-8')
   cmd=[sys.executable,'-m','yakindex.mcp_client','--db',str(db),'--root',rid,'yakindex_graph_query','--args-file',str(args)];r=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',timeout=20);self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout)['data']['path'],p['path'])
