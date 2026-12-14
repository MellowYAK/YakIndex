import asyncio,json,tempfile,unittest
from pathlib import Path
from urllib.parse import urlencode,urlsplit,parse_qs
from yakindex.oauth import OAuth,pkce,Store,origin

class OAuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=Path(self.tmp.name)/"index.sqlite3"
        self.config={"port":2000,"token":"x"*48,"roots":["one"],"role":"read","public_origin":"https://mcp.example.test"}
        async def downstream(scope,receive,send):
            self.assertEqual(dict(scope["headers"])[b"host"],b"127.0.0.1:2000")
            self.assertNotIn(b"authorization",dict(scope["headers"]))
            await send({"type":"http.response.start","status":200,"headers":[]})
            await send({"type":"http.response.body","body":b"tool result"})
        self.app=OAuth(downstream,self.db,self.config)
    def tearDown(self):self.tmp.cleanup()
    def request(self,path,method="GET",data=None,token=None,host="mcp.example.test",origin_header=None,form=False,peer="127.0.0.1",forwarded=False,basic=None):
        url=urlsplit(path);headers=[(b"host",host.encode())]
        if forwarded:headers.append((b"x-forwarded-for",b"203.0.113.1"))
        if origin_header:headers.append((b"origin",origin_header.encode()))
        if basic:headers.append((b"authorization",("Basic "+basic).encode()))
        if token:headers.append((b"authorization",("Bearer "+token).encode()))
        raw=b""
        if data is not None:
            headers.append((b"content-type",b"application/x-www-form-urlencoded" if form else b"application/json"))
            raw=(urlencode(data) if form else json.dumps(data)).encode()
        out=[]
        async def send(m):out.append(m)
        async def receive():return {"type":"http.request","body":raw,"more_body":False}
        asyncio.run(self.app({"type":"http","method":method,"path":url.path,"query_string":url.query.encode(),"headers":headers,"client":(peer,12345)},receive,send))
        return out[0]["status"],dict(out[0]["headers"]),out[1]["body"]
    def test_discovery_and_pairing(self):
        code,h,_=self.request("/mcp");self.assertEqual(code,401);self.assertIn(b"resource_metadata",h[b"www-authenticate"])
        for path in ["/.well-known/oauth-protected-resource","/.well-known/oauth-protected-resource/mcp","/.well-known/oauth-authorization-server"]:
            self.assertEqual(self.request(path)[0],200)
        self.assertEqual(self.request("/.well-known/openid-configuration")[0],404)
        self.assertEqual(self.request("/mcp",host="attacker.test",token=self.config["token"])[0],403)
        self.assertEqual(self.request("/mcp",origin_header="https://attacker.test",token=self.config["token"])[0],403)
        self.assertEqual(self.request("/mcp",token=self.config["token"])[0],200)
        redirect="https://client.example.test/callback"
        status,_,body=self.request("/register","POST",{"redirect_uris":[redirect],"client_name":"Example client"})
        self.assertEqual(status,201);cid=json.loads(body)["client_id"]
        verifier="a"*64
        q={"client_id":cid,"redirect_uri":redirect,"response_type":"code","code_challenge_method":"S256","code_challenge":pkce(verifier),"state":"test-state","resource":self.app.resource}
        self.assertEqual(self.request("/authorize?"+urlencode({**q,"redirect_uri":"https://evil.test"}))[0],400)
        self.assertEqual(self.request("/authorize?"+urlencode({**q,"code_challenge_method":"plain"}))[0],400)
        status,h,_=self.request("/authorize?"+urlencode(q));self.assertEqual(status,303);pending=h[b"location"].decode()
        self.assertEqual(self.request(pending)[0],200)
        rows=self.app.store.pending();self.assertEqual(len(rows),1)
        self.assertEqual(self.request("/mcp",token=rows[0]["pairing"])[0],401)
        self.assertEqual(self.request("/oauth-approve","POST",{"code":rows[0]["pairing"]})[0],404)
        self.app.store.decide(rows[0]["pairing"],True)
        status,h,_=self.request(pending);self.assertEqual(status,303)
        loc=urlsplit(h[b"location"].decode());params=parse_qs(loc.query);self.assertEqual(params["state"],["test-state"])
        self.assertEqual(self.request(pending)[0],400)
        grant={"grant_type":"authorization_code","client_id":cid,"redirect_uri":redirect,"code":params["code"][0],"code_verifier":verifier,"resource":self.app.resource}
        self.assertEqual(self.request("/token","POST",{**grant,"code_verifier":"b"*64},form=True)[0],400)
        self.assertEqual(self.request("/token","POST",{**grant,"resource":"https://wrong.test/mcp"},form=True)[0],400)
        status,_,body=self.request("/token","POST",grant,form=True);self.assertEqual(status,200);tokens=json.loads(body)
        self.assertEqual(self.request("/token","POST",grant,form=True)[0],400)
        self.assertEqual(self.request("/mcp",token=tokens["access_token"])[0],200)
        refresh={"grant_type":"refresh_token","client_id":cid,"refresh_token":tokens["refresh_token"]}
        status,_,body=self.request("/token","POST",refresh,form=True);self.assertEqual(status,200);new=json.loads(body)
        self.assertEqual(self.request("/token","POST",refresh,form=True)[0],400)
        self.assertEqual(self.request("/mcp",token=tokens["access_token"])[0],401)
        self.assertEqual(self.request("/mcp",token=new["access_token"])[0],200)
        self.app.store.revoke_all()
        self.assertEqual(self.request("/mcp",token=new["access_token"])[0],401)
    def test_config_and_denial(self):
        for invalid in ["http://example.test","https://example.test/path","https://u:p@example.test","https://example.test?x=y"]:
            with self.assertRaises(ValueError):origin(invalid)
        with self.app.store.tx() as c:self.app.store.put(c,"access",__import__("hashlib").sha256(b"test").hexdigest(),{},60)
        self.assertTrue(self.app.store.valid("test"))
        self.assertFalse(Store(self.db,{**self.config,"role":"write"}).valid("test"))
        self.assertEqual(self.request("/register","POST",{"redirect_uris":["javascript:alert(1)"]})[0],400)
        redirect="https://client.example.test/callback"
        _,_,body=self.request("/register","POST",{"redirect_uris":[redirect]})
        cid=json.loads(body)["client_id"]
        _,h,_=self.request("/authorize?"+urlencode({"client_id":cid,"redirect_uri":redirect,"response_type":"code","code_challenge_method":"S256","code_challenge":pkce("a"*64),"state":"denial"}))
        pending=h[b"location"].decode()
        self.app.store.decide(self.app.store.pending()[0]["pairing"],False)
        status,h,_=self.request(pending);self.assertEqual(status,303)
        self.assertEqual(parse_qs(urlsplit(h[b"location"].decode()).query),{"error":["access_denied"],"state":["denial"],"iss":[self.app.issuer]})

    def test_trusted_local_is_explicit_and_read_only(self):
        self.config={**self.config,"public_origin":"","trusted_local":True}
        self.app=OAuth(self.app.app,self.db,self.config)
        self.assertEqual(self.request("/mcp",host="127.0.0.1:2000")[0],200)
        self.assertEqual(self.request("/mcp",host="127.0.0.1:2000",token="wrong")[0],401)
        self.assertEqual(self.request("/mcp",host="evil.test")[0],403)
        self.assertEqual(self.request("/mcp",host="127.0.0.1:2000",peer="192.0.2.1")[0],401)
        self.assertEqual(self.request("/mcp",host="127.0.0.1:2000",forwarded=True)[0],401)
        self.app=OAuth(self.app.app,self.db,{**self.config,"role":"write"})
        self.assertEqual(self.request("/mcp",host="127.0.0.1:2000")[0],401)
        self.app=OAuth(self.app.app,self.db,{**self.config,"public_origin":"https://mcp.example.test"})
        self.assertEqual(self.request("/mcp",host="127.0.0.1:2000")[0],401)

    def test_registration_methods_and_metadata_document(self):
        from unittest.mock import patch
        from yakindex.client_metadata import target,public_addresses
        for invalid in ["http://example.test/a","https://user@example.test/a","https://example.test:444/a","https://example.test","https://example.test/a#b"]:
            with self.assertRaises(ValueError):target(invalid)
        with patch("socket.getaddrinfo",return_value=[(2,1,6,"",("127.0.0.1",443))]):
            with self.assertRaises(ValueError):public_addresses("example.test")
        redirect="https://client.example.test/callback"
        for method in ("client_secret_post","client_secret_basic"):
            with self.subTest(method=method):
                status,_,body=self.request("/register","POST",{"redirect_uris":[redirect],"token_endpoint_auth_method":method})
                self.assertEqual(status,201);client=json.loads(body)
                with self.app.store.tx() as c:
                    saved=self.app.store.get(c,"client",client["client_id"])
                    self.assertNotIn("client_secret",saved);self.assertIn("secret_hash",saved)
                q={"client_id":client["client_id"],"redirect_uri":redirect,"response_type":"code","code_challenge_method":"S256","code_challenge":pkce("a"*64)}
                _,h,_=self.request("/authorize?"+urlencode(q));pending=h[b"location"].decode()
                self.app.store.decide(self.app.store.pending()[0]["pairing"],True)
                _,h,_=self.request(pending);code=parse_qs(urlsplit(h[b"location"].decode()).query)["code"][0]
                grant={"grant_type":"authorization_code","client_id":client["client_id"],"redirect_uri":redirect,"code":code,"code_verifier":"a"*64}
                self.assertEqual(self.request("/token","POST",grant,form=True)[0],401)
                if method=="client_secret_post":
                    status,_,_=self.request("/token","POST",{**grant,"client_secret":client["client_secret"]},form=True)
                else:
                    import base64
                    status,_,_=self.request("/token","POST",grant,form=True,basic=base64.b64encode((client["client_id"]+":"+client["client_secret"]).encode()).decode())
                self.assertEqual(status,200)
        cid="https://client.example.test/metadata.json"
        metadata={"client_id":cid,"client_name":"Metadata client","redirect_uris":[redirect]}
        q={"client_id":cid,"redirect_uri":redirect,"response_type":"code","code_challenge_method":"S256","code_challenge":pkce("a"*64)}
        with patch("yakindex.client_metadata.fetch",return_value=metadata) as fetch:
            status,_,_=self.request("/authorize?"+urlencode(q));self.assertEqual(status,303);fetch.assert_called_once_with(cid)
            self.assertEqual(self.request("/authorize?"+urlencode({**q,"redirect_uri":"https://evil.test"}))[0],400)
            fetch.assert_called_once_with(cid)

    def test_live_snapshot_duplicate_expiry_and_decision(self):
        redirect="https://client.example.test/callback"
        _,_,body=self.request("/register","POST",{"redirect_uris":[redirect],"client_name":"Fixture"})
        cid=json.loads(body)["client_id"]
        q={"client_id":cid,"redirect_uri":redirect,"response_type":"code","code_challenge_method":"S256","code_challenge":pkce("a"*64),"state":"same"}
        self.assertEqual(self.app.store.snapshot(),{"pending":[],"recent":[]})
        _,h,_=self.request("/authorize?"+urlencode(q));pending=h[b"location"]
        row=self.app.store.pending()[0]
        _,h,_=self.request("/authorize?"+urlencode(q));self.assertEqual(h[b"location"],pending)
        self.assertEqual(self.app.store.pending(),[row])
        self.request("/authorize?"+urlencode({**q,"state":"other"}))
        self.assertEqual(len(self.app.store.pending()),2)
        with self.app.store.tx() as c:
            c.execute("UPDATE oauth SET expiry=0 WHERE kind='pending' AND id!=?",(parse_qs(urlsplit(pending.decode()).query)["request"][0],))
        self.assertEqual(self.app.store.pending(),[row])
        receipt=self.app.store.decide(row["pairing"].lower(),True)
        self.assertEqual(receipt["request_id"],row["request_id"])
        self.assertEqual(receipt["state"],"approved")
        self.assertEqual(self.app.store.pending(),[])
        with self.assertRaises(ValueError):self.app.store.decide(row["pairing"],True)
        self.assertEqual(self.request(pending.decode())[0],303)
        self.assertEqual(self.app.store.snapshot()["recent"][0]["state"],"callback_issued")
        self.assertNotIn("pairing",self.app.store.snapshot()["recent"][0])
        with self.app.store.tx() as c:
            r=self.app.store.get(c,"receipt",row["request_id"]);r["deadline"]=0
            self.app.store.put(c,"receipt",row["request_id"],r,1800)
        self.assertEqual(self.app.store.snapshot()["recent"][0]["state"],"expired")
