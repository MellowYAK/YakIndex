import React,{useEffect,useState} from "react";
import {createRoot} from "react-dom/client";
import {dictionaries,type Lang,type Key,type T} from "./i18n";
import {call,request,hasToken,setToken,type Data} from "./api";
import {Projects,Files,Graph} from "./structural";
import {Functionality,Versions,Analysis,Settings,About} from "./functional";
import "./style.css";
export type ScreenProps={t:T;rid:string;status:Data;run:<A>(f:()=>Promise<A>)=>Promise<A|undefined>;refresh:()=>Promise<void>;select:(id:string)=>void};
const tabs=["projects","files","graph","functionality","versions","analysis","settings","about"] as const;
function App(){
 const [lang,setLang]=useState<Lang>((localStorage.getItem("yakindex-lang") as Lang)||"en");
 const t:T=k=>(dictionaries[lang]||dictionaries.en)[k];
 const [tab,setTab]=useState<(typeof tabs)[number]>("projects"),[roots,setRoots]=useState<Data[]>([]),[rid,setRid]=useState(""),[status,setStatus]=useState<Data>(null),[busy,setBusy]=useState(0),[error,setError]=useState(""),[connected,setConnected]=useState(hasToken()),[input,setInput]=useState("");
 async function run<A>(f:()=>Promise<A>):Promise<A|undefined>{setBusy(x=>x+1);setError("");try{return await f()}catch(e){setError(String(e));return undefined}finally{setBusy(x=>x-1)}}
 async function refresh(){const list=await run(()=>call("projects_list"));if(!list)return;setRoots(list);const selected=rid&&list.some((r:Data)=>r.id===rid)?rid:list[0]?.id||"";if(selected!==rid)setRid(selected);if(selected){const d=await run(()=>call("project_status",selected));if(d)setStatus(d)}else setStatus(null)}
 useEffect(()=>{document.documentElement.lang=lang;document.documentElement.dir=lang==="he"?"rtl":"ltr";localStorage.setItem("yakindex-lang",lang)},[lang]);
 useEffect(()=>{if(connected)void refresh()},[connected,rid]);
 const props:ScreenProps={t,rid,status,run,refresh,select:setRid};
 if(!connected)return <main className="login"><h1>{t("title")}</h1><p>{t("subtitle")}</p><label>{t("token")}<input data-testid="token-input" type="password" value={input} onChange={e=>setInput(e.target.value)}/></label><button data-testid="connect" onClick={()=>{setToken(input);setConnected(true)}}>{t("connect")}</button></main>;
 return <div className="shell"><aside><div className="brand"><span className="brand-icon">Y</span><div><strong>{t("title")}</strong><small>{t("subtitle")}</small></div></div><nav>{tabs.map((x,i)=><button key={x} data-testid={"nav-"+x} className={tab===x?"active":""} onClick={()=>setTab(x)}><span className="nav-num">{String(i+1).padStart(2,"0")}</span>{t(x)}</button>)}</nav><div className="aside-foot">{t("mcpHint")}</div></aside><main><header><div><h1>{t(tab)}</h1><p>{status?.root?.path||t("noProject")}</p></div><div className="toolbar"><select aria-label={t("selectProject")} data-testid="project-select" value={rid} onChange={e=>setRid(e.target.value)}><option value="">{t("selectProject")}</option>{roots.map(r=><option key={r.id} value={r.id}>{r.path}</option>)}</select><select data-testid="language" aria-label={t("language")} value={lang} onChange={e=>setLang(e.target.value as Lang)}><option value="en">{t("langEn")}</option><option value="he">{t("langHe")}</option><option value="ru">{t("langRu")}</option></select><button data-testid="refresh" className="secondary" onClick={()=>void refresh()}>{t("reload")}</button></div></header>{busy>0&&<div className="loading" role="status">{t("loading")}…</div>}{error&&<div className="error" role="alert">{t("error")}: {error}</div>}<div className="screen" key={tab+rid}>{tab==="projects"?<Projects {...props}/>:tab==="settings"?<Settings {...props}/>:tab==="about"?<About {...props}/>:!rid?<div className="panel">{t("noProject")}</div>:tab==="files"?<Files {...props}/>:tab==="graph"?<Graph {...props}/>:tab==="functionality"?<Functionality {...props}/>:tab==="versions"?<Versions {...props}/>:<Analysis {...props}/>}</div></main></div>
}
createRoot(document.getElementById("root")!).render(<App/>);
