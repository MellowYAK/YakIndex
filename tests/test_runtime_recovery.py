import json,os,socket,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from yakindex import runtime_recovery as r
class RuntimeRecovery(unittest.TestCase):
 def test_conservative_archive(self):
  with tempfile.TemporaryDirectory() as td:
   path=Path(td)/"run.json"
   with socket.socket() as sock:
    sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
    state={"pid":os.getpid(),"port":port,"instance_id":"fixture"};path.write_text(json.dumps(state))
    self.assertFalse(r.recover(path,state))
    with patch.object(r,"absent",return_value=True):self.assertFalse(r.recover(path,state))
   self.assertFalse(r.recover(path,state))
   with patch.object(r,"absent",return_value=True):
    self.assertFalse(r.recover(path,{**state,"instance_id":"changed"}))
    self.assertTrue(r.recover(path,state));self.assertFalse(path.exists());self.assertEqual(json.loads(next(Path(td).glob("run.json.orphan-*")).read_text()),state)
