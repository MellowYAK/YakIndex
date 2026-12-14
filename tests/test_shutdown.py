import json,os,socket,sqlite3,subprocess,sys,tempfile,time,unittest,urllib.request
from pathlib import Path
from yakindex import lifecycle,ports,mcp_control as ctl
from yakindex.service import Service
class ShutdownTest(unittest.TestCase):
 def test_all_registered_services_and_ports(self):
  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
   b=Path(td);root=b/"project";root.mkdir();(root/"main.py").write_text("def x():\n    return 1\n");db=b/"state"/"index.sqlite3"
   svc=Service(db);rid=svc.register(root)["id"];svc.close()
   ep=ports.set_port(db,"engine","random")["engine"]["configured_port"];mp=ports.free_port(exclude={ep});ctl.configure(db,[rid],"read",mp)
   foreign=socket.socket();foreign.bind(("127.0.0.1",0));foreign.listen();fp=foreign.getsockname()[1]
   ap=ports.free_port(exclude={ep,mp,fp});sp=ports.free_port(exclude={ep,mp,fp,ap})
   children=[];handles=[]
   def launch(action):
    p=subprocess.run([sys.executable,"-m","yakindex.launcher",action,"--db",str(db),"--no-browser"],capture_output=True,text=True,timeout=60)
    self.assertEqual(p.returncode,0,p.stderr);return json.loads(p.stdout)
   def spawn(module,args,stdio=False,env=None):
    log=(b/(module+str(len(children))+".log")).open("wb");handles.append(log)
    p=subprocess.Popen([sys.executable,"-m",module,*args],stdin=subprocess.PIPE if stdio else subprocess.DEVNULL,stdout=subprocess.PIPE if stdio else log,stderr=log,env=env or os.environ.copy())
    children.append(p);return p
   def until(fn):
    end=time.monotonic()+25
    while time.monotonic()<end:
     try:
      if fn():return
     except (OSError,ValueError,KeyError):pass
     time.sleep(.1)
    self.fail("Service readiness not confirmed")
   try:
    engine=launch("start");self.assertEqual(engine["port"],ep);ctl.start(db)
    token="local-test-token-"+"x"*40
    spawn("yakindex.api",["--db",str(db),"--port",str(ap)],env=dict(os.environ,YAKINDEX_API_TOKEN=token))
    spawn("yakindex.mcp_server",["--db",str(db),"--root",rid,"--transport","streamable-http","--port",str(sp)],env=dict(os.environ,YAKINDEX_MCP_TOKEN=token))
    spawn("yakindex.mcp_server",["--db",str(db),"--root",rid],stdio=True)
    spawn("yakindex",["--db",str(db),"watch",rid])
    until(lambda:len(lifecycle.records(db))==6 and not lifecycle.port_closed(ap) and not lifecycle.port_closed(sp))
    run=json.loads(db.with_name(db.name+".run.json").read_text())
    def api(route,body=None):
     q=urllib.request.Request(f"http://127.0.0.1:{ep}/api/v1/{route}",data=json.dumps(body).encode() if body is not None else None,headers={"Authorization":"Bearer "+run["token"],"Content-Type":"application/json"})
     with urllib.request.urlopen(q,timeout=20) as r:return json.load(r)
    api("watch/start",{"root_id":rid});until(lambda:api("watch/status")["phase"]=="WATCHING")
    job=api("index/start",{"root_id":rid,"request_key":"shutdown-test"})
    records=[r for _,r in lifecycle.records(db)];self.assertEqual(len(records),6)
    result=launch("stop");self.assertEqual(result["state"],"STOPPED");self.assertEqual(set(result["ports_closed"]),{ep,mp,ap,sp});self.assertEqual(result["services_closed"],6)
    for r in records:self.assertTrue(lifecycle.exited(r["pid"]),r)
    for p in children:self.assertEqual(p.wait(timeout=10),0)
    self.assertFalse(lifecycle.records(db));self.assertTrue(all(lifecycle.port_closed(p) for p in (ep,mp,ap,sp)));self.assertFalse(lifecycle.port_closed(fp))
    self.assertEqual(ctl.status(db)["state"],"STOPPED");self.assertEqual(launch("status")["state"],"STOPPED")
    with sqlite3.connect(db) as c:
     self.assertEqual(c.execute("pragma integrity_check").fetchone()[0],"ok")
     queued_state=c.execute("select state from index_job where id=?",(job["id"],)).fetchone()[0]
     self.assertIn(queued_state,{"QUEUED","COMPLETE","PARTIAL","FAILED"})
     self.assertGreaterEqual(c.execute("select count(*) from fs_event where event_type='session_stop'").fetchone()[0],2)
    if queued_state=="QUEUED":
     launch("start")
     def completed():
      with sqlite3.connect(db) as c:
       return c.execute("select state from index_job where id=?",(job["id"],)).fetchone()[0] in {"COMPLETE","PARTIAL"}
     until(completed)
     self.assertEqual(launch("stop")["state"],"STOPPED")
     self.assertTrue(lifecycle.port_closed(ep))
    print("SHUTDOWN PASS",result,"foreign listener unchanged; database integrity OK")
   finally:
    try:lifecycle.shutdown(db,timeout=20)
    except Exception:pass
    foreign.close()
    for p in children:
     if p.poll() is None:p.terminate();p.wait(timeout=10)
     if p.stdin:p.stdin.close()
     if p.stdout:p.stdout.close()
    for f in handles:f.close()
