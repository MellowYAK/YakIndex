"""Owner-local bounded rotation of diagnostic logs only, before service startup."""
import os
from pathlib import Path

def _setting(name,default):
    try:return max(0,int(os.environ.get(name,str(default))))
    except (ValueError,OverflowError):return default

def rotate_before_start(path):
    path=Path(path)
    size=_setting("YAKINDEX_DIAGNOSTIC_LOG_MAX_BYTES",0)
    keep=_setting("YAKINDEX_DIAGNOSTIC_LOG_ARCHIVES",3)
    if not size or not keep:return
    try:
        if not path.is_file() or path.stat().st_size<size:return
        # No source, audit DB, CAS, evidence or user files are affected.
        for n in range(keep,1,-1):
            old=path.with_name(path.name+"."+str(n-1))
            if old.exists():os.replace(old,path.with_name(path.name+"."+str(n)))
        os.replace(path,path.with_name(path.name+".1"))
    except OSError:
        # Diagnostic rotation must not prevent recovery or service startup.
        return
