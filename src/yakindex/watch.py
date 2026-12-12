"""Single periodic reconciliation watcher; full content hashes, no missed-event reliance."""
import time
from .service import Service

def watch(db,root_id,interval=2.0,stop=None,on_result=None):
    if interval<0.5: raise ValueError("Minimum interval is 0.5 seconds")
    svc=Service(db)
    try:
        while stop is None or not stop.is_set():
            result=svc.index(root_id)
            if on_result: on_result(result)
            if stop is None: time.sleep(interval)
            elif stop.wait(interval):break
    finally:svc.close()
