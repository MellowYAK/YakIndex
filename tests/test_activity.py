import tempfile,unittest,threading,time
from pathlib import Path
from unittest.mock import patch
from yakindex.service import Service
from yakindex import activity,service,semantics
from yakindex.access import Access
from yakindex.onboarding import agent_init
class ActivityTest(unittest.TestCase):
 def test_live_and_completed(self):
  with tempfile.TemporaryDirectory() as td:
   base=Path(td);root=base/'project';root.mkdir();db=base/'state'/'index.sqlite3';(root/'main.py').write_text('def run():\n    return 1\n');s=Service(db);rid=s.register(root)['id'];s.close();ready=threading.Event();release=threading.Event();errors=[]
   original=service.scan
   def slow(r):ready.set();release.wait(10);return original(r)
   def work():
    svc=Service(db)
    try:svc.index(rid)
    except Exception as exc:errors.append(str(exc))
    finally:svc.close()
   with patch.object(service,'scan',slow):
    worker=threading.Thread(target=work);worker.start()
    try:
     self.assertTrue(ready.wait(10));before=time.monotonic();d=activity.snapshot(db,rid);self.assertLess(time.monotonic()-before,2);self.assertEqual(d['state'],'RUNNING');self.assertEqual(d['running'],1);self.assertEqual(Access(db,[rid],'read').call('activity',rid)['data']['state'],'RUNNING')
    finally:release.set();worker.join(20)
   self.assertFalse(worker.is_alive());self.assertEqual(errors,[]);d=activity.snapshot(db,rid);self.assertEqual(d['state'],'RECENT_UPDATE');p=d['projects'][0];self.assertEqual(p['generation']['revision'],1);self.assertEqual(p['last_scan']['state'],'COMPLETE');self.assertEqual(p['pending_coverage'],1);self.assertEqual(p['changes'][0]['path'],'main.py')
   self.assertEqual(Access(db,[],'read').call('activity',rid)['status'],'error')
   s=Service(db)
   try:
    s.index(rid);self.assertEqual(activity.snapshot(db,rid)['projects'][0]['generation']['revision'],1)
    with patch.object(service,'scan',side_effect=OSError('fixture failure')):
     with self.assertRaises(OSError):s.index(rid)
    self.assertEqual(activity.snapshot(db,rid)['projects'][0]['last_scan']['state'],'FAILED')
    a=next(x for x in s.assets(rid) if x['path']=='main.py');semantics.coverage_record(s,rid,a['id'],a['sha256'],'NO_CAPABILITY','Fixture explicit review','fixture-reviewer');self.assertEqual(activity.snapshot(db,rid)['projects'][0]['pending_coverage'],0)
    (root/'main.py').write_text('def run():\n    return 2\n');s.index(rid);self.assertEqual(activity.snapshot(db,rid)['projects'][0]['pending_coverage'],1)
   finally:s.close()
   agents=root/'AGENTS.md';agents.write_bytes(b'# Existing rules\n');self.assertEqual(agent_init(db,rid)['state'],'WRITTEN');first=agents.read_bytes();self.assertTrue(first.startswith(b'# Existing rules\n'));self.assertEqual(agent_init(db,rid)['state'],'ALREADY_PRESENT');self.assertEqual(agents.read_bytes(),first)
