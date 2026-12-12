export type Data=any;
let token=new URLSearchParams(location.hash.slice(1)).get("token")||sessionStorage.getItem("yakindex-token")||"";
if(location.hash){history.replaceState(null,"",location.pathname+location.search);if(token)sessionStorage.setItem("yakindex-token",token)}
export const hasToken=()=>!!token;
export function setToken(v:string){token=v;sessionStorage.setItem("yakindex-token",v)}
export async function request(path:string,body?:Data){const r=await fetch("/api/v1/"+path,{method:body===undefined?"GET":"POST",headers:{"Authorization":"Bearer "+token,"Content-Type":"application/json"},body:body===undefined?undefined:JSON.stringify(body)});const data=await r.json();if(!r.ok||data.status==="error")throw Error(data.errors?.join("; ")||data.detail||data.error||String(r.status));return data.data??data}
export const call=(op:string,root_id?:string,args:Data={})=>request("call/"+op,{root_id,args});
