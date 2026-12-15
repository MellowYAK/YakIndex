"""Direct MCP OAuth 2.1 authorization with explicit local-owner pairing.

Public clients use authorization code + S256 PKCE. No remote approval endpoint.
The configured HTTPS origin is trusted explicitly, never inferred from headers.
"""
import asyncio, base64, contextlib, hashlib, html, json, re, secrets, sqlite3, time
from pathlib import Path
from .mcp_profiles import endpoint,is_protocol_path
from urllib.parse import urlsplit, urlencode, parse_qs, urlunsplit, unquote_plus

def digest(s): return hashlib.sha256(s.encode()).hexdigest()
def pkce(s): return base64.urlsafe_b64encode(hashlib.sha256(s.encode()).digest()).decode().rstrip("=")
def random(): return secrets.token_urlsafe(32)
def origin(value):
    if not value: return ""
    p=urlsplit(value)
    if p.scheme!="https" or not p.hostname or p.username or p.password or p.path not in ("","/") or p.query or p.fragment or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]{1,5})?",p.netloc):
        raise ValueError("Enter an HTTPS origin without a path, query or credentials")
    if p.port is not None and not 1<=p.port<=65535: raise ValueError("Invalid port")
    return "https://"+p.netloc.lower()
def redirect_ok(value):
    if not isinstance(value,str) or len(value)>2048 or any(ord(c)<33 for c in value) or "\\" in value: return False
    try:
        p=urlsplit(value)
        return bool(p.hostname and not p.username and not p.password and not p.fragment and
                    (p.scheme=="https" or (p.scheme=="http" and p.hostname in {"127.0.0.1","localhost","::1"})))
    except ValueError: return False
METHODS=("none","client_secret_basic","client_secret_post")
def client_record(d,cid=None):
    if not isinstance(d,dict):raise ValueError("Invalid client")
    uris=d.get("redirect_uris",[])
    if not isinstance(uris,list) or not 1<=len(uris)<=8 or not all(redirect_ok(u) and u.isascii() for u in uris):
        raise ValueError("Invalid redirect URI")
    method=d.get("token_endpoint_auth_method","none")
    if method not in METHODS or not isinstance(d.get("client_name",""),str):raise ValueError("Invalid client metadata")
    grants=d.get("grant_types",["authorization_code"])
    if not isinstance(grants,list) or "authorization_code" not in grants or any(x not in ("authorization_code","refresh_token") for x in grants) or d.get("response_types",["code"])!=["code"]:
        raise ValueError("Invalid grant or response type")
    client={"client_id":cid or random(),"client_name":d.get("client_name","Unnamed MCP client")[:120],"redirect_uris":uris,"token_endpoint_auth_method":method,"grant_types":["authorization_code","refresh_token"],"response_types":["code"]}
    response=dict(client)
    if method!="none":
        secret=random();client["secret_hash"]=digest(secret);response["client_secret"]=secret;response["client_secret_expires_at"]=int(time.time())+90*86400
    return client,response

def binding(config):
    return digest(json.dumps({k:config.get(k) for k in ("token","roots","role","port","public_origin","trusted_local","transport_profile","auth_mode")},sort_keys=True))
def store_path(db): return Path(db).with_name(Path(db).name+".oauth.sqlite3")

