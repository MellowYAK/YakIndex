"""Recover orphaned local run records only when process absence and free port are established."""
import os,socket,json,datetime,uuid
from pathlib import Path

def absent(pid):
    if not isinstance(pid,int) or pid<=0:return False
    if os.name=="nt":
        import ctypes
        k=ctypes.WinDLL("kernel32",use_last_error=True)
        k.OpenProcess.restype=ctypes.c_void_p;k.OpenProcess.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.c_uint32];k.CloseHandle.argtypes=[ctypes.c_void_p]
        h=k.OpenProcess(0x1000,False,pid)
        if h:k.CloseHandle(h);return False
        return ctypes.get_last_error()==87
    try:os.kill(pid,0)
    except ProcessLookupError:return True
    except OSError:return False
    return False

def orphaned(state):
    if not isinstance(state,dict) or not absent(state.get("pid")):return False
    port=state.get("port")
    if not isinstance(port,int) or not 1024<=port<=65535:return False
    try:
        with socket.socket() as s:
            if os.name=="nt":s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            s.bind(("127.0.0.1",port))
        return True
    except OSError:return False

def recover(path,state):
    path=Path(path)
    if not orphaned(state):return False
    lock=path.with_name(path.name+".recovery-lock")
    try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    except FileExistsError:return False
    try:
        os.close(fd)
        try:current=json.loads(path.read_text(encoding="utf-8"))
        except (OSError,ValueError):return False
        if current!=state or not orphaned(current):return False
        archive=path.with_name(path.name+".orphan-"+datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex)
        path.rename(archive)
        return True
    finally:lock.unlink(missing_ok=True)
