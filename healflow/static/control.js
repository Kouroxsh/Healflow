"use strict";
const $=id=>document.getElementById(id);
let token, selected, state, timer;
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
  const actions=state.role==="viewer"?[]:state.role==="operator"?(r.state==="interrupted"||r.state==="running"?[["resume","Resume"]]:[]):({review:[["approve","Approve repair"],["reject","Reject"]],interrupted:[["resume","Resume from checkpoint"]],running:[["resume","Resume"]],completed:[["rollback","Roll back"]] }[r.state]||[]);
  let buttons=el("div",undefined,"buttons");
  for(let [action,title] of actions){let b=el("button",title,action==="approve"||action==="resume"?"primary":"secondary");b.addEventListener("click",()=>perform("/v1/runs/"+r.id+"/commands",{action}));buttons.append(b)}
  d.append(buttons);
};
function render(){
  $("access").textContent=state.role; $("scenario-panel").hidden=!state.demo_enabled||state.role==="viewer";
  const m=$("metrics");m.replaceChildren();
  for(let [title,n] of [["Queued",state.queue.queued],["Running",state.queue.running],["Awaiting review",state.runs.filter(r=>r.state==="review").length],["Dead jobs",state.queue.dead]]){let div=el("div",undefined,"metric");div.append(el("span",title),el("strong",String(n)));m.append(div)}
  $("run-count").textContent=state.runs.length+" recent";
  if(!state.runs.some(r=>r.id===selected))selected=state.runs[0]?.id;
  let runs=$("runs");runs.replaceChildren();
  if(!state.runs.length)runs.append(el("p","No runs yet.","empty"));
  for(let r of state.runs){let b=el("button",undefined,"run");b.setAttribute("aria-pressed",String(r.id===selected));let left=el("span",label(r.scenario));left.append(el("small",r.id));b.append(left,badge(r.state));b.addEventListener("click",()=>{selected=r.id;render()});runs.append(b)}
  detail(state.runs.find(r=>r.id===selected));
  let jobs=$("jobs");jobs.replaceChildren();$("queue-count").textContent=state.jobs.length+" recent";
  for(let j of state.jobs){let tr=el("tr");for(const value of [label(j.action),j.run_id.slice(0,12),j.actor,j.attempts])tr.append(el("td",String(value)));let status=el("td");status.append(badge(j.state));if(j.error)status.append(el("p",j.error,"detail-text"));tr.append(status);jobs.append(tr)}
  $("revision").textContent="Revision "+state.revision;
  let inventory=$("inventory");inventory.replaceChildren();
  for(let p of state.inventory){let tr=el("tr");for(let x of [p.sku,(p.price_cents/100).toLocaleString("en-US",{style:"currency",currency:"USD"}),p.stock])tr.append(el("td",String(x)));inventory.append(tr)}
}
async function refresh(){let r=await fetch("/v1/state",{headers:{"Authorization":"Bearer "+token}});if(!r.ok)throw Error(r.status===401?"Invalid access key":"Could not load workflow state");state=await r.json();render()}
let busy=false;
async function perform(path,data){if(busy)return;busy=true;$("message").textContent="";try{const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json","Authorization":"Bearer "+token,"Idempotency-Key":crypto.randomUUID()},body:JSON.stringify(data)});const result=await r.json();if(!r.ok)throw Error(result.detail||"Request failed");selected=result.run_id;$("message").textContent="Command queued: "+result.id.slice(0,12)}catch(e){$("message").textContent=e.message}finally{try{await refresh()}catch(e){$("message").textContent=e.message}busy=false}}
$("launch").addEventListener("submit",e=>{e.preventDefault();perform("/v1/scenarios",{scenario:$("scenario").value})});
$("refresh").addEventListener("click",()=>refresh().catch(e=>$("message").textContent=e.message));
$("auth").addEventListener("submit",async e=>{e.preventDefault();token=$("key").value;$("key").value="";try{await refresh();$("login").hidden=true;$("console").hidden=false;$("refresh").hidden=false;$("message").textContent="";clearInterval(timer);timer=setInterval(()=>{if(!busy)refresh().catch(e=>$("message").textContent=e.message)},2500)}catch(e){token=null;$("message").textContent=e.message}});
$("logout").addEventListener("click",()=>{clearInterval(timer);token=null;state=null;selected=null;$("console").hidden=true;$("login").hidden=false;$("refresh").hidden=true;$("access").textContent="Locked";$("message").textContent=""});
