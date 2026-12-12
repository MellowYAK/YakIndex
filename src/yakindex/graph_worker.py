"""Restricted code-only Graphify worker, never invokes an external model."""
import json
import sys
from pathlib import Path
from importlib.metadata import version

def main():
    def offline(event,args):
        if event.startswith("socket.") or event=="subprocess.Popen":
            raise RuntimeError("Network/process prohibited during extraction")
    sys.addaudithook(offline)
    if version("graphifyy")!="0.9.129": raise RuntimeError("Unexpected Graphify version")
    from graphify.extract import extract
    root,cache,out=map(Path,sys.argv[1:])
    paths=sorted(p for p in root.rglob("*") if p.is_file())
    result=extract(paths,root=root,cache_root=cache,parallel=False) if paths else {"nodes":[],"edges":[],"failed_sources":[],"skipped_sources":[],"input_tokens":0,"output_tokens":0}
    if result["input_tokens"] or result["output_tokens"]:raise RuntimeError("Unexpected model tokens")
    if sys.platform=="win32":
        import ctypes
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_=[("cb",wintypes.DWORD),("faults",wintypes.DWORD)]+[(name,ctypes.c_size_t) for name in ("peak","working","quota_peak_paged","quota_paged","quota_peak_nonpaged","quota_nonpaged","pagefile","peak_pagefile")]
        counters=Counters();counters.cb=ctypes.sizeof(counters)
        kernel=ctypes.WinDLL("kernel32");kernel.GetCurrentProcess.restype=wintypes.HANDLE
        psapi=ctypes.WinDLL("psapi");psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
        if psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(),ctypes.byref(counters),counters.cb):result["peak_working_set_bytes"]=counters.peak
    out.write_text(json.dumps(result,ensure_ascii=True),encoding="utf-8")
if __name__=="__main__":main()
