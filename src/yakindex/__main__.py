"""YakIndex CLI over the canonical service."""
import argparse
import json
from pathlib import Path
from .service import Service
from .storage import default_db

def main():
    parser=argparse.ArgumentParser(prog="yakindex")
    parser.add_argument("--db",type=Path,default=default_db())
    subs=parser.add_subparsers(dest="command",required=True)
    init=subs.add_parser("init")
    init.add_argument("root",type=Path)
    init.add_argument("--name")
    init.add_argument("--project-id")
    subs.add_parser("projects")
    for cmd in ("index","status","files"):
        sub=subs.add_parser(cmd)
        sub.add_argument("root_id")
    args=parser.parse_args()
    if args.command=="init" and args.db.resolve().is_relative_to(args.root.resolve()):
        parser.error("Database must be outside source root")
    svc=Service(args.db)
    try:
        if args.command=="init": result=svc.register(args.root,args.name,args.project_id)
        elif args.command=="projects": result=svc.roots()
        elif args.command=="index": result=svc.index(args.root_id)
        elif args.command=="status": result=svc.status(args.root_id)
        else: result=svc.assets(args.root_id)
        print(json.dumps(result,ensure_ascii=True,indent=2))
    finally:
        svc.close()
if __name__=="__main__":
    main()
