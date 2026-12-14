"""One native event observer plus canonical periodic reconciliation per authorized root."""
import json,queue,threading,time
from pathlib import Path
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer
from .service import Service
from .workspace import uid,now
from .inventory import EXCLUDED_DIRS,protected

class EventJournal(FileSystemEventHandler):
    def __init__(self,root):
        self.root=root
        self.events=queue.Queue(maxsize=20000)
        self.lock=threading.Lock()
        self.lost=0
    def relative(self,path):
        if not path:return None
        try:rel=Path(path).relative_to(self.root)
        except ValueError:return None
        if any(part.casefold() in EXCLUDED_DIRS for part in rel.parts[:-1]):return None
        if any(protected(Path(part)) for part in rel.parts[:-1]):return None
        return rel.as_posix()
    def on_any_event(self,event):
        if event.event_type not in {"created","modified","deleted","moved"}:return
        if event.is_directory and event.event_type=="modified":return
        source=self.relative(event.src_path)
        dest=self.relative(getattr(event,"dest_path",None))
        if not source and not dest:return
        row=(event.event_type,source,dest,now(),json.dumps({"directory":event.is_directory,"hash_status":"RECONCILIATION_REQUIRED","synthetic":event.is_synthetic}))
        try:self.events.put_nowait(row)
        except queue.Full:
            with self.lock:self.lost+=1
    def drain(self,svc,rid,session):
        rows=[]
        while True:
            try:rows.append(self.events.get_nowait())
            except queue.Empty:break
            if len(rows)>=20000:break
        with self.lock:
            lost=self.lost;self.lost=0
        if lost:rows.append(("coverage_gap",None,None,now(),json.dumps({"queue_overflow":lost})))
        if rows:
            with svc.conn:svc.conn.executemany("INSERT INTO fs_event(root_id,session_id,event_type,path,dest_path,observed_at,detail) VALUES(?,?,?,?,?,?,?)",[(rid,session,*row) for row in rows])
        return len(rows)

def watch(db,root_id,interval=2.0,stop=None,on_result=None,on_ready=None,queued=False):
    if interval<0.5:raise ValueError("Minimum interval is 0.5 seconds")
    svc=Service(db);observer=Observer();session=uid();started=False
    def marker(kind,detail):
        with svc.conn:svc.conn.execute("INSERT INTO fs_event(root_id,session_id,event_type,path,dest_path,observed_at,detail) VALUES(?,?,?,NULL,NULL,?,?)",(root_id,session,kind,now(),json.dumps(detail)))
    try:
        root=Path(svc.root(root_id)["path"]);journal=EventJournal(root)
        observer.schedule(journal,str(root),recursive=True)
        observer.start();started=True
        marker("session_start",{"backend":type(observer).__name__,"coverage":"BEST_EFFORT_NATIVE_EVENTS"})
        if on_ready:on_ready()
        dirty=True;last_scan=0.0;pending=None
        while stop is None or not stop.is_set():
            dirty=bool(journal.drain(svc,root_id,session)) or dirty
            if not observer.is_alive():
                marker("coverage_gap",{"reason":"observer stopped"});raise RuntimeError("Filesystem observer stopped")
            if queued:
                from . import jobs
                if pending:
                    job=jobs.status(svc,root_id,pending)
                    if job["state"] not in {"QUEUED","RUNNING"}:
                        pending=None
                        if on_result:on_result({"job_id":job["id"],"state":job["state"],"result":job["result"]})
                if not pending and (dirty or time.monotonic()-last_scan>=60):
                    if stop is not None and stop.is_set():break
                    active=jobs.existing(svc.conn,root_id)
                    job=active or jobs.enqueue(svc,root_id)
                    pending=job["id"];last_scan=time.monotonic()
                    # An existing job may already be scanning; retain dirty state
                    # until a new scan can be queued after its terminal result.
                    dirty=bool(active) or job["state"]=="RUNNING"
            elif dirty or time.monotonic()-last_scan>=60:
                result=svc.index(root_id);last_scan=time.monotonic()
                dirty=bool(journal.drain(svc,root_id,session))
                if on_result:on_result(result)
            deadline=time.monotonic()+interval
            while time.monotonic()<deadline and (stop is None or not stop.is_set()):
                dirty=bool(journal.drain(svc,root_id,session)) or dirty
                delay=min(0.1,max(0,deadline-time.monotonic()))
                if stop is None:time.sleep(delay)
                else:stop.wait(delay)
    finally:
        try:
            if started:
                observer.stop();observer.join()
                journal.drain(svc,root_id,session)
                marker("session_stop",{"coverage":"STOPPED"})
        finally:svc.close()
