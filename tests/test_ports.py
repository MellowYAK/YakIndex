import time,json,socket,subprocess,sys,tempfile,unittest,urllib.request
from pathlib import Path
from yakindex import ports,mcp_control as ctl
from yakindex.service import Service
class PortsTest(unittest.TestCase):
 def test_real_listener_ports(self):
  with tempfile.TemporaryDirectory() as td:
   b=Path(td);db=b/"state"/"index.sqlite3";root=b/"project";root.mkdir()
   s=Service(db);rid=s.register(root)["id"];s.close()
   def launch(action):
    r=subprocess.run([sys.executable,"-m","yakindex.launcher",action,"--db",str(db),"--no-browser"],capture_output=True,text=True,timeout=40)
    self.assertEqual(r.returncode,0,r.stderr);return json.loads(r.stdout)
   self.assertEqual(ports.engine_port(db),8765)
   first=ports.set_port(db,"engine","random")["engine"]["configured_port"]
   self.assertNotEqual(first,8766)
   with socket.socket() as sock:
    sock.bind(("127.0.0.1",0));busy=sock.getsockname()[1]
    with self.assertRaisesRegex(ValueError,"PORT_IN_USE"):ports.set_port(db,"engine","manual",busy)
   with self.assertRaisesRegex(ValueError,"INVALID_PORT"):ports.set_port(db,"engine","manual",80)
   mport=ports.free_port(exclude={first});ctl.configure(db,[rid],"read",mport)
   cp,_=ctl.paths(db);original=ctl.load(cp)
   try:
    active=launch("start");self.assertEqual(active["port"],first)
    with self.assertRaisesRegex(ValueError,"PORT_CONFLICT"):ports.set_port(db,"mcp","manual",first)
    active=ctl.start(db);self.assertEqual(active["url"],f"http://127.0.0.1:{mport}/mcp")
    with self.assertRaisesRegex(ValueError,"STOP_MCP_FIRST"):ports.set_port(db,"mcp","random")
    ctl.stop(db)
    next_mcp=ports.set_port(db,"mcp","random")["mcp"]["configured_port"]
    self.assertNotIn(next_mcp,{first,mport})
    self.assertEqual(ctl.load(cp),{**original,"port":next_mcp})
    ctl.configure(db,[rid],"read",None);self.assertEqual(ctl.load(cp),{**original,"port":next_mcp})
    self.assertEqual(ctl.start(db)["url"],f"http://127.0.0.1:{next_mcp}/mcp")
    with self.assertRaises(urllib.error.URLError):urllib.request.urlopen(f"http://127.0.0.1:{mport}/mcp",timeout=1)
    new_engine=ports.free_port(exclude={first,next_mcp})
    d=ports.set_port(db,"engine","manual",new_engine)
    self.assertEqual(d["engine"]["active_port"],first);self.assertEqual(d["engine"]["configured_port"],new_engine)
    launch("stop");self.assertEqual(launch("start")["port"],new_engine)
    self.assertEqual(ports.snapshot(db)["engine"]["active_port"],new_engine)
    self.assertEqual(ctl.load(cp),{**original,"port":next_mcp})
   finally:
    ctl.stop(db);last=ports.snapshot(db);launch("stop")
    # Run records disappear before the Windows process releases inherited log handles.
    log=db.parent/"logs"/"server.log"
    for _ in range(50):
     try:
      if log.exists():log.rename(log.with_suffix(".closed"))
      break
     except PermissionError:time.sleep(.1)
