"""Cooperative owner-local shutdown, scoped to a single canonical database.

Records contain no credentials. Never terminate another process by PID or port.
Long-lived services acknowledge their own stop signal and finish admitted work.
"""
import contextlib,errno,json,os,socket,threading,time,uuid
from pathlib import Path

def folder(db):
    p=Path(db).resolve()
    return p.with_name(p.name+".services")
def barrier(db):return folder(db)/"shutdown.json"

def exited(pid):
    if type(pid) is not int or pid<=0:return False
    if os.name=="nt":
        import ctypes
        k=ctypes.WinDLL("kernel32",use_last_error=True)
        k.OpenProcess.restype=ctypes.c_void_p;k.OpenProcess.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.c_uint32]
        k.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_uint32];k.CloseHandle.argtypes=[ctypes.c_void_p]
        h=k.OpenProcess(0x100000,False,pid)
        if not h:return ctypes.get_last_error()==87
        try:return k.WaitForSingleObject(h,0)==0
        finally:k.CloseHandle(h)
    try:os.kill(pid,0)
    except ProcessLookupError:return True
    except OSError:return False
    try:return Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[1].split()[0]=="Z"
    except (OSError,IndexError):return False

def port_closed(port):
    with socket.socket() as sock:
        sock.settimeout(3 if os.name=="nt" else .8)
        return sock.connect_ex(("127.0.0.1",port)) in {errno.ECONNREFUSED,10061}

def write_new(path,data):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w",encoding="utf-8") as f:
        json.dump(data,f);f.flush()

def ensure_open(db):
    if barrier(db).exists():raise ValueError("YakIndex shutdown in progress; retry after it completes")

class Session:
    def __init__(self,db,kind,port=None):
        self.db=Path(db).resolve();self.kind=kind;self.port=port
        self.id=uuid.uuid4().hex;self.path=folder(db)/(self.id+".json");self.signal=self.path.with_suffix(".stop")
        self.done=threading.Event();self.thread=None
    def __enter__(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        ensure_open(self.db)
        write_new(self.path,{"id":self.id,"pid":os.getpid(),"kind":self.kind,"port":self.port})
        try:ensure_open(self.db)
        except BaseException:self.path.unlink(missing_ok=True);raise
        return self
    def monitor(self,callback):
        def work():
            while not self.done.wait(.1):
                if self.signal.exists() or barrier(self.db).exists():
                    callback();return
        self.thread=threading.Thread(target=work,name="YakIndexShutdown",daemon=True);self.thread.start()
    def __exit__(self,*exc):
        self.done.set()
        # Keep the record until the controller verifies the process has exited.
        if not self.signal.exists() and not barrier(self.db).exists():
            self.path.unlink(missing_ok=True)
        return False

class DrainingAccess:
    """Close admission first; wait for already admitted synchronous tool calls."""
    def __init__(self,access):
        self.access=access;self.condition=threading.Condition();self.active=0;self.closing=False
        self.role=access.role;self.roots=access.roots
    def call(self,*args,**kwargs):
        with self.condition:
            if self.closing:
                return {"status":"error","data":None,"errors":["YakIndex is shutting down"]}
            self.active+=1
        try:return self.access.call(*args,**kwargs)
        finally:
            with self.condition:self.active-=1;self.condition.notify_all()
    def drain(self):
        with self.condition:
            self.closing=True
            while self.active:self.condition.wait()

def records(db):
    result=[]
    for p in folder(db).glob("*.json"):
        if p.name=="shutdown.json":continue
        try:
            d=json.loads(p.read_text(encoding="utf-8"))
            if d["id"]!=p.stem or type(d["pid"]) is not int or d["pid"]<=0 or (d["port"] is not None and (type(d["port"]) is not int or not 1024<=d["port"]<=65535)):
                raise ValueError("Invalid service record")
            result.append((p,d))
        except (OSError,ValueError,KeyError,TypeError):
            # A record may be in the middle of its exclusive creation.
            if p.exists():raise ValueError("Unconfirmed YakIndex service record: "+p.name)
    return result

def wait_closed(state,timeout=300):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if exited(state["pid"]) and (not state.get("port") or port_closed(state["port"])):return
        time.sleep(.1)
    raise ValueError("Process or listener closure not confirmed")

def shutdown(db,timeout=300):
    from . import launcher,mcp_control
    db=Path(db).resolve();lock=barrier(db);lock.parent.mkdir(parents=True,exist_ok=True)
    try:write_new(lock,{"pid":os.getpid()})
    except FileExistsError:raise ValueError("Shutdown already in progress or requires local inspection")
    deadline=time.monotonic()+timeout;tracked={};legacy=[];errors=[];confirmed=set()
    try:
        while True:
            try:
                for path,state in records(db):tracked[path]=state
                break
            except ValueError:
                if time.monotonic()>=deadline:raise
                time.sleep(.1)
        managed=[(launcher.state_path(db),launcher.read_state(launcher.state_path(db)),launcher.ready,lambda s:launcher.request(s,"shutdown","POST")),
                 (mcp_control.paths(db)[1],mcp_control.load(mcp_control.paths(db)[1]),mcp_control.identity,lambda s:mcp_control.control(s,"shutdown"))]
        for path,state,identity,stop in managed:
            if not state:continue
            if any(r["pid"]==state["pid"] and r["port"]==state["port"] for r in tracked.values()):continue
            try:
                if identity(state):
                    response=stop(state)
                    if response.get("instance_id")!=state["instance_id"]:raise ValueError("Instance mismatch")
                    legacy.append((path,state))
                elif not (exited(state["pid"]) and port_closed(state["port"]) and launcher.recover(path,state)):
                    # A transitional process may still be registered on next poll.
                    legacy.append((path,state))
            except (OSError,ValueError,KeyError) as exc:errors.append(path.name+": "+str(exc))
        while True:
            try:
                for path,state in records(db):tracked[path]=state
            except ValueError:
                if time.monotonic()>=deadline:raise
                time.sleep(.1);continue
            pending=[]
            for path,state in tracked.items():
                if path in confirmed:continue
                if exited(state["pid"]) and (not state.get("port") or port_closed(state["port"])):
                    path.unlink(missing_ok=True);path.with_suffix(".stop").unlink(missing_ok=True);confirmed.add(path)
                else:
                    pending.append(state)
                    if path.exists():path.with_suffix(".stop").touch(exist_ok=True)
            for path,state in legacy:
                if path in confirmed:continue
                if not exited(state["pid"]) or not port_closed(state["port"]) or path.exists():pending.append(state)
                else:confirmed.add(path)
            if not pending:break
            if time.monotonic()>=deadline:
                errors.extend("Unconfirmed shutdown: "+str(x.get("kind","managed listener"))+" PID "+str(x["pid"]) for x in pending);break
            time.sleep(.15)
        if launcher.state_path(db).exists() or mcp_control.paths(db)[1].exists():errors.append("Managed runtime record still present")
        if errors:raise ValueError("; ".join(errors))
        return {"state":"STOPPED","services_closed":len(tracked)+len(legacy),"ports_closed":sorted({x["port"] for x in list(tracked.values())+[s for _,s in legacy] if x.get("port")})}
    finally:lock.unlink(missing_ok=True)
