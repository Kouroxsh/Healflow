"use strict";
const $=id=>document.getElementById(id);
let token, selected, state;
const label=s=>s.replaceAll("_"," ");
const el=(tag,text,cls)=>{let n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n};
const badge=s=>el("span",label(s),"badge "+s);
const detail=(r)=>{
  $("selected-state").replaceChildren(r?badge(r.state):document.createTextNode(""));
  const d=$("detail"); d.replaceChildren();
  if(!r){d.append(el("p","Run a scenario to inspect the execution.","empty"));return}
  d.append(el("h3",label(r.scenario)),el("p","Run "+r.id+" · checkpoint: "+r.checkpoint,"detail-text"));
  if(r.error)d.append(el("p",r.error,"detail-text"));
  let timeline=el("ol",undefined,"timeline");
  for(let event of r.events){let li=el("li");li.append(el("strong",label(event.kind)),el("p",event.detail));timeline.append(li)}
  d.append(timeline);
  if(r.state==="review" && r.proposal){
    d.append(el("h3","Proposed inventory changes"));
    const t=el("table"), body=el("tbody");
    const header=el("tr");for(const h of ["SKU","Price / stock before","Price / stock after"])header.append(el("th",h));body.append(header);
    for(const item of r.proposal){const old=state.inventory.find(x=>x.sku===item.sku);const fmt=x=>x?"$"+(x.price_cents/100).toFixed(2)+" / "+x.stock:"—";const tr=el("tr");for(const value of [item.sku,fmt(old),fmt(item)])tr.append(el("td",value));body.append(tr)}
    t.append(body);let wrap=el("div",undefined,"scroll");wrap.append(t);d.append(wrap);
  }
  const actions={review:[["approve","Approve repair"],["reject","Reject"]],interrupted:[["resume","Resume from checkpoint"]],running:[["resume","Resume"]],completed:[["rollback","Roll back"]] }[r.state]||[];
  let buttons=el("div",undefined,"buttons");
  for(let [action,title] of actions){let b=el("button",title,action==="approve"||action==="resume"?"primary":"secondary");b.addEventListener("click",()=>perform("/api/action",{id:r.id,action}));buttons.append(b)}
  d.append(buttons);
};
function render(){
  const m=$("metrics");m.replaceChildren();
  for(let [title,n] of [["Recent runs",state.runs.length],["Completed",state.runs.filter(r=>r.state==="completed").length],["Awaiting review",state.runs.filter(r=>r.state==="review").length],["Blocked / interrupted",state.runs.filter(r=>["blocked","interrupted"].includes(r.state)).length]]){let div=el("div",undefined,"metric");div.append(el("span",title),el("strong",String(n)));m.append(div)}
  $("run-count").textContent=state.runs.length+" recent";
  if(!state.runs.some(r=>r.id===selected))selected=state.runs[0]?.id;
  let runs=$("runs");runs.replaceChildren();
  if(!state.runs.length)runs.append(el("p","No runs yet.","empty"));
  for(let r of state.runs){let b=el("button",undefined,"run");b.setAttribute("aria-pressed",String(r.id===selected));let left=el("span",label(r.scenario));left.append(el("small",r.id));b.append(left,badge(r.state));b.addEventListener("click",()=>{selected=r.id;render()});runs.append(b)}
  detail(state.runs.find(r=>r.id===selected));
  $("revision").textContent="Revision "+state.revision;
  let inventory=$("inventory");inventory.replaceChildren();
  for(let p of state.inventory){let tr=el("tr");for(let x of [p.sku,(p.price_cents/100).toLocaleString("en-US",{style:"currency",currency:"USD"}),p.stock])tr.append(el("td",String(x)));inventory.append(tr)}
}
async function refresh(){let r=await fetch("/api/state");if(!r.ok)throw Error("Could not load workflow state");state=await r.json();render()}
let busy=false;
async function perform(path,data){if(busy)return;busy=true;$("message").textContent="";try{const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json","X-Demo-Token":token},body:JSON.stringify(data)});const result=await r.json();if(!r.ok)throw Error(result.error||"Request failed");if(result.id)selected=result.id}catch(e){$("message").textContent=e.message}finally{try{await refresh()}catch(e){$("message").textContent=e.message}busy=false}}
$("launch").addEventListener("submit",e=>{e.preventDefault();perform("/api/runs",{scenario:$("scenario").value})});
$("refresh").addEventListener("click",()=>refresh().catch(e=>$("message").textContent=e.message));
(async()=>{try{let r=await fetch("/api/session");if(!r.ok)throw Error("Session unavailable");token=(await r.json()).token;await refresh()}catch(e){$("message").textContent=e.message}})();
