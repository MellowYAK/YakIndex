import {useEffect,useState} from "react";
import {call,request,type Data} from "./api";
import {codeLabel,type Key} from "./i18n";
import type {ScreenProps} from "./main";
import {Json} from "./structural";
export function ProjectOverview({t,rid,run,navigate}:ScreenProps){
 const [data,setData]=useState<Data>(null),[connection,setConnection]=useState<Data>(null);
 async function load(){if(!rid)return;const d=await run(()=>call("project_overview",rid));if(d)setData(d);const c=await run(()=>request("connection"));if(c)setConnection(c)}
 useEffect(()=>{setData(null);setConnection(null);void load()},[rid]);
 const c=data?.coverage;const sum=(k:string)=>(data?.metrics?.request_counts||[]).reduce((n:number,r:Data)=>n+Number(r[k]||0),0);
 const identity=(label:Key,x:Data)=><article className="link-record"><strong>{t(label)}</strong><p>{x?.version||x?.commit_id||t("unknown")}</p>{x?.commit_id&&<small className="mono">{x.commit_id}</small>}{x?.state&&<small>{codeLabel(t,x.state)}</small>}</article>;
 if(!rid)return null;
 return <section className="panel" data-testid="project-overview"><div className="inventory-header"><h2>{t("projectOverview")}</h2><button onClick={()=>void load()}>{t("reload")}</button></div>
 {!data?<p>{t("loading")}</p>:<><div className="metrics"><div><small>{t("status")}</small><strong>{codeLabel(t,data.state)}</strong></div><div><small>{t("generation")}</small><strong>{data.basis_revision}</strong></div><div><small>{t("catalogCurrent")}</small><strong>{c.catalog.counts.confirmed_current} / {c.catalog.denominator}</strong></div><div><small>{t("sourceReviewed")}</small><strong>{c.review.reviewed} / {c.review.denominator_eligible}</strong></div><div><small>{t("coverageGaps")}</small><strong>{c.gap_count}</strong></div><div><small>{t("inventoryGaps")}</small><strong>{data.inventory_manifest.gap_count}</strong></div></div>
 <h3>{t("connectionStatus")}</h3><p>{t("serverVersion")}: {data.server_version} | {t("role")}: {codeLabel(t,data.role)} | {t("scope")}: {rid}</p>{connection?.mcp&&<><p>{t("code_MCP")}: {codeLabel(t,connection.mcp.state)} | {codeLabel(t,connection.mcp.role)} | {connection.mcp.version||t("unknown")}</p><p>{codeLabel(t,connection.contract_compatibility)}</p><p>{t("connectionReconnect")}</p><details><summary>{t("details")}</summary><Json value={connection}/></details></>}
 <div className="form-grid">{identity("sourceIdentity",data.source_identity)}{identity("installedIdentity",data.installed_identity)}{identity("activeIdentity",data.active_identity)}</div><p>{t("identityHint")}</p>
 <h3>{t("workNextAction")}</h3><p>{data.next_action?codeLabel(t,data.next_action.operation):t("notAvailable")}</p>{data.blocker&&<p>{t("workflowBlocker")}: {codeLabel(t,data.blocker)}</p>}<div className="actions"><button onClick={()=>navigate?.("workCenter")}>{t("workCenter")}</button><button className="secondary" onClick={()=>navigate?.("functionality")}>{t("projectBrain")}</button><button className="secondary" onClick={()=>navigate?.("manifest")}>{t("manifest")}</button></div>
 <h3>{t("metricsTitle")}</h3><div className="metrics"><div><small>{t("metricsRequests")}</small><strong>{sum("count")}</strong></div><div><small>{t("metricsResponses")}</small><strong>{sum("response_json_bytes").toLocaleString()}</strong></div><div><small>{t("metricsSourceReads")}</small><strong>{sum("source_read_bytes").toLocaleString()}</strong></div></div><p>{t("metricsTokensUnknown")}</p><p>{t("metricsScopeHint")}</p><details><summary>{t("details")}</summary><Json value={data}/></details></>}</section>
}
