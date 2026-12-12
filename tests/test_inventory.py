"""Stage 1 actual filesystem and SQLite acceptance."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import tempfile
import unittest
from yakindex.service import Service

class InventoryAcceptance(unittest.TestCase):
    def test_lifecycle_and_restart(self):
        with tempfile.TemporaryDirectory(prefix="yakindex-acceptance-") as temp:
            base=Path(temp); root=base/"project"; root.mkdir(); db=base/"state"/"index.sqlite3"
            (root/"a.py").write_text("one",encoding="utf-8")
            (root/"unknown.zzz").write_bytes(b"\x00\xff")
            (root/"empty").touch()
            (root/"locked.bin").write_bytes(b"test-data")
            (root/".env").write_text("TEST_TOKEN=never-index",encoding="utf-8")
            (root/"node_modules").mkdir(); (root/"node_modules"/"package").touch()
            s=Service(db)
            try:
                rid=s.register(root)["id"]
                self.assertEqual(s.register(root)["id"],rid)
                s.index(rid)
                assets={x["path"]:x for x in s.assets(rid)}
                self.assertEqual(set(assets),{"a.py","unknown.zzz","empty","locked.bin",".env","node_modules"})
                self.assertEqual(assets["unknown.zzz"]["kind"],"unknown")
                self.assertEqual(assets["empty"]["size"],0)
                self.assertIsNone(assets[".env"]["sha256"])
                self.assertEqual(assets[".env"]["status"],"protected")
                self.assertEqual(assets["node_modules"]["status"],"excluded_aggregate")
                a_id=assets["a.py"]["id"]; old_hash=assets["a.py"]["sha256"]
                times=(root/"a.py").stat()
                (root/"a.py").write_text("two",encoding="utf-8")
                os.utime(root/"a.py",ns=(times.st_atime_ns,times.st_mtime_ns))
                s.index(rid)
                changed={x["path"]:x for x in s.assets(rid)}
                self.assertNotEqual(changed["a.py"]["sha256"],old_hash)
                self.assertEqual(changed["a.py"]["id"],a_id)
                (root/"a.py").rename(root/"renamed.py")
                (root/"empty").unlink()
                if os.name!="nt":
                    self.skipTest("Actual Windows exclusive-handle test required")
                kernel=ctypes.WinDLL("kernel32",use_last_error=True)
                kernel.CreateFileW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,wintypes.LPVOID,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
                kernel.CreateFileW.restype=wintypes.HANDLE
                kernel.CloseHandle.argtypes=[wintypes.HANDLE]
                handle=kernel.CreateFileW(str(root/"locked.bin"),0x80000000,0,None,3,0x80,None)
                self.assertNotEqual(handle,ctypes.c_void_p(-1).value)
                try:
                    third=s.index(rid)
                    current={x["path"]:x for x in s.assets(rid,True)}
                    self.assertEqual(current["renamed.py"]["id"],a_id)
                    self.assertEqual(current["empty"]["status"],"deleted")
                    self.assertEqual(current["locked.bin"]["status"],"unreadable")
                    self.assertEqual(current["locked.bin"]["sha256"],assets["locked.bin"]["sha256"])
                    self.assertEqual(third["counts"]["renamed_physical_identity_and_hash"],1)
                finally:
                    kernel.CloseHandle(handle)
            finally:
                s.close()
            s=Service(db)
            try:
                self.assertEqual(s.status(rid)["generation"]["revision"],3)
                self.assertEqual(s.conn.execute("SELECT count(*) FROM asset_history WHERE asset_id=?",(a_id,)).fetchone()[0],3)
                s.index(rid)
                self.assertEqual({x["path"]:x for x in s.assets(rid)}["locked.bin"]["status"],"present")
            finally:
                s.close()

if __name__=="__main__":
    unittest.main()
