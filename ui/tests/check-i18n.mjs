import fs from "node:fs";
import path from "node:path";
const src=new URL("../src/",import.meta.url);
const raw=fs.readFileSync(new URL("i18n.ts",src),"utf8");
const d=JSON.parse(raw.match(/export const dictionaries=(\{.*\}) as const;/s)[1]);
const keys=Object.keys(d.en).sort().join("|");
for(const [lang,entries] of Object.entries(d)){
 if(Object.keys(entries).sort().join("|")!==keys)throw Error("i18n key mismatch: "+lang);
 for(const [key,value] of Object.entries(entries)){
  if(!value.trim()||/\?{2,}|\uFFFD|^\?$/.test(value))throw Error("Invalid translation: "+lang+"."+key);
 }
}
for(const file of fs.readdirSync(src).filter(x=>x.endsWith(".tsx"))){
 const value=fs.readFileSync(new URL(file,src),"utf8");
 if(/\uFFFD|>\s*\?\s*<|\|\|"\?"|\?\?"\?"|} \? {|> \? {|>\? \{/.test(value))throw Error("Corrupt visible text: "+file);
}
console.log("i18n: "+Object.keys(d).length+" languages, "+Object.keys(d.en).length+" keys; corruption guard passed");
