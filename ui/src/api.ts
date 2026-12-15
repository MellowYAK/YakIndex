export type Data=any;
let token=new URLSearchParams(location.hash.slice(1)).get("token")||sessionStorage.getItem("yakindex-token")||"";
if(location.hash){history.replaceState(null,"",location.pathname+location.search);if(token)sessionStorage.setItem("yakindex-token",token)}
export const hasToken=()=>!!token;
export function setToken(v:string){token=v;sessionEpoch++;inflight.clear();if(v)sessionStorage.setItem("yakindex-token",v);else sessionStorage.removeItem("yakindex-token")}
export class ApiError extends Error{constructor(message:string,public status:number){super(message)}}
let sessionEpoch=0;
const inflight=new Map<string,Promise<Data>>();
export function request(path:string,body?:Data):Promise<Data>{
 const method=body===undefined?"GET":"POST",encoded=body===undefined?undefined:JSON.stringify(body),key=sessionEpoch+":"+method+":"+path+":"+encoded;
 const prior=inflight.get(key);if(prior)return prior;
 const task=(async()=>{const r=await fetch("/api/v1/"+path,{method,headers:{"Authorization":"Bearer "+token,"Content-Type":"application/json"},body:encoded});let data:Data;try{data=await r.json()}catch{throw new ApiError(r.status===401?"AUTH_REQUIRED":"INVALID_SERVER_RESPONSE",r.status)}if(!r.ok||data.status==="error")throw new ApiError((r.status===401?"AUTH_REQUIRED":data.error_code||data.errors?.join("; ")||data.detail||data.error||String(r.status))+(data.request_id?" ["+data.request_id+"]":""),r.status);return data.data??data})();
 inflight.set(key,task);void task.then(()=>inflight.delete(key),()=>inflight.delete(key));return task;
}
export const call=(op:string,root_id?:string,args:Data={})=>request("call/"+op,{root_id,args});
