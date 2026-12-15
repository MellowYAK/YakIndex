"""Project-wide, retained-source relocation evidence. No automatic review transfer.""" 
from collections import defaultdict,Counter
from . import semantic_delta,deep_review,syntax_delta,inventory
import json

MAX_ASSETS=2500
MAX_SYMBOLS=50000
MAX_REPARSE=120
MAX_SIMILAR_PAIRS=20000
MAX_BODY_PAIRS=20000

def coverage(s,rid):
    s.root(rid);out={};unknown=Counter()
    for a in s.conn.execute("SELECT a.path,a.sha256,d.parser,d.state,d.reason,d.unit_count FROM asset a LEFT JOIN deep_head h ON h.root_id=a.root_id AND h.asset_id=a.id LEFT JOIN deep_snapshot d ON d.id=h.snapshot_id AND d.sha256=a.sha256 AND d.path=a.path WHERE a.root_id=? AND a.kind='source' AND a.status='present' ORDER BY a.path",(rid,)):
        lang=inventory.language(a["path"]) or "unknown"
        row=out.setdefault(lang,{"language":lang,"assets":0,"parser_available":0,"parsed_current":0,"partial_or_manual":0,"stale_or_missing":0,"units":0})
        row["assets"]+=1
        row["parser_available"]+=bool(semantic_delta.parser_for(a["path"]))
        if a["parser"]!=deep_review.parser_id(a["path"]):
            row["stale_or_missing"]+=1;unknown["PARSER_OR_SOURCE_BASIS_CHANGED"]+=1
        else:
            row["units"]+=a["unit_count"] or 0
            if a["state"]=="PARSED":row["parsed_current"]+=1
            else:row["partial_or_manual"]+=1;unknown[a["reason"] or "UNKNOWN"]+=1
    return {"languages":list(out.values()),"recognized_languages":sorted(inventory.LANGUAGES),"unknown_reasons":dict(unknown),"runtime_verification":"NOT_RUN","semantic_completeness":"NOT_INFERRED_FROM_SYNTAX"}

