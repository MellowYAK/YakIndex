"""YakIndex CLI over the canonical service."""
import argparse
import json
from pathlib import Path
from .service import Service
from .storage import default_db
from . import graph

def main():
    parser=argparse.ArgumentParser(prog="yakindex")
    parser.add_argument("--db",type=Path,default=default_db())
    subs=parser.add_subparsers(dest="command",required=True)
    init=subs.add_parser("init")
    init.add_argument("root",type=Path)
    init.add_argument("--name")
    init.add_argument("--project-id")
    subs.add_parser("projects")
    subs.add_parser("doctor")
    serve=subs.add_parser("serve");serve.add_argument("--port",type=int,default=8765)
    for cmd in ("index","status","files","graph","search","impact","watch","export"):
        sub=subs.add_parser(cmd)
        sub.add_argument("root_id")
        if cmd=="search":sub.add_argument("query")
        if cmd=="impact":sub.add_argument("node_id")
        if cmd=="watch":sub.add_argument("--interval",type=float,default=2)
    args=parser.parse_args()
    if args.command=="init" and args.db.resolve().is_relative_to(args.root.resolve()):
        parser.error("Database must be outside source root")
    if args.command=="watch":
        from .watch import watch
        try:watch(args.db,args.root_id,args.interval,on_result=lambda r:print(json.dumps(r),flush=True))
        except KeyboardInterrupt:pass
        return
    if args.command=="serve":
        from .launcher import serve
        serve(args.db,args.port);return
    if args.command=="doctor":
        import importlib.metadata as md,sys
        from . import __version__
        from .storage import connect
        c=connect(args.db)
        try: print(json.dumps({"version":__version__,"python":sys.version,"schema":c.execute("PRAGMA user_version").fetchone()[0],"integrity":c.execute("PRAGMA integrity_check").fetchone()[0],"graphify":md.version("graphifyy"),"mcp":md.version("mcp"),"ui_bundled":(Path(__file__).parent/"web_static"/"index.html").is_file()},indent=2))
        finally:c.close()
        return
    if args.command=="export":
        from .access import Access
        print(json.dumps(Access(args.db,[args.root_id]).call("export",args.root_id),ensure_ascii=True,indent=2));return
    svc=Service(args.db)
    try:
        if args.command=="init": result=svc.register(args.root,args.name,args.project_id)
        elif args.command=="projects": result=svc.roots()
        elif args.command=="index": result=svc.index(args.root_id)
        elif args.command=="status": result={**svc.status(args.root_id),"graph":graph.status(svc.conn,args.root_id)}
        elif args.command=="graph":
            result={**graph.status(svc.conn,args.root_id),"nodes":[json.loads(r[0]) for r in svc.conn.execute("SELECT data FROM graph_node WHERE root_id=? ORDER BY id",(args.root_id,))],"edges":[json.loads(r[0]) for r in svc.conn.execute("SELECT data FROM graph_edge WHERE root_id=? ORDER BY ordinal",(args.root_id,))]}
        elif args.command=="search":result=graph.search(svc.conn,args.root_id,args.query)
        elif args.command=="impact":result=graph.impact(svc.conn,args.root_id,args.node_id)
        else: result=svc.assets(args.root_id)
        print(json.dumps(result,ensure_ascii=True,indent=2))
    finally:
        svc.close()
if __name__=="__main__":main()
