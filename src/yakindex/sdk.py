"""Versioned loopback owner API client for an explicitly authorized consumer."""
import json
import urllib.request
from urllib.parse import urlsplit
class Client:
    def __init__(self,url,token):
        u=urlsplit(url)
        if u.scheme!="http" or u.hostname not in {"127.0.0.1","localhost"} or u.username or u.password or u.path not in {"","/"}:raise ValueError("Only explicit loopback owner API")
        self.url=url.rstrip("/");self.token=token
    def call(self,operation,root_id=None,**args):
        if not operation.isidentifier():raise ValueError("Invalid operation")
        payload=json.dumps({"root_id":root_id,"args":args}).encode()
        req=urllib.request.Request(self.url+"/api/v1/call/"+operation,data=payload,headers={"Authorization":"Bearer "+self.token,"Content-Type":"application/json"})
        with urllib.request.urlopen(req,timeout=120) as r:result=json.load(r)
        if result.get("schema_version")!="1.0":raise ValueError("Unsupported API schema")
        if result["status"]!="ok":raise ValueError(result["errors"])
        return result
