import asyncio,json,socket,tempfile,unittest,urllib.request,urllib.error
from pathlib import Path
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from yakindex.service import Service
from yakindex import mcp_control as ctl
from yakindex import __version__

class ManagedMCP(unittest.TestCase):
 def test_persistent_default_role(self):
  from yakindex.onboarding import config
  with tempfile.TemporaryDirectory() as td:
   base=Path(td);db=base/'state'/'index.sqlite3';root=base/'project';root.mkdir()
   svc=Service(db);rid=svc.register(root)['id'];svc.close()
   self.assertEqual(ctl.configure(db,[rid])['role'],'write')
   cp,_=ctl.paths(db);token=ctl.load(cp)['token']
   self.assertEqual(ctl.configure(db,[rid])['role'],'write')
   self.assertEqual(ctl.load(cp)['token'],token)
   self.assertEqual(ctl.configure(db,[rid],'read')['role'],'read')
   self.assertEqual(ctl.configure(db,[rid])['role'],'read')
   self.assertEqual(ctl.configure(db,[rid],'write')['role'],'write')
   self.assertEqual(config(db,[rid])['mcpServers']['yakindex']['args'][-3],'write')
   self.assertIn('read',config(db,[rid],'read')['mcpServers']['yakindex']['args'])
   with self.assertRaises(ValueError):ctl.set_auth_mode(db,'trusted-local-read',True)

 def test_real_http_lifecycle(self):
  with tempfile.TemporaryDirectory() as td:
   base=Path(td);db=base/'state'/'index.sqlite3';a=base/'project';b=base/'other';a.mkdir();b.mkdir();(a/'hello.py').write_text('print(123)')
   svc=Service(db);rid=svc.register(a)['id'];other=svc.register(b)['id'];svc.index(rid);svc.close()
   with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
   self.assertEqual(ctl.status(db)['state'],'STOPPED');self.assertFalse(ctl.status(db)['configured'])
   ctl.configure(db,[rid],'read',port);self.assertEqual(ctl.status(db)['state'],'STOPPED')
   try:
    active=ctl.start(db);self.assertEqual(active['state'],'ACTIVE');self.assertEqual(active['version'],__version__);self.assertEqual(ctl.start(db)['pid'],active['pid']);self.assertNotIn('token',active)
    with self.assertRaises(ValueError):ctl.configure(db,[other],'review',port)
    config,_=ctl.paths(db);token=ctl.load(config)['token'];url=active['url']
    for target,headers,method in [(url,{},'GET'),(url,{'Authorization':'Bearer wrong'},'POST'),(f'http://127.0.0.1:{port}/_yakindex/shutdown',{'Authorization':'Bearer '+token},'POST')]:
     with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(urllib.request.Request(target,headers=headers,method=method),timeout=3)
     self.assertEqual(e.exception.code,401 if target==url else 403)
     if target==url:self.assertIn('resource_metadata',e.exception.headers['WWW-Authenticate'])
    async def check():
     async with httpx2.AsyncClient(headers={'Authorization':'Bearer '+token},timeout=10) as http:
      async with streamable_http_client(url,http_client=http) as (read,write,*_):
       async with ClientSession(read,write) as session:
        info=await session.initialize();self.assertEqual(info.server_info.version,__version__);self.assertEqual(len((await session.list_tools()).tools),46)
        for op,args,expected in [('yakindex_work_audit',{'root_id':rid},'ok'),('yakindex_work_prepare',{'root_id':rid},'error'),('yakindex_project_status',{'root_id':rid},'ok'),('yakindex_project_status',{'root_id':other},'error'),('yakindex_checkpoint_create',{'root_id':rid,'label':'blocked'},'error')]:
         r=await session.call_tool(op,args);d=r.structured_content or json.loads(r.content[0].text);self.assertEqual(d['status'],expected)
    asyncio.run(check())
   finally:self.assertEqual(ctl.stop(db)['state'],'STOPPED')
   with self.assertRaises(urllib.error.URLError):urllib.request.urlopen(url,timeout=2)
   svc=Service(db)
   try:self.assertEqual(svc.status(rid)['root']['id'],rid)
   finally:svc.close()
