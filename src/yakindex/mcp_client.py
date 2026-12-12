"""Reference local MCP client: exact SDK transport, no internal model."""
import argparse,asyncio,json,os,sys
from pathlib import Path
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
async def run(a):
    params=StdioServerParameters(command=sys.executable,args=["-m","yakindex.mcp_server","--db",str(a.db),"--root",a.root,"--role",a.role],env=dict(os.environ))
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write) as session:
            await session.initialize()
            if a.tool=="list":
                print(json.dumps([t.name for t in (await session.list_tools()).tools]));return
            args=json.loads(Path(a.args_file).read_text(encoding="utf-8") if a.args_file else a.args)
            result=await session.call_tool(a.tool,args)
            if result.is_error:raise RuntimeError(str(result))
            data=result.structured_content
            if data is None:
                data=json.loads(result.content[0].text)
            print(json.dumps(data,ensure_ascii=True,indent=2))
def main():
    p=argparse.ArgumentParser();p.add_argument("--db",type=Path,required=True);p.add_argument("--root",required=True);p.add_argument("--role",default="read",choices=["read","write","review"]);p.add_argument("tool");p.add_argument("--args",default="{}");p.add_argument("--args-file");a=p.parse_args();asyncio.run(run(a))
if __name__=="__main__":main()
