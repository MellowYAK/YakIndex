"""Owner-local multi-root watcher lifecycle; durable indexing stays in QueueWorker."""
import os,threading,time
from pathlib import Path
from .service import Service
from .watch import watch

class ManagedWatchers:
    def __init__(self,db):
        self.db=db
        self.lock=threading.RLock()
        self.closing=threading.Event()
        self.wakeup=threading.Event()
        self.states={}
        self.supervisor=None
        self.lease=None

    def preferences(self):
        svc=Service(self.db)
        try:
            disabled={row[0] for row in svc.conn.execute("SELECT root_id FROM watch_preference WHERE enabled=0")}
            return {row["id"]:row["id"] not in disabled for row in svc.roots()}
        finally:svc.close()

    def _acquire_lease(self):
        path=Path(self.db).resolve().with_name(Path(self.db).name+".watch.lock")
        path.parent.mkdir(parents=True,exist_ok=True)
        f=path.open("a+b")
        try:
            if os.name=="nt":
                import msvcrt
                f.seek(0,os.SEEK_END)
                if not f.tell():f.write(b"0");f.flush()
                f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BaseException:
            f.close();raise RuntimeError("WATCH_MANAGER_ALREADY_ACTIVE")
        self.lease=f

    def start(self):
        with self.lock:
            if self.closing.is_set():raise RuntimeError("WATCH_MANAGER_CLOSED")
            if self.supervisor is not None:return
            self.supervisor=threading.Thread(target=self._run,name="YakIndexWatchManager")
            self.supervisor.start()

    def _start_locked(self,rid):
        old=self.states.get(rid)
        if old and old["thread"] and old["thread"].is_alive():return
        stop=threading.Event()
        state={"root_id":rid,"enabled":True,"phase":"STARTING","error":None,"last_result":None,
               "stop":stop,"thread":None,"retry_at":0.0}
        self.states[rid]=state
        def ready():
            with self.lock:
                if not stop.is_set():state["phase"]="WATCHING"
        def result(value):
            with self.lock:state["last_result"]=value
        def worker():
            try:watch(self.db,rid,2,stop,result,ready,queued=True)
            except Exception as exc:
                with self.lock:
                    state.update(phase="FAILED",error=type(exc).__name__,retry_at=time.monotonic()+30)
            finally:
                with self.lock:
                    if state["phase"]!="FAILED":state["phase"]="STOPPED"
        state["thread"]=threading.Thread(target=worker,name="YakIndexWatch-"+rid)
        state["thread"].start()

    def _stop_locked(self,state):
        state["stop"].set()
        if state["thread"] and state["thread"].is_alive():state["phase"]="STOPPING"
        else:state["phase"]="STOPPED"

    def reconcile(self):
        with self.lock:
            if self.closing.is_set():return
            prefs=self.preferences()
            for rid,state in list(self.states.items()):
                if not prefs.get(rid,False):
                    state["enabled"]=False
                    self._stop_locked(state)
            for rid,enabled in prefs.items():
                if not enabled:
                    if rid not in self.states:
                        self.states[rid]={"root_id":rid,"enabled":False,"phase":"STOPPED","error":None,
                            "last_result":None,"stop":threading.Event(),"thread":None,"retry_at":0.0}
                    continue
                state=self.states.get(rid)
                if state:state["enabled"]=True
                if not state or ((not state["thread"] or not state["thread"].is_alive())
                                 and time.monotonic()>=state["retry_at"]):
                    self._start_locked(rid)

    def _run(self):
        while not self.closing.is_set():
            try:
                if not self.lease:
                    try:self._acquire_lease()
                    except RuntimeError:
                        self.wakeup.wait(1.0);self.wakeup.clear();continue
                self.reconcile()
            except Exception:
                # Retry temporary database/open failures without discarding preferences.
                import logging
                logging.getLogger(__name__).warning("WATCH_MANAGER_RECONCILE_FAILED")
            self.wakeup.wait(1.0);self.wakeup.clear()

    def set_enabled(self,rid,enabled):
        with self.lock:
            if self.closing.is_set():raise RuntimeError("WATCH_MANAGER_CLOSED")
            svc=Service(self.db)
            try:
                svc.root(rid)
                with svc.conn:
                    svc.conn.execute("INSERT INTO watch_preference(root_id,enabled) VALUES(?,?) ON CONFLICT(root_id) DO UPDATE SET enabled=excluded.enabled",(rid,int(enabled)))
            finally:svc.close()
            state=self.states.get(rid)
            if state:
                state["enabled"]=enabled
                state["retry_at"]=0
                if not enabled:self._stop_locked(state)
            if enabled and self.lease:self._start_locked(rid)
            elif not enabled and not state:self.states[rid]={"root_id":rid,"enabled":False,"phase":"STOPPED","error":None,"last_result":None,"stop":threading.Event(),"thread":None,"retry_at":0.0}
        self.wakeup.set()
        return self.status(rid)

    def status(self,rid=None):
        with self.lock:
            if not self.lease and not self.closing.is_set():
                return {"root_id":rid,"enabled":None,"phase":"STANDBY","error":None,"last_result":None,"running":False,"roots":[]}
            def public(state):
                return {k:state[k] for k in ("root_id","enabled","phase","error","last_result")}|{
                    "running":bool(state["thread"] and state["thread"].is_alive())}
            if rid is not None:
                state=self.states.get(rid)
                return public(state) if state else {"root_id":rid,"enabled":True,"phase":"STARTING","error":None,"last_result":None,"running":False}
            roots=[public(x) for x in self.states.values()]
            if len(roots)==1:return roots[0]|{"roots":roots}
            return {"root_id":None,"running":any(x["running"] for x in roots),
                "phase":"WATCHING" if any(x["phase"]=="WATCHING" for x in roots) else
                "STARTING" if any(x["phase"]=="STARTING" for x in roots) else
                "STOPPING" if any(x["phase"]=="STOPPING" for x in roots) else
                "FAILED" if any(x["phase"]=="FAILED" for x in roots) else "STOPPED",
                "error":None,"last_result":None,"roots":roots}

    def begin_shutdown(self):
        with self.lock:
            self.closing.set();self.wakeup.set()
            for state in self.states.values():self._stop_locked(state)

    def close(self):
        self.begin_shutdown()
        if self.supervisor:self.supervisor.join()
        with self.lock:threads=[x["thread"] for x in self.states.values() if x["thread"]]
        for thread in threads:thread.join()
        if self.lease:self.lease.close();self.lease=None
