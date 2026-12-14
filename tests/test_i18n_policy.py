import json,re,tempfile,unittest
from pathlib import Path
from yakindex.service import Service
from yakindex.onboarding import agent_init

class LocalizationPolicy(unittest.TestCase):
    def test_dictionaries_and_display_symbols(self):
        root=Path(__file__).resolve().parents[1]
        ui=root/"ui"/"src"
        raw=(ui/"i18n.ts").read_text(encoding="utf-8")
        data=json.loads(re.search(r"export const dictionaries=(\{.*\}) as const;",raw).group(1))
        self.assertEqual(set(data),{"en","he","ru"})
        for lang,entries in data.items():
            self.assertEqual(set(entries),set(data["en"]),lang)
            for key,value in entries.items():
                self.assertTrue(value.strip(),(lang,key))
                self.assertNotRegex(value,r"\?{2,}|\ufffd|^\?$",(lang,key))
        for p in ui.rglob("*.tsx"):
            text=p.read_text(encoding="utf-8")
            self.assertNotRegex(text,r'\ufffd|>\s*\?\s*<|[|]\|"\?"|[?][?]"\?"|} \? {|> \? {|>\? \{',p.name)
    def test_workflow_upgrades_only_marked_block(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);root=base/"src";root.mkdir()
            db=base/"state"/"index.sqlite3";s=Service(db);rid=s.register(root)["id"];s.close()
            p=root/"AGENTS.md"
            prefix=b"Existing user rules\n\n";suffix=b"\n\nOther user rules\n"
            p.write_bytes(prefix+b"<!-- YAKINDEX WORKFLOW -->\nold\n<!-- END YAKINDEX WORKFLOW -->"+suffix)
            self.assertEqual(agent_init(db,rid)["state"],"UPDATED")
            out=p.read_bytes()
            self.assertTrue(out.startswith(prefix));self.assertTrue(out.endswith(suffix))
            self.assertIn(b"No hard-coded user-facing text",out)
            self.assertEqual(agent_init(db,rid)["state"],"ALREADY_PRESENT")
            self.assertEqual(p.read_bytes(),out)
