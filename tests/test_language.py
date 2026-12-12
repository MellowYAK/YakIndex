import unittest,tempfile,subprocess
from pathlib import Path
from yakindex.inventory import language,scan
from yakindex.service import Service
from yakindex.access import Access
class LanguageTest(unittest.TestCase):
 def test_languages_and_ignored_cache(self):
  with tempfile.TemporaryDirectory() as tmp:
   base=Path(tmp);root=base/"project";root.mkdir();subprocess.run(["git","init",str(root)],capture_output=True,check=True)
   (root/".gitignore").write_text(".cache/\n.tools/\n");(root/".cache").mkdir();(root/".cache"/"large.go").write_text("package cache")
   (root/".tools").mkdir();(root/".tools"/"tracked.py").write_text("x=1");subprocess.run(["git","-C",str(root),"add","-f",".tools/tracked.py"],check=True)
   for name in ["main.go","main.py","main.rs","page.tsx","main.cpp","config.sql","script.ps1","Dockerfile"]:(root/name).write_text("// fixture")
   files={x["path"]:x for x in scan(root)};self.assertEqual(files[".cache"]["status"],"excluded_aggregate");self.assertIn(".tools/tracked.py",files);self.assertNotIn(".cache/large.go",files)
   self.assertEqual([language(x) for x in ["main.go","main.py","main.rs","page.tsx","main.cpp","config.sql","script.ps1","Dockerfile"]],["Go","Python","Rust","TypeScript","C++","SQL","PowerShell","Dockerfile"])
