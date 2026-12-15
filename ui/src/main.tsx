import React,{useEffect,useState,useRef} from "react";
import {createRoot} from "react-dom/client";
import {dictionaries,codeLabel,type Lang,type Key,type T} from "./i18n";
import {call,request,hasToken,setToken,type Data} from "./api";
import {Projects,Files,Graph} from "./structural";
import {Functionality,Versions,Analysis,Settings,About} from "./functional";
import {ProjectInventory} from "./projectInventory";
import {WorkCenter} from "./workCenter";
import {ProjectOverview} from "./projectOverview";
import "./style.css";
export type ScreenProps={t:T;rid:string;status:Data;run:<A>(f:()=>Promise<A>)=>Promise<A|undefined>;refresh:()=>Promise<void>;select:(id:string)=>void;monitor?:Data;watchStatus?:Data;monitorFailed?:boolean;navigate?:(tab:(typeof tabs)[number])=>void};
const tabs=["projects","workCenter","files","graph","dependencies","applications","infrastructure","configuration","functionality","versions","manifest","analysis","settings","about"] as const;
function App(){
 const [lang,setLang]=useState<Lang>((localStorage.getItem("yakindex-lang") as Lang)||"en");
 const t:T=k=>(dictionaries[lang]||dictionaries.en)[k]||dictionaries.en[k]||dictionaries.en.unknown;
 const [tab,setTab]=useState<(typeof tabs)[number]>("projects"),[roots,setRoots]=useState<Data[]>([]),[rid,setRid]=useState(""),[status,setStatus]=useState<Data>(null),[busy,setBusy]=useState(0),[error,setError]=useState(""),[connected,setConnected]=useState(hasToken()),[input,setInput]=useState("");
 const [monitor,setMonitor]=useState<Data>(null),[watchStatus,setWatchStatus]=useState<Data>(null),[monitorFailed,setMonitorFailed]=useState(false),[action,setAction]=useState<Data>(null);
 const initiating=useRef<HTMLButtonElement|null>(null),actionSeq=useRef(0);
 function capture(e:React.MouseEvent){const b=(e.target as HTMLElement).closest("button");if(!b)return;if(b.dataset.working==="true"){e.preventDefault();e.stopPropagation();return;}initiating.current=b;queueMicrotask(()=>{if(initiating.current===b)initiating.current=null});}
 async function run<A>(f:()=>Promise<A>):Promise<A|undefined>{
  const b=initiating.current;initiating.current=null;const ticket=b?++actionSeq.current:0;const label=b?.textContent?.trim()||"";
  if(b){b.dataset.working="true";b.setAttribute("aria-busy","true");b.setAttribute("aria-disabled","true");setAction({label,state:"pending"});}
  setBusy(x=>x+1);if(b)setError("");
  try{const result=await f();if(ticket&&ticket===actionSeq.current)setAction({label,state:"acknowledged"});return result}
  catch(e){const v=e instanceof Error?e.message:String(e);const id=v.match(/\[([0-9a-f-]{36})\]/i)?.[1];const code=v.split(" ")[0];setError((codeLabel(t,code)===t("unknown")?t("errorGeneric"):codeLabel(t,code))+(id?" ["+id+"]":""));if(ticket&&ticket===actionSeq.current)setAction({label,state:"failed"});return undefined}
  finally{setBusy(x=>x-1);if(b){delete b.dataset.working;b.removeAttribute("aria-busy");b.removeAttribute("aria-disabled");}}
 }
 useEffect(()=>{if(!connected)return;let live=true,pending=false;async function poll(){if(pending)return;pending=true;try{const [a,w]=await Promise.all([request("activity"),request("watch/status")]);if(live){setMonitor(a);setWatchStatus(w);setMonitorFailed(false)}}catch{if(live)setMonitorFailed(true)}finally{pending=false}}void poll();const timer=setInterval(poll,1500);return()=>{live=false;clearInterval(timer)}},[connected]);
 async function refresh(){const list=await run(()=>call("projects_list"));if(!list)return;setRoots(list);const selected=rid&&list.some((r:Data)=>r.id===rid)?rid:list[0]?.id||"";if(selected!==rid)setRid(selected);if(selected){const d=await run(()=>call("project_status",selected));if(d)setStatus(d)}else setStatus(null)}
 useEffect(()=>{document.documentElement.lang=lang;document.documentElement.dir=lang==="he"?"rtl":"ltr";localStorage.setItem("yakindex-lang",lang)},[lang]);
 useEffect(()=>{if(connected)void refresh()},[connected,rid]);
 useEffect(()=>{if(!connected)return;let live=true;async function sync(){try{const p=await request("preferences");if(live&&["en","he","ru"].includes(p.language))setLang(p.language)}catch{}}void sync();const timer=setInterval(sync,5000);return()=>{live=false;clearInterval(timer)}},[connected]);
 async function chooseLanguage(value:Lang){setLang(value);if(connected)await run(()=>request("preferences",{language:value}))}
 const props:ScreenProps={t,rid,status,run,refresh,select:setRid,monitor,watchStatus,monitorFailed,navigate:setTab};
 const project=monitor?.projects?.find((p:Data)=>p.root_id===rid),activeJob=project?.latest_job;
 if(!connected)return <main className="login"><h1>{t("title")}</h1><p>{t("subtitle")}</p><label>{t("token")}<input data-testid="token-input" type="password" value={input} onChange={e=>setInput(e.target.value)}/></label><button data-testid="connect" onClick={()=>{setToken(input);setConnected(true)}}>{t("connect")}</button></main>;
 return <div className="shell" onClickCapture={capture}><aside><div className="brand"><span className="brand-icon">Y</span><div><strong>{t("title")}</strong><small>{t("subtitle")}</small></div></div><nav>{tabs.map((x,i)=><button key={x} data-testid={"nav-"+x} className={tab===x?"active":""} onClick={()=>setTab(x)}><span className="nav-num">{String(i+1).padStart(2,"0")}</span>{t(x)}</button>)}</nav><div className="aside-foot">{t("mcpHint")}</div></aside><main><header><div><h1>{t(tab)}</h1><p>{status?.root?.path||t("noProject")}</p></div><div className="toolbar"><select aria-label={t("selectProject")} data-testid="project-select" value={rid} onChange={e=>setRid(e.target.value)}><option value="">{t("selectProject")}</option>{roots.map(r=><option key={r.id} value={r.id}>{r.path}</option>)}</select><select data-testid="language" aria-label={t("language")} value={lang} onChange={e=>void chooseLanguage(e.target.value as Lang)}><option value="en">{t("langEn")}</option><option value="he">{t("langHe")}</option><option value="ru">{t("langRu")}</option></select><button data-testid="refresh" className="secondary" onClick={()=>void refresh()}>{t("reload")}</button></div></header><div className="operation-bar" data-testid="operation-status" aria-live="polite"><div className={"operation-dot "+(busy>0||activeJob?.state==="RUNNING"?"is-running":"")}/><div className="operation-copy"><strong>{monitorFailed?t("activityUnavailable"):busy>0?t("actionWorking"):action?.state==="failed"?t("actionFailed"):action?.state==="acknowledged"?t("actionAcknowledged"):t("actionReady")}</strong>{action?.label&&<small>{action.label}</small>}</div>{activeJob&&<div className="operation-job"><span>{t("job")}: {codeLabel(t,activeJob.state)}</span><small>{activeJob.started_at?new Date(activeJob.started_at).toLocaleTimeString():""}</small></div>}{busy>0&&<span className="operation-spinner"/>}</div>{busy>0&&<div className="progress-track" role="status" aria-label={t("loading")}><div/></div>}{error&&<div className="error" role="alert">{t("error")}: {error}</div>}<div className="screen" key={tab+rid}>{tab==="projects"?<><ProjectOverview {...props}/><Projects {...props}/></>:tab==="settings"?<Settings {...props}/>:tab==="about"?<About {...props}/>:!rid?<div className="panel">{t("noProject")}</div>:tab==="workCenter"?<WorkCenter {...props}/>:tab==="files"?<Files {...props}/>:tab==="graph"?<Graph {...props}/>:tab==="functionality"?<Functionality {...props}/>:tab==="versions"?<><ProjectInventory {...props} mode="versions"/><Versions {...props}/></>:tab==="dependencies"||tab==="applications"||tab==="infrastructure"||tab==="configuration"||tab==="manifest"?<ProjectInventory {...props} mode={tab}/>:<Analysis {...props}/>}</div></main></div>
}
createRoot(document.getElementById("root")!).render(<App/>);
