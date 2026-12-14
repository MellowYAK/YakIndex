"""Actual managed MCP listener and OAuth client exchange (no external network)."""
import asyncio,json,tempfile,unittest,urllib.request,urllib.error,os,sys,subprocess
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pathlib import Path
from urllib.parse import urlencode,urlsplit,parse_qs
from yakindex import mcp_control as ctl,ports
from yakindex.oauth import Store,pkce
from yakindex.service import Service

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

class LiveOAuth(unittest.TestCase):
    def test_managed_listener(self):
        self._managed_listener("read")

    def test_write_oauth_index_refresh(self):
        self._managed_listener("write")

    def _managed_listener(self,role):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root=Path(td)/"project";root.mkdir()
            db=Path(td)/"state"/"index.sqlite3";svc=Service(db)
            rid=svc.register(root)["id"];svc.close()
            port=ports.free_port();ctl.configure(db,[rid],role,port)
            config=ctl.load(ctl.paths(db)[0]);base=f"http://127.0.0.1:{port}"
            opener=urllib.request.build_opener(NoRedirect())
            def request(path,body=None,form=False,token=None,session=None):
                headers={"Accept":"application/json, text/event-stream"}
                if token:headers["Authorization"]="Bearer "+token
                if session:headers["Mcp-Session-Id"]=session
                if body is not None:
                    headers["Content-Type"]="application/x-www-form-urlencoded" if form else "application/json"
                    body=(urlencode(body) if form else json.dumps(body)).encode()
                req=urllib.request.Request(path if path.startswith("http") else base+path,data=body,headers=headers)
                try:r=opener.open(req,timeout=15)
                except urllib.error.HTTPError as e:r=e
                with r:
                    if "text/event-stream" in r.headers.get("Content-Type",""):
                        for _ in range(20):
                            line=r.readline(131072).decode().strip()
                            if line.startswith("data:"):return r.status,r.headers,json.loads(line[5:])
                        raise AssertionError("Missing SSE JSON-RPC payload")
                    raw=r.read()
                    return r.status,r.headers,json.loads(raw) if raw and "application/json" in r.headers.get("Content-Type","") else raw
            try:
                self.assertEqual(ctl.start(db)["state"],"ACTIVE")
                status,h,_=request("/mcp");self.assertEqual(status,401);self.assertIn("resource_metadata",h["WWW-Authenticate"])
                status,_,metadata=request("/.well-known/oauth-protected-resource/mcp");self.assertEqual(status,200);self.assertEqual(metadata["resource"],base+"/mcp")
                status,_,metadata=request("/.well-known/oauth-authorization-server");self.assertEqual(status,200)
                redirect="https://client.example.test/callback";received=[]
                if os.environ.get("YAKINDEX_OAUTH_BROWSER")=="1":
                    from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
                    from threading import Thread
                    class Callback(BaseHTTPRequestHandler):
                        def do_GET(self):
                            received.append(parse_qs(urlsplit(self.path).query))
                            self.send_response(200);self.end_headers();self.wfile.write(b"Fixture callback received")
                        def log_message(self,*args):pass
                    callback_server=ThreadingHTTPServer(("127.0.0.1",0),Callback)
                    Thread(target=callback_server.serve_forever,daemon=True).start()
                    self.addCleanup(callback_server.server_close);self.addCleanup(callback_server.shutdown)
                    redirect=f"http://127.0.0.1:{callback_server.server_port}/callback"
                status,_,client=request(metadata["registration_endpoint"],{"redirect_uris":[redirect],"client_name":"Live fixture"})
                self.assertEqual(status,201);cid=client["client_id"];verifier="v"*64
                status,h,_=request(metadata["authorization_endpoint"]+"?"+urlencode({"client_id":cid,"redirect_uri":redirect,"response_type":"code","code_challenge_method":"S256","code_challenge":pkce(verifier),"state":"live","resource":base+"/mcp"}))
                self.assertEqual(status,303);pending=h["Location"]
                store=Store(db,config);row=store.pending()[0]
                self.assertGreater(row["expires_at"],__import__("time").time())
                self.assertEqual(request(pending)[0],200)
                if os.environ.get("YAKINDEX_OAUTH_BROWSER")=="1":
                    script=Path(__file__).resolve().parents[1]/"ui"/"tests"/"oauth-browser.mjs"
                    run=subprocess.run(["node",str(script),pending,sys.executable,str(db),row["pairing"],redirect],capture_output=True,text=True,timeout=45)
                    self.assertEqual(run.returncode,0,run.stderr)
                    callback=json.loads(run.stdout)
                    self.assertEqual(callback["state"],"live");code=callback["code"]
                    self.assertEqual(received[0]["code"],[code]);self.assertEqual(received[0]["state"],["live"])
                else:
                    receipt=store.decide(row["pairing"],True);self.assertEqual(receipt["state"],"approved")
                    status,h,_=request(pending);self.assertEqual(status,303);code=parse_qs(urlsplit(h["Location"]).query)["code"][0]
                self.assertEqual(store.snapshot()["recent"][0]["state"],"callback_issued")
                self.assertEqual(request(pending)[0],400)
                status,_,tokens=request(metadata["token_endpoint"],{"grant_type":"authorization_code","client_id":cid,"redirect_uri":redirect,"code":code,"code_verifier":verifier,"resource":base+"/mcp"},form=True)
                self.assertEqual(status,200);token=tokens["access_token"]
                self.assertEqual(store.snapshot()["recent"][0]["state"],"token_exchanged")
                refresh={"grant_type":"refresh_token","client_id":cid,"refresh_token":tokens["refresh_token"],"resource":base+"/mcp"}
                status,_,new=request(metadata["token_endpoint"],refresh,form=True)
                self.assertEqual(status,200);self.assertEqual(store.snapshot()["recent"][0]["state"],"token_refreshed")
                self.assertEqual(request(metadata["token_endpoint"],refresh,form=True)[0],400)
                self.assertEqual(request("/mcp",token=token)[0],401);token=new["access_token"]
                async def check():
                    async with httpx2.AsyncClient(headers={"Authorization":"Bearer "+token},timeout=15) as http:
                        async with streamable_http_client(base+"/mcp",http_client=http) as (read,write,*_):
                            async with ClientSession(read,write) as session:
                                info=await session.initialize();self.assertEqual(info.server_info.name,"YakIndex")
                                self.assertIn("yakindex_usage",{t.name for t in (await session.list_tools()).tools})
                                result=await session.call_tool("yakindex_usage",{})
                                data=result.structured_content or json.loads(result.content[0].text)
                                self.assertEqual(data["role"],role);self.assertEqual(data["scope"],[rid])
                                self.assertEqual("index_refresh" in data["allowed_operations"],role=="write")
                                (root/"fixture.txt").write_text("unchanged source")
                                refresh=await session.call_tool("yakindex_index_refresh",{"root_id":rid})
                                result=refresh.structured_content or json.loads(refresh.content[0].text)
                                self.assertEqual(result["status"],"ok" if role=="write" else "error",result)
                                if role=="write":
                                    self.assertEqual(result["data"]["state"],"COMPLETE")
                                    self.assertEqual((root/"fixture.txt").read_text(),"unchanged source")
                                else:self.assertIn("required=write",result["errors"][0])
                                outside=await session.call_tool("yakindex_index_refresh",{"root_id":"outside-granted-root"})
                                self.assertEqual((outside.structured_content or json.loads(outside.content[0].text))["status"],"error")
                                blocked=await session.call_tool("yakindex_checkpoint_create",{"root_id":rid,"label":"blocked"})
                                data=blocked.structured_content or json.loads(blocked.content[0].text)
                                self.assertEqual(data["status"],"error")
                asyncio.run(check())
                store.revoke_all()
                self.assertEqual(request("/mcp",token=token)[0],401)
            finally:ctl.stop(db)

    def test_trusted_local_actual_sdk(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root=Path(td)/"project";root.mkdir()
            db=Path(td)/"state"/"index.sqlite3";svc=Service(db)
            rid=svc.register(root)["id"];svc.close()
            port=ports.free_port();ctl.configure(db,[rid],"read",port)
            with self.assertRaises(ValueError):ctl.set_auth_mode(db,"trusted-local-read")
            self.assertEqual(ctl.set_auth_mode(db,"trusted-local-read",True)["auth_mode"],"trusted-local-read")
            try:
                ctl.start(db)
                with self.assertRaises(ValueError):ctl.set_auth_mode(db,"secure")
                async def check():
                    async with httpx2.AsyncClient(timeout=15) as http:
                        async with streamable_http_client(f"http://127.0.0.1:{port}/mcp",http_client=http) as (read,write,*_):
                            async with ClientSession(read,write) as session:
                                await session.initialize()
                                self.assertIn("yakindex_usage",{t.name for t in (await session.list_tools()).tools})
                                result=await session.call_tool("yakindex_checkpoint_create",{"root_id":rid,"label":"blocked"})
                                data=result.structured_content or json.loads(result.content[0].text)
                                self.assertEqual(data["status"],"error")
                asyncio.run(check())
            finally:ctl.stop(db)
            ctl.configure(db,[rid],"write",port)
            self.assertEqual(ctl.status(db)["auth_mode"],"oauth-or-bearer")
            with self.assertRaises(ValueError):ctl.set_auth_mode(db,"trusted-local-read",True)

    def test_transport_and_auth_matrix(self):
        from mcp.client.sse import sse_client
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root=Path(td)/"project";root.mkdir()
            db=Path(td)/"state"/"index.sqlite3";svc=Service(db)
            rid=svc.register(root)["id"];svc.close()
            port=ports.free_port();ctl.configure(db,[rid],"read",port)
            token=ctl.load(ctl.paths(db)[0])["token"]
            async def verify(transport,headers,url):
                async def use(streams):
                    async with ClientSession(streams[0],streams[1]) as session:
                        await session.initialize()
                        self.assertIn("yakindex_usage",{t.name for t in (await session.list_tools()).tools})
                        result=await session.call_tool("yakindex_usage",{})
                        data=result.structured_content or json.loads(result.content[0].text)
                        self.assertEqual(data["role"],"read");self.assertEqual(data["scope"],[rid])
                async with httpx2.AsyncClient(headers=headers,timeout=15) as http:
                    if transport=="legacy-sse":
                        async with sse_client(url,headers=headers,timeout=15,sse_read_timeout=15) as streams:await use(streams)
                    else:
                        async with streamable_http_client(url,http_client=http) as streams:await use(streams)
            for transport,mode in [("streamable-json","bearer-only"),("stateless","secure"),("stateless-json","api-key"),("legacy-sse","bearer-only"),("legacy-sse","trusted-local-read")]:
                with self.subTest(transport=transport,mode=mode):
                    ctl.set_transport(db,transport);ctl.set_auth_mode(db,mode,True)
                    self.assertEqual(ctl.status(db)["transport_profile"],transport)
                    try:
                        state=ctl.start(db);url=state["url"]
                        headers={} if mode=="trusted-local-read" else {"X-API-Key":token} if mode=="api-key" else {"Authorization":"Bearer "+token}
                        asyncio.run(verify(transport,headers,url))
                    finally:ctl.stop(db)