class Store:
    def __init__(self,db,config,initialize=True):
        self.path=store_path(db);self.binding=binding(config)
        if not initialize:return
        self.path.parent.mkdir(parents=True,exist_ok=True)
        if not self.path.exists():
            import os
            try:
                fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
            except FileExistsError: pass
        with self.tx(): pass
    @contextlib.contextmanager
    def tx(self):
        c=sqlite3.connect(self.path,timeout=10)
        try:
            c.execute("BEGIN IMMEDIATE")
            c.execute("CREATE TABLE IF NOT EXISTS oauth(kind TEXT, id TEXT, binding TEXT, expiry INTEGER, data TEXT, PRIMARY KEY(kind,id))")
            c.execute("DELETE FROM oauth WHERE expiry<=? OR binding!=?",(int(time.time()),self.binding))
            yield c
            c.commit()
        except BaseException:
            c.rollback();raise
        finally:c.close()
    def get(self,c,kind,key):
        row=c.execute("SELECT data FROM oauth WHERE kind=? AND id=?",(kind,key)).fetchone()
        return json.loads(row[0]) if row else None
    def put(self,c,kind,key,data,ttl):
        cap={"client":256,"pending":64,"code":128,"access":512,"refresh":512,"receipt":512}[kind]
        if not self.get(c,kind,key) and c.execute("SELECT count(*) FROM oauth WHERE kind=?",(kind,)).fetchone()[0]>=cap:
            raise ValueError("OAuth capacity reached; retry later")
        c.execute("INSERT OR REPLACE INTO oauth VALUES(?,?,?,?,?)",(kind,key,self.binding,int(time.time())+ttl,json.dumps(data)))
    def delete(self,c,kind,key):c.execute("DELETE FROM oauth WHERE kind=? AND id=?",(kind,key))
    def snapshot(self):
        """Owner-local observation only; no token, verifier or request URL is returned."""
        now=int(time.time());pending=[];recent=[]
        if not self.path.exists():return {"pending":pending,"recent":recent}
        with contextlib.closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as c:
            for kind,key,expiry,raw in c.execute("SELECT kind,id,expiry,data FROM oauth WHERE binding=? AND expiry>? AND kind IN ('pending','receipt') ORDER BY expiry DESC",(self.binding,now)):
                d=json.loads(raw)
                if kind=="pending" and not d.get("decision"):
                    pending.append({"request_id":digest(key),"client_name":d["client_name"],"redirect_uri":d["redirect_uri"],"pairing":d["pairing"],"expires_at":expiry,"scope":"mcp"})
                elif kind=="receipt":
                    if d["state"] in ("approved","callback_issued") and d["deadline"]<=now:d["state"]="expired"
                    recent.append(d)
        return {"pending":pending,"recent":recent}
    def pending(self):return self.snapshot()["pending"]
    def receipt(self,c,d,state,ttl=120):
        rid=d.get("receipt_id")
        if not rid:return None
        now=int(time.time())
        r={"request_id":rid,"client_name":d["client_name"],"state":state,"updated_at":now,"deadline":now+ttl}
        # Bounded local status history; never store codes or tokens here.
        if not self.get(c,"receipt",rid):
            c.execute("DELETE FROM oauth WHERE kind='receipt' AND id IN (SELECT id FROM oauth WHERE kind='receipt' ORDER BY expiry LIMIT MAX(0,(SELECT count(*) FROM oauth WHERE kind='receipt')-511))")
        self.put(c,"receipt",rid,r,1800)
        return r
    def decide(self,code,approve):
        code=code.strip().upper()
        if not re.fullmatch(r"[0-9A-F]{12}",code):raise ValueError("Invalid pairing code")
        with self.tx() as c:
            for key,raw in c.execute("SELECT id,data FROM oauth WHERE kind='pending'").fetchall():
                d=json.loads(raw)
                if secrets.compare_digest(d["pairing"],code) and not d.get("decision"):
                    d["decision"]="approve" if approve else "deny";d["receipt_id"]=digest(key)
                    self.put(c,"pending",key,d,120)
                    return self.receipt(c,d,"approved" if approve else "denied")
            raise ValueError("Unknown, expired or already decided pairing code")
    def register(self,metadata,ttl=90*86400):
        client,response=client_record(metadata)
        with self.tx() as c:self.put(c,"client",client["client_id"],client,ttl)
        return response
    def revoke_all(self):
        with self.tx() as c:c.execute("DELETE FROM oauth")
    def valid(self,token):
        if not token or len(token)>256:return False
        with self.tx() as c:return self.get(c,"access",digest(token)) is not None

