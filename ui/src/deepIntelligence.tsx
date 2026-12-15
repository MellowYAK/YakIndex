import {useEffect,useRef,useState} from "react";
import {call,type Data} from "./api";
import {codeLabel,type Key,type Lang,type T} from "./i18n";
import type {ScreenProps} from "./main";
const kinds=["MODULE","CLASS","FUNCTION","DECISION","BRANCH","IMPORT","CALL","STATEMENT","SYNTAX","MANUAL_RANGE"];
const classifications=["CAPABILITY","SUPPORT","TEST","NO_PRODUCT_CAPABILITY","UNCERTAIN"];
const targets=["asset","capability","feature","inventory"];
const languages:Lang[]=["en","he","ru"];
const langLabels:Record<Lang,Key>={en:"langEn",he:"langHe",ru:"langRu"};
const blank=()=>({title:"",description:"",tags:"",aliases:""});
const list=(s:string)=>s.split(",").map(x=>x.trim()).filter(Boolean);
const draftFrom=(v:Data)=>({title:v?.title||"",description:v?.description||"",tags:(v?.tags||[]).join(", "),aliases:(v?.aliases||[]).join(", ")});
const payload=(d:ReturnType<typeof blank>)=>({title:d.title.trim(),description:d.description.trim(),tags:list(d.tags),aliases:list(d.aliases)});
export function selectedLocale(row:Data,lang:Lang="en"){return row?.localized?.[lang]||null}
export function LocaleStatus({t,entry}:{t:T;entry:Data}){
 return entry?.state&&entry.state!=="REVIEWED"?<small className="notice">{codeLabel(t,entry.state)}</small>:null;
}
function Editor({t,draft,setDraft}:{t:T;draft:ReturnType<typeof blank>;setDraft:(d:ReturnType<typeof blank>)=>void}){
 return <div className="form-grid"><label>{t("metadataTitle")}<input maxLength={240} value={draft.title} onChange={e=>setDraft({...draft,title:e.target.value})}/></label><label>{t("metadataDescription")}<textarea maxLength={4000} value={draft.description} onChange={e=>setDraft({...draft,description:e.target.value})}/></label><label>{t("tags")}<input value={draft.tags} onChange={e=>setDraft({...draft,tags:e.target.value})}/></label><label>{t("aliases")}<input value={draft.aliases} onChange={e=>setDraft({...draft,aliases:e.target.value})}/></label></div>;
}
function Pager({t,offset,cursor,go}:{t:T;offset:number;cursor:number|null|undefined;go:(n:number)=>void}){
 return <div className="actions"><button disabled={offset===0} onClick={()=>go(Math.max(0,offset-50))}>{t("previous")}</button><button disabled={cursor==null} onClick={()=>go(cursor!)}>{t("next")}</button></div>;
}
function Metrics({t,rows}:{t:T;rows:[Key,unknown,unknown?][]}){
 return <div className="metrics">{rows.map(([k,v,total])=><div key={k}><small>{t(k)}</small><strong>{v==null?t("unknown"):String(v)}{total==null?"":" / "+String(total)}</strong></div>)}</div>;
}
export function DeepReviewPanel({rid,t,run,lang="en"}:ScreenProps){
 const [page,setPage]=useState<Data>(null),[offset,setOffset]=useState(0),[query,setQuery]=useState(""),[filter,setFilter]=useState(""),[kind,setKind]=useState(""),[pending,setPending]=useState(true),[unit,setUnit]=useState<Data>(null),[draft,setDraft]=useState(blank),[classification,setClassification]=useState(""),[links,setLinks]=useState(""),[limitations,setLimitations]=useState(""),[source,setSource]=useState<Data>(null),[loadedThrough,setLoadedThrough]=useState(0),[busy,setBusy]=useState(false),[failed,setFailed]=useState(false),[notice,setNotice]=useState(false);
 const [prior,setPrior]=useState<Data>(null);
 const [impact,setImpact]=useState<Data>(null),[impactOffset,setImpactOffset]=useState(0),[impactHistory,setImpactHistory]=useState(false);
 async function loadImpact(n=0,history=impactHistory){const root=rid,ticket=queueEpoch.current;const x=await run(()=>call("review_impact_list",root,{limit:50,offset:n,history}));if(scope.current===root&&ticket===queueEpoch.current&&x){setImpact(x);setImpactOffset(n);setImpactHistory(history)}}
 const [batch,setBatch]=useState<Data>(null),[queue,setQueue]=useState<Data>(null),[queueBusy,setQueueBusy]=useState(false);
 const batchRef=useRef<Data>(null),queueEpoch=useRef(0),claimRef=useRef<Data>(null);
 const [claimPending,setClaimPending]=useState(false),[queueResult,setQueueResult]=useState<string|null>(null);
 function rememberBatch(x:Data){claimRef.current=null;setClaimPending(false);batchRef.current=x;setBatch(x);if(rid){if(x?.lease_token)sessionStorage.setItem("yakindex-review-batch:"+rid,JSON.stringify({batch_id:x.batch_id,lease_token:x.lease_token}));else sessionStorage.removeItem("yakindex-review-batch:"+rid)}}
 async function queueStatus(){const root=rid,ticket=queueEpoch.current;const x=await run(()=>call("review_queue_status",root));if(scope.current===root&&ticket===queueEpoch.current)setQueue(x||null)}
 async function queueAction(op:string,stored?:Data){
  const root=rid,ticket=queueEpoch.current;const current=stored||batchRef.current;
  setQueueBusy(true);
  let args:Data;
  if(op==="review_queue_claim"){
   args=stored?.claim_request||claimRef.current;
   if(!args){
    const secret=Array.from(crypto.getRandomValues(new Uint8Array(32)),b=>b.toString(16).padStart(2,"0")).join("");
    args={actor:"local-ui",limit:20,lease_seconds:900,kind:kind||undefined,max_source_lines:3000,claim_token:secret};
   }
   claimRef.current=args;setClaimPending(true);
   sessionStorage.setItem("yakindex-review-batch:"+root,JSON.stringify({claim_request:args}));
  }else args={batch_id:current?.batch_id,lease_token:current?.lease_token};
  const x=await run(()=>call(op,root,args));
  if(scope.current!==root||ticket!==queueEpoch.current)return;
  setQueueBusy(false);
  if(x){setQueueResult(x.state||null);clearUnit();if(op==="review_queue_release"||!x.batch_id) {rememberBatch(null);await load(0)}else{const next={...x,lease_token:x.lease_token||current?.lease_token};rememberBatch(next);setOffset(0)}}
  await queueStatus();
 }
 useEffect(()=>{queueEpoch.current++;batchRef.current=null;claimRef.current=null;setClaimPending(false);setQueueResult(null);setBatch(null);setQueue(null);setImpact(null);setImpactOffset(0);setImpactHistory(false);setQueueBusy(false);if(rid){void queueStatus();let saved:Data=null;try{saved=JSON.parse(sessionStorage.getItem("yakindex-review-batch:"+rid)||"null")}catch{}if(saved?.batch_id&&saved?.lease_token)void queueAction("review_queue_resume",saved);else if(saved?.claim_request){claimRef.current=saved.claim_request;setClaimPending(true)}}return()=>{queueEpoch.current++}},[rid]);
 const scope=useRef(rid),epoch=useRef(0),sourceEpoch=useRef(0);scope.current=rid;
 function clearUnit(){setPrior(null);sourceEpoch.current++;setUnit(null);setSource(null);setLoadedThrough(0);setDraft(blank());setClassification("");setLinks("");setLimitations("");setNotice(false)}
 async function load(n=offset,q=filter,k=kind,p=pending){
  if(!rid)return;const ticket=++epoch.current,root=rid;setBusy(true);setFailed(false);setOffset(n);
  const x=await run(()=>call("review_units_list",root,{limit:50,offset:n,pending:p,kind:k||undefined,query:q||undefined,locale:lang}));
  if(ticket===epoch.current&&scope.current===root){setPage(x||null);setFailed(!x);setBusy(false)}
 }
 useEffect(()=>{clearUnit();setBusy(false);setPage(null);setQuery("");setFilter("");setKind("");setPending(true);void load(0,"","",true);return()=>{epoch.current++;sourceEpoch.current++}},[rid,lang]);
 async function read(u:Data,start:number){
  const ticket=++sourceEpoch.current,root=rid,end=Math.min(u.end_line,start+499);setSource(null);
  const x=await run(()=>call("file_read",root,{asset_id:u.asset_id,expected_hash:u.sha256,start,end}));
  if(ticket===sourceEpoch.current&&scope.current===root&&x&&x.sha256===u.sha256){setSource(x);setLoadedThrough(old=>Math.max(old,x.end||0))}
 }
 function choose(u:Data){clearUnit();setUnit(u);setDraft(draftFrom(u.review?.localized?.[lang]));setClassification(u.classification||"");setLinks((u.review?.capability_ids||[]).join(", "));setLimitations(u.review?.limitations||"");void read(u,u.start_line)}
 function applyFilter(){clearUnit();setFilter(query);void load(0,query,kind,pending)}
 function go(n:number){clearUnit();void load(n)}
 async function save(){
  if(!unit||(!page&&!batchRef.current)||busy||queueBusy)return;const root=rid,ticket=sourceEpoch.current;setBusy(true);
  const lease=batchRef.current;const x=await run(()=>call("review_units_submit",root,{expected_revision:lease?.basis_revision??page.basis_revision,batch_id:lease?.batch_id,lease_token:lease?.lease_token,items:[{unit_id:unit.id,sha256:unit.sha256,expected_review_id:unit.review_id??null,classification,localized:{[lang]:payload(draft)},capability_ids:list(links),limitations:limitations.trim()}],actor:"local-ui"}));
  if(scope.current===root)setBusy(false);
  if(scope.current!==root||sourceEpoch.current!==ticket)return;
  if(x){clearUnit();setNotice(true);if(lease){const remaining=(lease.items||[]).filter((v:Data)=>v.id!==unit.id);if(remaining.length)rememberBatch({...lease,items:remaining});else{rememberBatch(null);await load(0)}await queueStatus()}else await load(offset)}
 }
 const cov=page?.coverage,canSave=unit&&source&&loadedThrough>=Math.min(unit.end_line,source.total_lines)&&classification&&draft.title.trim()&&draft.description.trim()&&limitations.trim()&&(classification!=="CAPABILITY"||list(links).length>0);
 return <section className="panel"><h2>{t("deepReview")}</h2><p>{t("deepReviewHint")}</p>
 {cov&&<><Metrics t={t} rows={[["deepUnits",cov.units],["deepReviewed",cov.reviewed,cov.units],["reviewContextStale",cov.context_stale_reviews||0],["deepFunctions",cov.by_kind?.FUNCTION||0],["deepBranches",cov.by_kind?.BRANCH||0],["deepParserGaps",(cov.by_file_state?.UNKNOWN||0)+(cov.by_file_state?.NOT_SCANNED||0)+(cov.by_file_state?.MANUAL_REVIEWED||0)]]}/><details><summary>{t("deepParserGaps")}</summary>{cov.gaps?.map((g:Data)=><article className="link-record" key={g.id}><strong dir="ltr">{g.path}</strong><p>{codeLabel(t,g.state)} · {codeLabel(t,g.reason)} · {g.reviewed}/{g.units}</p></article>)}</details></>}
 <details><summary>{t("reviewImpactTitle")}</summary><p>{t("reviewImpactHint")}</p><button onClick={()=>void loadImpact(0,false)}>{t("reviewImpactCurrent")}</button><button onClick={()=>void loadImpact(0,true)}>{t("reviewImpactHistory")}</button>{impact&&<>{impact.items?.length?impact.items.map((v:Data)=><article key={v.asset_id+":"+v.revision} className="link-record"><strong dir="ltr">{v.path}</strong><p>{codeLabel(t,v.reason)} · {t("reviewContextStale")}: {v.historical_reviews??t("unknown")}</p>{v.evidence?.symbol_delta&&<><p>{t("reviewSymbolChanges")}: {v.evidence.symbol_delta.changed_symbol_count??t("unknown")}</p>{v.evidence.symbol_delta.symbols?.map((s:Data)=><p key={s.name}><span dir="ltr">{s.name}</span> · {codeLabel(t,s.change_kind)} · {t("reviewLexicalCallers")}: {s.lexical_callers?.length||0}</p>)}{v.evidence.symbol_delta.rename_candidates?.map((s:Data)=><p key={s.old}><span dir="ltr">{s.old} → {s.new}</span> · {t("reviewRenameCandidate")}</p>)}</>}<small dir="ltr">{v.recorded_at}</small></article>):<p>{t("empty")}</p>}<Pager t={t} offset={impactOffset} cursor={impact.next_cursor} go={n=>void loadImpact(n)}/></>}</details>
 <div className="link-record"><h3>{t("reviewQueueTitle")}</h3><p>{t("reviewQueueHint")}</p>{claimPending&&<p className="notice">{t("reviewQueuePendingClaim")}</p>}{queueResult&&<p>{codeLabel(t,queueResult)}</p>}<p>{t("reviewQueueActive")}: {queue?.active_batches??t("unknown")} · {t("reviewQueueAvailable")}: {queue?.available_units??t("unknown")}{batch&&<> · {t("reviewQueueRemaining")}: {batch.items?.length||0} · <span dir="ltr">{batch.expires_at}</span></>}</p><div className="actions"><button disabled={queueBusy||busy||!!batch} onClick={()=>void queueAction("review_queue_claim")}>{t(claimPending?"reviewQueueRetryClaim":"reviewQueueClaim")}</button><button disabled={queueBusy||busy||!batch} onClick={()=>void queueAction("review_queue_resume")}>{t("reviewQueueResume")}</button><button disabled={queueBusy||busy||!batch} onClick={()=>void queueAction("review_queue_release")}>{t("reviewQueueRelease")}</button><button disabled={queueBusy} onClick={()=>void queueStatus()}>{t("reload")}</button><button disabled={queueBusy||busy} onClick={()=>{clearUnit();rememberBatch(null);void load(0)}}>{t("reviewQueueForget")}</button></div></div>
 {!batch&&<div className="actions"><input aria-label={t("query")} placeholder={t("query")} value={query} onChange={e=>setQuery(e.target.value)} onKeyDown={e=>{if(e.key==="Enter")applyFilter()}}/><select aria-label={t("kind")} value={kind} onChange={e=>{clearUnit();setKind(e.target.value);void load(0,filter,e.target.value,pending)}}><option value="">{t("all")}</option>{kinds.map(k=><option value={k} key={k}>{t(("deepKind_"+k) as Key)}</option>)}</select><label><input type="checkbox" checked={pending} onChange={e=>{clearUnit();setPending(e.target.checked);void load(0,filter,kind,e.target.checked)}}/>{t("deepPendingOnly")}</label><button onClick={applyFilter}>{t("query")}</button><button onClick={()=>go(offset)}>{t("reload")}</button></div>}
 {busy&&<p aria-live="polite">{t("loading")}</p>}{failed&&<p role="alert">{t("reviewLoadFailed")}</p>}{notice&&<p aria-live="polite">{t("reviewRecorded")}</p>}{page&&!page.items?.length&&<p>{t("empty")}</p>}
 <div className="split"><div><div className="table-scroll"><table><thead><tr><th>{t("files")}</th><th>{t("kind")}</th><th>{t("status")}</th></tr></thead><tbody>{(batch?.items||page?.items)?.map((u:Data)=><tr key={u.id} className={unit?.id===u.id?"selected":""}><td><button className="text-button" onClick={()=>choose(u)}><span dir="ltr">{u.path}:{u.start_line}</span><br/>{u.review?.localized?.[lang]?.title||u.name||t(("deepKind_"+u.kind) as Key)}</button></td><td>{t(("deepKind_"+u.kind) as Key)} <small dir="ltr">{u.branch_role}</small></td><td>{u.context_stale?t("reviewContextStale"):codeLabel(t,u.reviewed?"COMPLETE":"PENDING")}</td></tr>)}</tbody></table></div>{!batch&&<Pager t={t} offset={offset} cursor={page?.next_cursor} go={go}/>}</div>
 <div>{!unit?<p>{t("deepSelectUnit")}</p>:<><h3>{t(("deepKind_"+unit.kind) as Key)} {unit.name}</h3><small className="mono" dir="ltr">{unit.path}:{unit.start_line}–{unit.end_line} · {unit.sha256}</small><p>{codeLabel(t,unit.parser_state)} · {codeLabel(t,unit.reason)}</p>{unit.context_stale&&<p className="notice">{t("reviewStaleHint")}</p>}<details><summary>{t("details")}</summary><pre className="source" dir="ltr">{JSON.stringify({id:unit.id,parent_id:unit.parent_id,fingerprint:unit.fingerprint,syntax_kind:unit.syntax_kind,branch_role:unit.branch_role},null,2)}</pre></details><h4>{t("deepSourceRange")}</h4>{source?<><small dir="ltr">{source.start}–{source.end} / {source.total_lines}</small><pre className="source" dir="ltr">{source.text}</pre><button disabled={source.end>=Math.min(unit.end_line,source.total_lines)} onClick={()=>void read(unit,source.end+1)}>{t("deepNextRange")}</button></>:<p>{t("reviewSourcePending")}</p>}
 <button className="secondary" onClick={()=>{const root=rid,ticket=sourceEpoch.current;void run(()=>call("review_unit_prior",root,{unit_id:unit.id})).then(x=>{if(scope.current===root&&ticket===sourceEpoch.current)setPrior(x||null)})}}>{t("priorSemanticReviews")}</button>{prior&&<><p>{t("priorSemanticHint")}</p>{prior.items?.length?prior.items.map((v:Data)=><article className="link-record" key={v.review_id}><strong>{v.payload?.localized?.[lang]?.title||v.path}</strong><p>{v.payload?.localized?.[lang]?.description}</p><small>{codeLabel(t,v.context_match)} · <span dir="ltr">{v.path} · {v.sha256}</span>{!v.same_asset&&<> · {t("reviewRelocationCandidate")}</>}</small></article>):<p>{t("empty")}</p>}</>}
 <label>{t("deepClassify")}<select value={classification} onChange={e=>setClassification(e.target.value)}><option value="">{t("unknown")}</option>{classifications.map(c=><option value={c} key={c}>{codeLabel(t,c)}</option>)}</select></label><p>{t("metadataLocale")}: {t(langLabels[lang])}</p><Editor t={t} draft={draft} setDraft={setDraft}/><label>{t("deepCapabilityIds")}<input dir="ltr" value={links} onChange={e=>setLinks(e.target.value)}/></label><label>{t("deepReviewLimitation")}<textarea maxLength={2000} value={limitations} onChange={e=>setLimitations(e.target.value)}/></label><p>{t("reviewReadAll")}</p><button disabled={busy||queueBusy||!canSave} onClick={()=>void save()}>{t("deepRecord")}</button></>}</div></div></section>;
}
export function MetadataPanel({rid,t,run,lang="en"}:ScreenProps){
 const [page,setPage]=useState<Data>(null),[offset,setOffset]=useState(0),[kind,setKind]=useState(""),[locale,setLocale]=useState<Lang>(lang),[pending,setPending]=useState(true),[selected,setSelected]=useState<Data>(null),[draft,setDraft]=useState(blank),[busy,setBusy]=useState(false),[failed,setFailed]=useState(false),[notice,setNotice]=useState(false);
 const scope=useRef(rid),epoch=useRef(0);scope.current=rid;
 function clear(){setSelected(null);setDraft(blank());setNotice(false)}
 async function load(n=offset,k=kind,l=locale,p=pending){if(!rid)return;const ticket=++epoch.current,root=rid;setOffset(n);setBusy(true);setFailed(false);const x=await run(()=>call("metadata_list",root,{target_kind:k||undefined,locale:l,pending:p,limit:50,offset:n}));if(ticket===epoch.current&&scope.current===root){setPage(x||null);setFailed(!x);setBusy(false)}}
 useEffect(()=>{clear();setPage(null);setKind("");setLocale(lang);setPending(true);void load(0,"",lang,true);return()=>{epoch.current++}},[rid,lang]);
 function choose(row:Data){setNotice(false);setSelected(row);const v=row.localized?.[locale];setDraft(v?.state==="REVIEWED"?draftFrom(v):blank())}
 function go(n:number){clear();void load(n)}
 async function save(){if(!selected||busy)return;const root=rid,ticket=epoch.current;setBusy(true);const x=await run(()=>call("metadata_put",root,{target_kind:selected.target_kind,target_id:selected.target_id,expected_basis:selected.basis,localized:{[locale]:payload(draft)},actor:"local-ui"}));if(scope.current!==root||ticket!==epoch.current)return;setBusy(false);if(x){setSelected(x);setDraft(draftFrom(x.localized?.[locale]));setNotice(true);await load(offset)}}
 return <section className="panel"><h2>{t("metadataLanguages")}</h2><p>{t("metadataHint")}</p><div className="actions"><label>{t("metadataTarget")}<select value={kind} onChange={e=>{clear();setKind(e.target.value);void load(0,e.target.value,locale,pending)}}><option value="">{t("all")}</option>{targets.map(k=><option value={k} key={k}>{t(("metadataKind_"+k) as Key)}</option>)}</select></label><label>{t("metadataLocale")}<select value={locale} onChange={e=>{const l=e.target.value as Lang;clear();setLocale(l);void load(0,kind,l,pending)}}>{languages.map(l=><option value={l} key={l}>{t(langLabels[l])}</option>)}</select></label><label><input type="checkbox" checked={pending} onChange={e=>{clear();setPending(e.target.checked);void load(0,kind,locale,e.target.checked)}}/>{t("metadataPendingOnly")}</label><button onClick={()=>go(offset)}>{t("reload")}</button></div>
 {page&&<p>{t("metadataTarget")}: {page.total_targets}</p>}{busy&&<p>{t("loading")}</p>}{failed&&<p role="alert">{t("reviewLoadFailed")}</p>}{notice&&<p>{t("reviewRecorded")}</p>}{page&&!page.items?.length&&<p>{t("empty")}</p>}<div className="split"><div>{page?.items?.map((r:Data)=><article className="link-record" key={r.target_kind+":"+r.target_id}><button className="text-button" onClick={()=>choose(r)}>{r.localized?.[locale]?.title||r.original?.title}</button><p>{t(("metadataKind_"+r.target_kind) as Key)} · {codeLabel(t,r.localized?.[locale]?.state)}</p><small>{t("metadataMissing")}: {r.missing_languages?.map((l:Lang)=>t(langLabels[l])).join(", ")}</small></article>)}<Pager t={t} offset={offset} cursor={page?.next_cursor} go={go}/></div><div>{selected&&<><h3>{t("metadataOriginal")}</h3><strong>{selected.original?.title}</strong><p>{selected.original?.description}</p><small>{selected.original?.tags?.join(", ")}</small><h3>{t("metadataLocale")}: {t(langLabels[locale])}</h3><LocaleStatus t={t} entry={selected.localized?.[locale]}/><p>{selected.localized?.[locale]?.description}</p><Editor t={t} draft={draft} setDraft={setDraft}/><button disabled={busy||!draft.title.trim()||!draft.description.trim()} onClick={()=>void save()}>{t("metadataSave")}</button></>}</div></div></section>;
}
export function GraphResolutionPanel({rid,t,run}:ScreenProps){
 const [page,setPage]=useState<Data>(null),[offset,setOffset]=useState(0),[pending,setPending]=useState(true),[busy,setBusy]=useState(false),[failed,setFailed]=useState(false);
 const epoch=useRef(0),scope=useRef(rid);scope.current=rid;
 async function load(n=offset,p=pending){if(!rid)return;const ticket=++epoch.current,root=rid;setOffset(n);setBusy(true);setFailed(false);const x=await run(()=>call("graph_resolution_list",root,{limit:50,offset:n,unresolved:p}));if(ticket===epoch.current&&scope.current===root){setPage(x||null);setFailed(!x);setBusy(false)}}
 useEffect(()=>{setPage(null);setPending(true);void load(0,true);return()=>{epoch.current++}},[rid]);
 const m=page?.summary;
 return <section className="panel"><h2>{t("graphResolutionTitle")}</h2><p>{t("graphResolutionHint")}</p>{m&&<><p>{t("status")}: {codeLabel(t,m.state)}</p><Metrics t={t} rows={[["graphRawEndpoints",m.original_missing_endpoint_occurrences],["graphResolvedEndpoints",m.resolved_endpoint_occurrences],["graphUnresolvedEdges",m.unresolved_edge_count],["graphDistinctEndpoints",m.unresolved_distinct_endpoints]]}/></>}<div className="actions"><label><input type="checkbox" checked={pending} onChange={e=>{setPending(e.target.checked);void load(0,e.target.checked)}}/>{t("graphUnresolvedOnly")}</label><button onClick={()=>void load(offset)}>{t("reload")}</button></div>{busy&&<p>{t("loading")}</p>}{failed&&<p role="alert">{t("reviewLoadFailed")}</p>}{page&&!page.items?.length&&<p>{t("empty")}</p>}{page?.items?.map((e:Data)=><article className="link-record" key={e.ordinal}><strong dir="ltr">{e.source} → {e.target}</strong><p>{e.relation}</p>{Object.entries(e.resolution||{}).map(([side,value])=>{const x=value as Data;return <details key={side}><summary>{codeLabel(t,x.state)} · {codeLabel(t,x.reason)}</summary><small className="mono" dir="ltr">{x.raw_id}</small><pre className="source" dir="ltr">{JSON.stringify(x.evidence,null,2)}</pre></details>})}</article>)}<Pager t={t} offset={offset} cursor={page?.next_cursor} go={n=>void load(n)}/></section>;
}
