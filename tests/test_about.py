import tempfile,unittest,json
from pathlib import Path
from yakindex.about import details
from yakindex import __version__
class AboutTest(unittest.TestCase):
 def test_local_history(self):
  with tempfile.TemporaryDirectory() as td:
   base=Path(td);db=base/'index.sqlite3'
   for version,at in [('0.1.0a1','2026-12-12T18:27:39+02:00'),('0.1.0a3','2026-12-12T16:41:56+00:00')]:
    p=base/'app'/version;p.mkdir(parents=True);(p/'installed.json').write_text(json.dumps({'version':version,'install_dir':str(p),'installed_at':at}))
   d=details(db);self.assertEqual(d['version'],__version__);self.assertEqual([r['version'] for r in d['installed_versions']],['0.1.0a3','0.1.0a1']);self.assertEqual(d['history'][0]['version'],__version__);self.assertTrue(d['history'][0]['added']);self.assertIsNone(next(r for r in d['history'] if r['version']=='0.1.0a3')['built_at']);self.assertTrue(next(r for r in d['history'] if r['version']=='0.1.0a3')['installed'])
