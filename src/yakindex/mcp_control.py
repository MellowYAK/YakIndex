"""Opt-in owner-local MCP listener. Independent from local engine and stdio."""
import argparse,json,os,secrets,subprocess,sys,time,tempfile,urllib.request
from pathlib import Path
from .storage import default_db
from . import __version__
from .runtime_recovery import orphaned,recover
from .mcp_profiles import profile,endpoint,PROFILES

def paths(db):return db.with_name(db.name+'.mcp-config.json'),db.with_name(db.name+'.mcp-run.json')
def load(p):return json.loads(p.read_text(encoding='utf-8')) if p.exists() else None
def private_write(p,data,exclusive=False):
    p.parent.mkdir(parents=True,exist_ok=True)
    if exclusive:
        with os.fdopen(os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w',encoding='utf-8') as f:json.dump(data,f)
        return
    fd,tmp=tempfile.mkstemp(prefix='.mcp-config-',dir=p.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(data,f);f.flush();os.fsync(f.fileno())
        os.replace(tmp,p)
    finally:Path(tmp).unlink(missing_ok=True)
def configure(db,roots,role=None,port=None):
    config,run=paths(db)
    if run.exists() and not recover(run,load(run)):raise ValueError('Stop managed MCP before changing scope')
    old=load(config)
    from .access import DEFAULT_MCP_ROLE
    if role is None:role=old['role'] if old else DEFAULT_MCP_ROLE
    if port is None:port=old['port'] if old else 8766
    if not roots or role not in {'read','write','review'} or not 1024<=port<=65535:raise ValueError('Explicit root scope, role and port required')
    from .service import Service
    svc=Service(db)
    try:
        for rid in roots:svc.root(rid)
    finally:svc.close()
    roots=sorted(set(roots))
    token=old['token'] if old and old['roots']==roots and old['role']==role else secrets.token_urlsafe(48)
    # A scope change always resets explicitly trusted local access.
    trusted=bool(old and old.get('trusted_local') and old['roots']==roots and old['role']==role and role=='read' and not old.get('public_origin'))
    private_write(config,{'roots':roots,'role':role,'port':port,'token':token,'trusted_local':trusted,'transport_profile':profile(old or {}),'auth_mode':(old or {}).get('auth_mode','secure'),**({'public_origin':old['public_origin']} if old and old.get('public_origin') else {})})
    return status(db)
def control(s,action):
    req=urllib.request.Request(f"http://127.0.0.1:{s['port']}/_yakindex/{action}",data=b'{}' if action=='shutdown' else None,headers={'Authorization':'Bearer '+s['control_token']},method='POST' if action=='shutdown' else 'GET')
    with urllib.request.urlopen(req,timeout=2) as r:return json.load(r)
def identity(s):
    try:
        v=control(s,'instance');return v if v.get('instance_id')==s['instance_id'] else None
    except (OSError,ValueError,KeyError):return None
def status(db):
    cp,rp=paths(db);c=load(cp);s=load(rp);i=identity(s) if s else None
    return {'state':'ACTIVE' if i else ('STALE' if orphaned(s) else 'UNREACHABLE') if s else 'STOPPED','configured':bool(c),'version':i.get('version') if i else None,'pid':s['pid'] if s else None,'url':f"http://127.0.0.1:{s['port'] if s else c['port']}{endpoint(c or {})}" if s or c else None,'roots':i['roots'] if i else c['roots'] if c else [],'role':i['role'] if i else c['role'] if c else None,'config_path':str(cp),'public_origin':(c or {}).get('public_origin',''),'public_url':c['public_origin']+endpoint(c) if c and c.get('public_origin') else None,'auth_mode':'trusted-local-read' if c and c.get('trusted_local') else (c or {}).get('auth_mode','secure').replace('secure','oauth-or-bearer'),'transport':'sse' if profile(c or {})=='legacy-sse' else 'streamable-http','transport_profile':profile(c or {}),'stdio':'independent on-demand local clients'}
def serve(db):
    from .lifecycle import Session
    c=load(paths(db)[0])
    if not c:raise ValueError("Configure MCP scope first")
    with Session(db,"managed-mcp",c["port"]) as session:return _serve(db,session)

def _serve(db,session):
    from .mcp_server import build
    from .oauth import OAuth
    from .mcp_profiles import app as protocol_app
    from .access import Access
    import uvicorn,threading
    cp,rp=paths(db);c=load(cp)
    if not c:raise ValueError('Configure MCP scope first')
    s={'pid':os.getpid(),'port':c['port'],'instance_id':os.environ.pop('YAKINDEX_MCP_INSTANCE',None) or secrets.token_hex(16),'control_token':secrets.token_urlsafe(48)}
    private_write(rp,s,True)
    try:
        from .lifecycle import DrainingAccess
        gate=DrainingAccess(Access(db,c['roots'],c['role'],'mcp'));m=build(gate);app=OAuth(protocol_app(m,c),db,c)
        async def wrapped(scope,receive,send):
            if scope['type']=='http' and scope.get('path','').startswith('/_yakindex/'):
                h=dict(scope['headers']);host=h.get(b'host',b'');origin=h.get(b'origin');allowed={f"127.0.0.1:{c['port']}".encode(),f"localhost:{c['port']}".encode()}
                valid=host in allowed and (not origin or origin in {b'http://'+x for x in allowed}) and secrets.compare_digest(h.get(b'authorization',b''),b'Bearer '+s['control_token'].encode())
                code=403;data={'error':'Forbidden'}
                if valid and scope['path']=='/_yakindex/instance' and scope['method']=='GET':code=200;data={'instance_id':s['instance_id'],'version':__version__,'roots':c['roots'],'role':c['role']}
                elif valid and scope['path']=='/_yakindex/shutdown' and scope['method']=='POST':code=200;data={'instance_id':s['instance_id'],'state':'STOPPING'};threading.Thread(target=stop,daemon=True).start()
                await send({'type':'http.response.start','status':code,'headers':[(b'content-type',b'application/json')]});await send({'type':'http.response.body','body':json.dumps(data).encode()});return
            await app(scope,receive,send)
        server=uvicorn.Server(uvicorn.Config(wrapped,host='127.0.0.1',port=c['port'],log_level='warning',access_log=False,proxy_headers=False,timeout_graceful_shutdown=5));
        from .jobs import QueueWorker
        queue=QueueWorker(db,c['roots'] if c['role']!='read' else [])
        def stop():queue.stop.set();gate.drain();queue.close();server.should_exit=True
        with queue:
            session.monitor(stop);server.run()
    finally:
        if load(rp)==s:rp.unlink(missing_ok=True)
def start(db):
    cp,rp=paths(db);c=load(cp);s=load(rp)
    if not c:raise ValueError('Configure MCP scope first')
    if s and not identity(s) and recover(rp,s):s=None
    if s:
        if not identity(s):raise ValueError('Existing MCP state unreachable; inspect, no process killed')
        return status(db)
    from .lifecycle import ensure_open
    ensure_open(db)
    logs=db.parent/'logs';logs.mkdir(parents=True,exist_ok=True);instance=secrets.token_hex(16)
    from .diagnostic_logs import rotate_before_start
    rotate_before_start(logs/'mcp.log')
    with (logs/'mcp.log').open('ab') as log:
        p=subprocess.Popen([sys.executable,'-m','yakindex.mcp_control','serve','--db',str(db)],env=dict(os.environ,YAKINDEX_MCP_INSTANCE=instance),stdin=subprocess.DEVNULL,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),start_new_session=os.name!='nt')
    for _ in range(150):
        if p.poll() is not None:raise ValueError('MCP exited; inspect mcp.log')
        s=load(rp)
        if s and s['instance_id']==instance and identity(s):return status(db)
        time.sleep(.1)
    raise ValueError('MCP readiness not confirmed')
def stop(db):
    _,rp=paths(db);s=load(rp)
    if s and not identity(s) and recover(rp,s):s=None
    if not s:return status(db)
    if not identity(s):raise ValueError('Owned MCP unreachable; no process killed')
    if control(s,'shutdown').get('instance_id')!=s['instance_id']:raise ValueError('MCP identity mismatch')
    from .lifecycle import wait_closed
    wait_closed(s)
    if rp.exists():raise ValueError('MCP shutdown record not cleared')
    return status(db)
def set_auth_mode(db,mode,confirmed=False):
    cp,rp=paths(db);c=load(cp)
    if not c:raise ValueError('Configure MCP scope first')
    if rp.exists() and not recover(rp,load(rp)):raise ValueError('Stop MCP before changing authentication')
    if mode not in {'secure','trusted-local-read','bearer-only','api-key'}:raise ValueError('Unknown authentication mode')
    if mode=='trusted-local-read' and (not confirmed or c['role']!='read' or c.get('public_origin')):
        raise ValueError('Trusted local access requires explicit confirmation, read-only scope and no public origin')
    c['trusted_local']=mode=='trusted-local-read';c['auth_mode']='secure' if c['trusted_local'] else mode;private_write(cp,c)
    return status(db)

def set_transport(db,value):
    cp,rp=paths(db);c=load(cp)
    if not c:raise ValueError('Configure MCP scope first')
    if rp.exists() and not recover(rp,load(rp)):raise ValueError('Stop MCP before changing transport')
    if value not in PROFILES:raise ValueError('Unknown MCP transport profile')
    c['transport_profile']=value;private_write(cp,c);return status(db)

def main():
    p=argparse.ArgumentParser(prog='yakindex-mcp-control');p.add_argument('action',choices=['configure','start','stop','status','serve','oauth-origin','oauth-pending','oauth-status','oauth-approve','oauth-deny','oauth-revoke-all','auth-mode','transport-profile','credential-copy','oauth-register-client']);p.add_argument('--db',type=Path,default=default_db());p.add_argument('--root',action='append',default=[]);p.add_argument('--role',choices=['read','write','review'],default=None);p.add_argument('--port',type=int);p.add_argument('--origin',default='');p.add_argument('--code',default='');p.add_argument('--mode',choices=['secure','trusted-local-read','bearer-only','api-key'],default='secure');p.add_argument('--confirm-local-trust',action='store_true');p.add_argument('--profile',choices=PROFILES,default='streamable');p.add_argument('--client-name',default='MCP client');p.add_argument('--redirect-uri',action='append',default=[]);p.add_argument('--client-auth',choices=['none','client_secret_basic','client_secret_post'],default='none');a=p.parse_args();db=a.db.resolve()
    try:
        if a.action=='serve':serve(db);return
        if a.action=='transport-profile':
            print(json.dumps(set_transport(db,a.profile),ensure_ascii=True));return
        if a.action=='credential-copy':
            c=load(paths(db)[0])
            if not c:raise ValueError('Configure MCP scope first')
            print(json.dumps({'token':c['token']}));return
        if a.action=='auth-mode':
            result=set_auth_mode(db,a.mode,a.confirm_local_trust);print(json.dumps(result,ensure_ascii=True));return
        if a.action.startswith('oauth-'):
            from .oauth import Store,origin
            cp,rp=paths(db);c=load(cp)
            if not c:raise ValueError('Configure MCP scope first')
            if a.action=='oauth-origin':
                if rp.exists() and not recover(rp,load(rp)):raise ValueError('Stop MCP before changing the public origin')
                c['public_origin']=origin(a.origin)
                if c['public_origin']:c['trusted_local']=False
                private_write(cp,c);result=status(db)
            else:
                store=Store(db,c,initialize=a.action not in ('oauth-pending','oauth-status'))
                if a.action=='oauth-register-client':
                    if c.get('auth_mode','secure')!='secure':raise ValueError('Enable OAuth first')
                    result=store.register({'client_name':a.client_name,'redirect_uris':a.redirect_uri,'token_endpoint_auth_method':a.client_auth})
                elif a.action in ('oauth-pending','oauth-status'):
                    import sqlite3,contextlib
                    result={**store.snapshot(),'role':c['role'],'roots':c['roots'],'projects':[]}
                    if result['pending'] and db.exists():
                        with contextlib.closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=2)) as conn:
                            for rid in c['roots']:
                                row=conn.execute("SELECT path FROM root WHERE id=?",(rid,)).fetchone()
                                result['projects'].append(row[0] if row else rid)
                elif a.action=='oauth-revoke-all':store.revoke_all();result={'state':'REVOKED'}
                else:
                    if c.get('auth_mode','secure')!='secure' or c.get('trusted_local'):raise ValueError('OAuth is not enabled')
                    result=store.decide(a.code,a.action=='oauth-approve')
            print(json.dumps(result,ensure_ascii=True));return
        result=configure(db,a.root,a.role,a.port) if a.action=='configure' else {'start':start,'stop':stop,'status':status}[a.action](db)
        print(json.dumps(result,ensure_ascii=True))
    except (ValueError,OSError,KeyError) as exc:raise SystemExit(str(exc))
if __name__=='__main__':main()