class OAuth:
    def __init__(self,app,db,config):
        self.app=app;self.db=db;self.config=config;self.port=config["port"];self.store=Store(db,config)
        self.local=f"http://127.0.0.1:{self.port}"
        self.issuer=origin(config.get("public_origin","")) or self.local
        self.resource=self.issuer+endpoint(config)
        self.mode=config.get("auth_mode","secure")
        if self.mode not in {"secure","bearer-only","api-key"}:raise ValueError("Unknown authentication mode")
        self.metadata_slots=asyncio.Semaphore(4)
        self.metadata=self.issuer+"/.well-known/oauth-protected-resource"+endpoint(config)
        self.hosts={f"127.0.0.1:{self.port}",f"localhost:{self.port}",urlsplit(self.issuer).netloc}
        self.origins={self.local,f"http://localhost:{self.port}",self.issuer}
        self.trusted_local=bool(config.get("trusted_local") and config["role"]=="read" and not config.get("public_origin"))
    async def __call__(self,scope,receive,send):
        if scope["type"]!="http":return await self.app(scope,receive,send)
        h=dict(scope["headers"]);path=scope["path"];method=scope["method"]
        async def reply(status,data,headers=(),ctype="application/json"):
            body=json.dumps(data).encode() if ctype=="application/json" else data.encode()
            await send({"type":"http.response.start","status":status,"headers":[(b"content-type",ctype.encode()),(b"cache-control",b"no-store"),(b"referrer-policy",b"no-referrer"),(b"x-content-type-options",b"nosniff"),*headers]})
            await send({"type":"http.response.body","body":body})
        async def move(url):await reply(303,"",[(b"location",url.encode("ascii"))],"text/plain")
        async def error(name,status=400):await reply(status,{"error":name})
        async def body():
            data=b""
            while True:
                m=await receive()
                if m["type"]!="http.request":raise ValueError("Disconnected")
                data+=m.get("body",b"")
                if len(data)>16384:raise ValueError("Request too large")
                if not m.get("more_body"):return data
        def fields(raw):
            p=parse_qs(raw,keep_blank_values=True,max_num_fields=32)
            if any(len(v)!=1 for v in p.values()):raise ValueError("Duplicate parameter")
            return {k:v[0] for k,v in p.items()}
        def callback(d,params):
            params["iss"]=self.issuer
            if d.get("state") is not None:params["state"]=d["state"]
            p=urlsplit(d["redirect_uri"]);query=p.query+("&" if p.query else "")+urlencode(params)
            return urlunsplit((p.scheme,p.netloc,p.path,query,""))
        if h.get(b"host",b"").decode("ascii","ignore").lower() not in self.hosts or (h.get(b"origin") and h[b"origin"].decode("ascii","ignore") not in self.origins):
            return await error("forbidden",403)
        if self.mode!="secure" and not is_protocol_path(self.config,path):return await error("not_found",404)
        if path in {"/.well-known/oauth-protected-resource","/.well-known/oauth-protected-resource"+endpoint(self.config)} and method=="GET":
            return await reply(200,{"resource":self.resource,"authorization_servers":[self.issuer],"bearer_methods_supported":["header"],"scopes_supported":["mcp"]})
        if path=="/.well-known/oauth-authorization-server" and method=="GET":
            return await reply(200,{"issuer":self.issuer,"authorization_endpoint":self.issuer+"/authorize","token_endpoint":self.issuer+"/token","registration_endpoint":self.issuer+"/register","response_types_supported":["code"],"grant_types_supported":["authorization_code","refresh_token"],"token_endpoint_auth_methods_supported":list(METHODS),"client_id_metadata_document_supported":True,"authorization_response_iss_parameter_supported":True,"code_challenge_methods_supported":["S256"],"scopes_supported":["mcp"]})
        if path=="/.well-known/openid-configuration":return await error("not_found",404)
        try:
            if path=="/register" and method=="POST":
                return await reply(201,self.store.register(json.loads(await body())))
            if path=="/authorize" and method=="GET":
                q=fields(scope.get("query_string",b"").decode())
                if "request" in q:
                    if len(q)!=1:return await error("invalid_request")
                    with self.store.tx() as c:
                        d=self.store.get(c,"pending",q["request"])
                        if not d:return await error("expired_request")
                        decision=d.get("decision")
                        if decision:
                            self.store.delete(c,"pending",q["request"])
                            if decision=="approve":
                                code=random();self.store.put(c,"code",digest(code),d,120)
                                self.store.receipt(c,d,"callback_issued")
                                url=callback(d,{"code":code})
                            else:
                                self.store.receipt(c,d,"denied_callback")
                                url=callback(d,{"error":"access_denied"})
                        else:url=None
                    if url:return await move(url)
                    from .preferences import language,translate
                    lang=language(self.db);direction="rtl" if lang=="he" else "ltr"
                    tr=lambda key:html.escape(translate(self.db,key))
                    page='<html lang="'+lang+'" dir="'+direction+'"><head><meta charset="utf-8"><meta http-equiv="refresh" content="3"><title>'+tr("oauthPageTitle")+'</title></head><body><h1>'+tr("oauthPageHeading")+'</h1><p>'+tr("oauthPageClient")+html.escape(d["client_name"])+'</p><p>'+tr("oauthPageInstructions")+'</p><h2 dir="ltr">'+html.escape(d["pairing"])+'</h2><p>'+tr("oauthPageKeep")+'</p></body></html>'
                    return await reply(200,page,[(b"content-security-policy",b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'")],"text/html; charset=utf-8")
                cid=q.get("client_id","")
                if cid.startswith("https://"):
                    with self.store.tx() as c:cached=self.store.get(c,"client",cid)
                    if not cached or cached.get("metadata_until",0)<=time.time():
                        from .client_metadata import fetch
                        if self.metadata_slots.locked():return await error("temporarily_unavailable",503)
                        try:
                            async with self.metadata_slots:
                                metadata=await asyncio.to_thread(fetch,cid)
                            if metadata.get("token_endpoint_auth_method","none")!="none":return await error("invalid_client")
                            client,_=client_record(metadata,cid);client["metadata_until"]=int(time.time())+3600
                            with self.store.tx() as c:self.store.put(c,"client",cid,client,90*86400)
                        except (OSError,ValueError,TypeError,KeyError):return await error("invalid_client")
                with self.store.tx() as c:
                    client=self.store.get(c,"client",cid)
                    if not client or q.get("redirect_uri") not in client["redirect_uris"]:return await error("invalid_client_or_redirect")
                    if q.get("response_type")!="code" or q.get("code_challenge_method")!="S256" or not re.fullmatch(r"[A-Za-z0-9_-]{43}",q.get("code_challenge","")) or q.get("scope","mcp")!="mcp" or q.get("resource",self.resource)!=self.resource:
                        return await error("invalid_request")
                    d={"client_id":client["client_id"],"client_name":client["client_name"],"redirect_uri":q["redirect_uri"],"challenge":q["code_challenge"],"state":q.get("state"),"resource":self.resource}
                    # Repeated identical authorization requests reuse the pending transaction,
                    # never extend its deadline or create an additional consent.
                    keys=("client_id","redirect_uri","challenge","state","resource")
                    rows=[(key,json.loads(raw)) for key,raw in c.execute("SELECT id,data FROM oauth WHERE kind='pending'")]
                    rid=next((key for key,old in rows if all(old.get(k)==d.get(k) for k in keys)),None)
                    if rid is None:
                        rid=random();d["receipt_id"]=digest(rid)
                        used={old["pairing"] for _,old in rows}
                        d["pairing"]=secrets.token_hex(6).upper()
                        while d["pairing"] in used:d["pairing"]=secrets.token_hex(6).upper()
                        self.store.put(c,"pending",rid,d,600)
                return await move(self.issuer+"/authorize?"+urlencode({"request":rid}))
            if path=="/token" and method=="POST":
                if not h.get(b"content-type",b"").startswith(b"application/x-www-form-urlencoded"):return await error("invalid_request")
                q=fields((await body()).decode());grant=q.get("grant_type");cid=q.get("client_id","")
                auth=h.get(b"authorization",b"");secret=q.get("client_secret","")
                method="client_secret_post" if "client_secret" in q else "none"
                if auth:
                    if not auth.startswith(b"Basic ") or "client_secret" in q:return await error("invalid_client",401)
                    raw=base64.b64decode(auth[6:],validate=True).decode("utf-8")
                    name,sep,value=raw.partition(":")
                    if not sep or (cid and cid!=unquote_plus(name)):return await error("invalid_client",401)
                    cid=unquote_plus(name);secret=unquote_plus(value);method="client_secret_basic"
                with self.store.tx() as c:
                    client=self.store.get(c,"client",cid)
                    if not client or client["token_endpoint_auth_method"]!=method or (method!="none" and not secrets.compare_digest(digest(secret),client.get("secret_hash",""))):return await error("invalid_client",401)
                    if q.get("resource",self.resource)!=self.resource or q.get("scope","mcp")!="mcp":return await error("invalid_target")
                    if grant=="authorization_code":
                        key=digest(q.get("code",""));d=self.store.get(c,"code",key);v=q.get("code_verifier","")
                        if not d or d["client_id"]!=cid or d["redirect_uri"]!=q.get("redirect_uri") or not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}",v) or not secrets.compare_digest(pkce(v),d["challenge"]):return await error("invalid_grant")
                        self.store.delete(c,"code",key)
                        self.store.receipt(c,d,"token_exchanged",3600)
                    elif grant=="refresh_token":
                        key=digest(q.get("refresh_token",""));d=self.store.get(c,"refresh",key)
                        if not d or d["client_id"]!=cid:return await error("invalid_grant")
                        self.store.delete(c,"refresh",key)
                        self.store.delete(c,"access",d["access"])
                    else:return await error("unsupported_grant_type")
                    access=random();refresh=random();a=digest(access)
                    self.store.put(c,"access",a,{"client_id":cid},3600)
                    self.store.put(c,"refresh",digest(refresh),{"client_id":cid,"access":a,**({"receipt_id":d["receipt_id"],"client_name":d["client_name"]} if d.get("receipt_id") else {})},30*86400)
                    if grant=="refresh_token":self.store.receipt(c,d,"token_refreshed",3600)
                return await reply(200,{"access_token":access,"token_type":"Bearer","expires_in":3600,"refresh_token":refresh,"scope":"mcp"})
        except (ValueError,TypeError,KeyError,UnicodeError):return await error("invalid_request")
        if not is_protocol_path(self.config,path):return await error("not_found",404)
        auth=h.get(b"authorization",b"")
        supplied=auth[7:].decode("ascii") if auth.startswith(b"Bearer ") and auth.isascii() else ""
        # Explicit owner opt-in only. A local reverse proxy can forward this access;
        # it must authenticate its own clients. Never enable on a public origin.
        local_trust=self.trusted_local and not auth and b"x-api-key" not in h and h.get(b"host",b"") in {f"127.0.0.1:{self.port}".encode(),f"localhost:{self.port}".encode()} and (scope.get("client") or ("",0))[0] in {"127.0.0.1","::1"} and not any(k in h for k in (b"forwarded",b"x-forwarded-for",b"x-forwarded-host",b"x-forwarded-proto"))
        api_key=h.get(b"x-api-key",b"")
        key_ok=self.mode=="api-key" and not auth and secrets.compare_digest(api_key,self.config["token"].encode())
        if not (local_trust or key_ok or secrets.compare_digest(supplied,self.config["token"]) or (self.mode=="secure" and self.store.valid(supplied))):
            challenge='Bearer resource_metadata="'+self.metadata+'", scope="mcp"' if self.mode=='secure' else 'Bearer'
            if auth or api_key:challenge+=(', ' if self.mode=="secure" else ' ')+'error="invalid_token"'
            return await reply(401,{"error":"invalid_token" if auth or api_key else "authorization_required"},[(b"www-authenticate",challenge.encode())])
        # The SDK sees only the already validated local authority. Do not pass
        # OAuth credentials or untrusted forwarded headers into the tool server.
        scope=dict(scope)
        scope["headers"]=[(k,v) for k,v in scope["headers"] if k not in {b"host",b"origin",b"authorization",b"x-api-key",b"forwarded",b"x-forwarded-host",b"x-forwarded-proto"}]+[(b"host",f"127.0.0.1:{self.port}".encode())]
        return await self.app(scope,receive,send)
