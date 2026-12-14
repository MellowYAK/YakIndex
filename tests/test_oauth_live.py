"""Actual managed MCP listener and OAuth client exchange (no external network)."""
import json,tempfile,unittest,urllib.request,urllib.error
from pathlib import Path
from urllib.parse import urlencode,urlsplit,parse_qs
from yakindex import mcp_control as ctl,ports
from yakindex.oauth import Store,pkce
from yakindex.service import Service

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

class LiveOAuth(unittest.TestCase):
    def test_managed_listener(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root=Path(td)/"project";root.mkdir()
            db=Path(td)/"state"/"index.sqlite3";svc=Service(db)
            rid=svc.register(root)["id"];svc.close()
            port=ports.free_port();ctl.configure(db,[rid],"read",port)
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
                    return r.status,r.headers,json.loads(raw) if "application/json" in r.headers.get("Content-Type","") else raw
            try:
                self.assertEqual(ctl.start(db)["state"],"ACTIVE")
                status,h,_=request("/mcp");self.assertEqual(status,401);self.assertIn("resource_metadata",h["WWW-Authenticate"])
                status,_,metadata=request("/.well-known/oauth-protected-resource/mcp");self.assertEqual(status,200);self.assertEqual(metadata["resource"],base+"/mcp")
                status,_,metadata=request("/.well-known/oauth-authorization-server");self.assertEqual(status,200)
                redirect="https://client.example.test/callback";status,_,client=request(metadata["registration_endpoint"],{"redirect_uris":[redirect],"client_name":"Live fixture"})
                self.assertEqual(status,201);cid=client["client_id"];verifier="v"*64
                status,h,_=request(metadata["authorization_endpoint"]+"?"+urlencode({"client_id":cid,"redirect_uri":redirect,"response_type":"code","code_challenge_method":"S256","code_challenge":pkce(verifier),"state":"live","resource":base+"/mcp"}))
                self.assertEqual(status,303);pending=h["Location"]
                store=Store(db,config);store.decide(store.pending()[0]["pairing"],True)
                status,h,_=request(pending);self.assertEqual(status,303);code=parse_qs(urlsplit(h["Location"]).query)["code"][0]
                status,_,tokens=request(metadata["token_endpoint"],{"grant_type":"authorization_code","client_id":cid,"redirect_uri":redirect,"code":code,"code_verifier":verifier,"resource":base+"/mcp"},form=True)
                self.assertEqual(status,200);token=tokens["access_token"]
                init={"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"oauth-live","version":"1"}}}
                status,h,data=request("/mcp",init,token=token);self.assertEqual(status,200);self.assertEqual(data["result"]["serverInfo"]["name"],"YakIndex")
                session=h.get("Mcp-Session-Id")
                status,_,_=request("/mcp",{"jsonrpc":"2.0","method":"notifications/initialized"},token=token,session=session);self.assertIn(status,{200,202,204})
                status,_,data=request("/mcp",{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}},token=token,session=session);self.assertEqual(status,200);self.assertIn("yakindex_usage",{t["name"] for t in data["result"]["tools"]})
                store.revoke_all()
                self.assertEqual(request("/mcp",init,token=token)[0],401)
            finally:ctl.stop(db)
