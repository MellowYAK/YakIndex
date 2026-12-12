"""Actual local HTTP acceptance; child servers are stopped even on failure."""
import asyncio,os,sys,time,subprocess,secrets,socket
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import httpx2

RID=os.environ.get("YAKINDEX_TEST_ROOT","")
def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0));return s.getsockname()[1]
def request(url,token=None,origin=None):
    h={}
    if token:h["Authorization"]="Bearer "+token
    if origin:h["Origin"]=origin
    try:
        with urlopen(Request(url,headers=h),timeout=2) as r:return r.status
    except HTTPError as e:return e.code
async def mcp_check(port,token):
    async with httpx2.AsyncClient(headers={"Authorization":"Bearer "+token},trust_env=False) as hc:
        async with streamable_http_client(f"http://127.0.0.1:{port}/mcp",http_client=hc) as streams:
            async with ClientSession(streams[0],streams[1]) as s:
                await s.initialize()
                result=await s.call_tool("yakindex_project_status",{"root_id":RID})
                print("HTTP_MCP",getattr(result,"structured_content",None) or result.content[0].text)
                assert not result.is_error
                data=result.structured_content or __import__("json").loads(result.content[0].text)
                assert data["status"]=="ok"
def start(module,port,args,token,envkey):
    env=dict(os.environ);env[envkey]=token
    return subprocess.Popen([sys.executable,"-m",module,"--port",str(port),*args],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
def wait(port,p):
    for _ in range(100):
        if p.poll() is not None:raise RuntimeError(p.stderr.read().decode(errors="replace"))
        try:
            with socket.create_connection(("127.0.0.1",port),timeout=.1):return
        except OSError:time.sleep(.1)
    raise RuntimeError("Server not ready")
def main():
    token=secrets.token_urlsafe(36);a=free();b=free()
    p=start("yakindex.api",a,[],token,"YAKINDEX_API_TOKEN")
    q=start("yakindex.mcp_server",b,["--root",RID,"--transport","streamable-http"],token,"YAKINDEX_MCP_TOKEN")
    try:
        wait(a,p);wait(b,q)
        url=f"http://127.0.0.1:{a}/api/v1/health"
        assert request(url)==401
        assert request(url,token,"http://evil.invalid")==403
        assert request(url,token)==200
        assert request(f"http://127.0.0.1:{b}/mcp")==403
        asyncio.run(mcp_check(b,token))
        print("HTTP_AUTH_PASS local API and MCP")
    finally:
        for proc in (p,q):
            proc.terminate()
            try:proc.wait(5)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
if __name__=="__main__":main()