def listing(s,rid,revision=None,window=1,limit=100,offset=0):
    s.root(rid);c=s.conn
    head=c.execute("SELECT max(revision) FROM generation WHERE root_id=?",(rid,)).fetchone()[0]
    revision=head if revision is None else int(revision)
    window=int(window);limit=min(200,max(1,int(limit)));offset=max(0,int(offset))
    if not 1<=window<=20:raise ValueError("RELOCATION_WINDOW")
    if revision is None:return {"items":[],"revision":None,"total":0,"next_cursor":None,"coverage":coverage(s,rid),"runtime_verification":"NOT_RUN"}
    if head is None or not 1<=revision<=head:raise ValueError("RELOCATION_REVISION")
    low=max(1,revision-window+1)
    history=c.execute("SELECT h.*,d.payload FROM asset_history h JOIN asset a ON a.id=h.asset_id LEFT JOIN semantic_delta d ON d.root_id=a.root_id AND d.asset_id=h.asset_id AND d.revision=h.revision WHERE a.root_id=? AND h.kind='source' AND h.revision BETWEEN ? AND ? ORDER BY h.revision,h.path,h.asset_id LIMIT ?",(rid,low,revision,MAX_ASSETS+1)).fetchall()
    truncated=len(history)>MAX_ASSETS;removed=[];added=[];pairs=[];unknown=Counter();reparsed=0;symbol_count=0
    def endpoint(h,d,side,v):
        return {"asset_id":h["asset_id"],"revision":h["revision"],"path":d[side+"_path"],"sha256":d[side+"_sha256"],"name":v["name"],"symbol":v[side],"parser":d[side+"_parser"]}
    def key(x):
        v=x["symbol"]
        sig=v.get("relocation_signature")
        return (x["parser"],v["kind"],sig,v.get("body_fingerprint")) if sig and v.get("body_fingerprint") else None
    def match(a,b,evidence,score=None):
        mode="MOVED_AND_RENAMED" if a["path"]!=b["path"] and a["name"]!=b["name"] else "MOVED" if a["path"]!=b["path"] else "RENAMED" if a["name"]!=b["name"] else "RELOCATED_OR_REINTRODUCED"
        return {"old":a,"new":b,"kind":mode,"evidence":evidence,"similarity":score,"state":"REVIEW_REQUIRED","runtime_verification":"NOT_RUN"}
    for h in history[:MAX_ASSETS]:
        d=json.loads(h["payload"]) if h["payload"] else None
        if not d or d.get("new_parser")!=semantic_delta.parser_for(h["path"]) or (d.get("old_path") and d.get("old_parser")!=semantic_delta.parser_for(d["old_path"])):
            if reparsed>=MAX_REPARSE:unknown["HISTORICAL_REPARSE_LIMIT"]+=1;continue
            prior=c.execute("SELECT * FROM asset_history WHERE asset_id=? AND revision<? ORDER BY revision DESC LIMIT 1",(h["asset_id"],h["revision"])).fetchone()
            d=semantic_delta.compare(c,rid,prior,h,cache=False);reparsed+=1
        if d["state"]=="UNKNOWN" or d.get("reason")=="PARSER_CHANGED":
            unknown[d.get("reason") or "UNKNOWN"]+=1;continue
        for v in d.get("symbols",[]):
            if symbol_count>=MAX_SYMBOLS:truncated=True;break
            symbol_count+=1
            if v["state"]=="UNKNOWN":unknown["AMBIGUOUS_SYMBOL"]+=1;continue
            if v["state"]=="REMOVED":removed.append(endpoint(h,d,"old",v))
            elif v["state"]=="NEW":added.append(endpoint(h,d,"new",v))
            elif d.get("path_changed") and v.get("old") and v.get("new"):
                a,b=endpoint(h,d,"old",v),endpoint(h,d,"new",v)
                pairs.append(match(a,b,"SAME_ASSET_PATH_TRANSITION"))
    old_groups=defaultdict(list);new_groups=defaultdict(list)
    for items,groups in ((removed,old_groups),(added,new_groups)):
        for i,x in enumerate(items):
            k=key(x)
            if k:groups[k].append(i)
    used_old=set();used_new=set();ambiguity=[]
    for k in sorted(old_groups.keys()&new_groups.keys()):
        aa,bb=old_groups[k],new_groups[k]
        if len(aa)==len(bb)==1:
            i,j=aa[0],bb[0]
            a,b=removed[i],added[j]
            pairs.append(match(a,b,"UNIQUE_CHANGED_SYMBOL_SIGNATURE_BODY",1.0));used_old.add(i);used_new.add(j)
        else:
            ambiguity.append({"evidence":"DUPLICATE_SIGNATURE_BODY","old_count":len(aa),"new_count":len(bb),"old":[{k:removed[i][k] for k in ("path","name","revision")} for i in aa[:8]],"new":[{k:added[j][k] for k in ("path","name","revision")} for j in bb[:8]]})
            used_old.update(aa);used_new.update(bb)
    # Signature changes are common during moves. Exact nontrivial body
    # identity is a second independent matching axis, not a proof.
    bodies_old=defaultdict(list);bodies_new=defaultdict(list)
    for items,used,groups in ((removed,used_old,bodies_old),(added,used_new,bodies_new)):
        for i,x in enumerate(items):
            v=x["symbol"];body=v.get("body_fingerprint")
            if i not in used and body and v.get("body_size",0)>=12:
                groups[(x["parser"],v["kind"],body)].append(i)
    for k in sorted(bodies_old.keys()&bodies_new.keys()):
        aa,bb=bodies_old[k],bodies_new[k]
        if len(aa)==len(bb)==1:
            i,j=aa[0],bb[0]
            pairs.append(match(removed[i],added[j],"UNIQUE_BODY_SIGNATURE_CHANGED",1.0));used_old.add(i);used_new.add(j)
        else:
            ambiguity.append({"evidence":"DUPLICATE_BODY","old_count":len(aa),"new_count":len(bb),"old":[{k:removed[i][k] for k in ("path","name","revision")} for i in aa[:8]],"new":[{k:added[j][k] for k in ("path","name","revision")} for j in bb[:8]]})
            used_old.update(aa);used_new.update(bb)
    # Edited relocation candidates: block on the name-free signature and require
    # reciprocal unique best matches with a margin. Never a semantic proof.
    groups=defaultdict(list)
    def shape_key(x):
        v=x["symbol"];sig=v.get("relocation_signature")
        return (x["parser"],v["kind"],sig) if sig and v.get("body_size",0)>=12 and v.get("shape_features") else None
    for j,b in enumerate(added):
        k=shape_key(b)
        if j not in used_new and k:groups[k].append(j)
    scores=defaultdict(list);reverse=defaultdict(list);examined=0
    for i,a in enumerate(removed):
        k=shape_key(a)
        if i in used_old or not k:continue
        sa=set(a["symbol"]["shape_features"])
        for j in groups.get(k,[]):
            if examined>=MAX_SIMILAR_PAIRS:truncated=True;break
            examined+=1;b=added[j]
            sb=set(b["symbol"]["shape_features"]);ratio=min(a["symbol"]["body_size"],b["symbol"]["body_size"])/max(a["symbol"]["body_size"],b["symbol"]["body_size"])
            sim=len(sa&sb)/len(sa|sb)
            if sim>=.72 and ratio>=.65:
                score=round(sim*ratio,4);scores[i].append((score,j));reverse[j].append((score,i))
    def best(values):
        values=sorted(values,reverse=True)
        return values[0] if values and (len(values)==1 or values[0][0]-values[1][0]>=.08) else None
    for i,values in scores.items():
        x=best(values)
        if not x:continue
        score,j=x;y=best(reverse[j])
        if y and y[1]==i:
            pairs.append(match(removed[i],added[j],"RECIPROCAL_STRUCTURAL_SIMILARITY",score));used_old.add(i);used_new.add(j)
    # Match edited bodies AND changed signatures via rare shared shape
    # shingles. Reciprocal uniqueness and stricter thresholds avoid broad
    # all-to-all comparisons. An exhausted budget is reported explicitly.
    buckets=defaultdict(list)
    for j,b in enumerate(added):
        v=b["symbol"]
        if j in used_new or v.get("body_size",0)<24:continue
        for sh in v.get("shape_features",[]):
            buckets[(b["parser"],v["kind"],sh)].append(j)
    scores=defaultdict(list);reverse=defaultdict(list);examined=0
    for i,a in enumerate(removed):
        v=a["symbol"];sa=set(v.get("shape_features",[]))
        if i in used_old or v.get("body_size",0)<24 or not sa:continue
        votes=Counter()
        for sh in sorted(sa):
            js=buckets.get((a["parser"],v["kind"],sh),[])
            if len(js)<=32:votes.update(js)
        for j,n in sorted(votes.items(),key=lambda x:(-x[1],x[0]))[:64]:
            if examined>=MAX_BODY_PAIRS:truncated=True;break
            if n<4:continue
            examined+=1;b=added[j];w=b["symbol"];sb=set(w["shape_features"])
            ratio=min(v["body_size"],w["body_size"])/max(v["body_size"],w["body_size"])
            sim=len(sa&sb)/len(sa|sb)
            if sim>=.85 and ratio>=.8:
                score=round(sim*ratio,4);scores[i].append((score,j));reverse[j].append((score,i))
    for i,values in scores.items():
        x=best(values)
        if not x:continue
        score,j=x;y=best(reverse[j])
        if y and y[1]==i:
            pairs.append(match(removed[i],added[j],"RECIPROCAL_BODY_AND_SIGNATURE_CHANGE",score));used_old.add(i);used_new.add(j)
    # Do not disclose internal token sketches in each returned endpoint.
    for pair in pairs:
        for side in ("old","new"):
            v=pair[side]["symbol"];pair[side]["symbol"]={k:v.get(k) for k in ("kind","start","end","signature","fingerprint","body_fingerprint")}
    pairs.sort(key=lambda p:(p["old"]["revision"],p["old"]["path"],p["old"]["name"],p["new"]["path"],p["new"]["name"]))
    return {"revision":revision,"from_revision":low,"items":pairs[offset:offset+limit],"total":len(pairs),"next_cursor":offset+limit if offset+limit<len(pairs) else None,"ambiguous_groups":ambiguity[:100],"ambiguous_group_count":len(ambiguity),"unknown_reasons":dict(unknown),"truncated":truncated or bool(unknown.get("HISTORICAL_REPARSE_LIMIT")),"comparison_scope":"CHANGED_ASSETS_IN_REVISION_WINDOW","examined_assets":min(len(history),MAX_ASSETS),"historical_reparsed":reparsed,"runtime_verification":"NOT_RUN","automatic_review_transfer":False,"unmatched_removed":len(removed)-len(used_old),"unmatched_added":len(added)-len(used_new),"coverage":coverage(s,rid)}
