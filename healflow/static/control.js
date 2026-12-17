"use strict";
const $=id=>document.getElementById(id);
let token=null,state=null,timer=null,busy=false,refreshing=false,diffMode="json",generation=0,pendingJob=null;
const pages=["runs","queue","inventory","detail"];
const label=s=>String(s??"").replaceAll("_"," ").replace(/^./,x=>x.toUpperCase());
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=String(text);if(cls)n.className=cls;return n};
const statusName=s=>s==="review"?"Needs review":label(s);
const badge=s=>{const b=el("span",undefined,"status "+s);b.append(el("i"),document.createTextNode(statusName(s)));return b};
const short=id=>String(id).slice(0,12);
const date=t=>new Date(t*1000);
const formatDate=t=>t?date(t).toLocaleString("en-GB",{month:"short",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false}):"—";
const time=t=>t?date(t).toLocaleTimeString("en-GB",{hour12:false}):"—";
const dollars=n=>new Intl.NumberFormat("en-US",{style:"currency",currency:"USD"}).format(n/100);
function route(){const hash=location.hash.slice(1).split("/");return hash[0]==="run"&&hash[1]?{view:"detail",id:hash[1]}:{view:["runs","queue","inventory"].includes(hash[0])?hash[0]:"runs",id:null}}
function go(view,id){if(!pendingJob)notify("");location.hash=view==="detail"?"run/"+id:view;render();window.scrollTo(0,0)}
function notify(text){$("message").textContent=text||"";$("message").hidden=!text}
function theme(value){document.documentElement.dataset.theme=value;$("theme").textContent=value==="dark"?"Light":"Dark";$("theme").setAttribute("aria-label","Switch to "+(value==="dark"?"light":"dark")+" theme");try{localStorage.setItem("healflow-theme",value)}catch{}}
let saved;try{saved=localStorage.getItem("healflow-theme")}catch{}theme(saved==="light"||saved==="dark"?saved:matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light");
$("theme").addEventListener("click",()=>theme(document.documentElement.dataset.theme==="dark"?"light":"dark"));
function charts(){
 const recent=state.runs.slice(0,12).reverse(), values=recent.map(r=>Math.max(0,r.updated-r.created)), max=Math.max(.001,...values), chart=$("activity-chart");
 chart.replaceChildren();chart.setAttribute("aria-label","Elapsed seconds for the recent runs, oldest to newest: "+values.map(v=>v.toFixed(2)).join(", "));
 $("chart-range").textContent=recent.length+" recent · max "+max.toFixed(2)+"s";
 recent.forEach((r,i)=>{const slot=el("div",undefined,"bar-slot");const v=values[i];const bar=el("div",undefined,"bar "+(v?"h"+Math.max(1,Math.round(v/max*10)):"zero h0"));bar.title=label(r.scenario)+" · "+v.toFixed(3)+" s";slot.append(bar);chart.append(slot)});
 if(!recent.length)chart.append(el("span","No executions yet","muted"));
 $("activity-axis").replaceChildren(...["Oldest","Newest"].map(x=>el("span",x)));
 const groups=[["Completed",["completed"]],["Review",["review"]],["Blocked / interrupted",["blocked","interrupted"]],["Other",["running","rolled_back"]]];
 const dist=$("distribution"),legend=$("state-legend");dist.replaceChildren();legend.replaceChildren();
 groups.forEach(([name,states],i)=>{const n=state.runs.filter(r=>states.includes(r.state)).length;for(let j=0;j<n;j++)dist.append(el("span",undefined,"group"+i));const item=el("div",undefined,"legend-item");item.append(el("span",undefined,"swatch"),el("span",name),el("strong",n));legend.append(item)});
}
function renderRuns(){
 $("run-subtitle").textContent=state.runs.length+" recent executions · "+state.runs.filter(r=>r.state==="review").length+" awaiting review";
 $("new-run").hidden=!state.demo_enabled||state.role==="viewer";
 charts();const term=$("search").value.trim().toLowerCase(), filter=$("state-filter").value;
 const runs=state.runs.filter(r=>(!filter||r.state===filter)&&(!term||[r.id,r.scenario,r.state,r.checkpoint].some(x=>String(x).toLowerCase().includes(term))));
 $("run-count").textContent=runs.length+" of "+state.runs.length+" runs";
 const tbody=$("runs");tbody.replaceChildren();$("empty-runs").hidden=!!runs.length;
 for(const r of runs){
  const tr=el("tr"), name=el("td"), button=el("button",label(r.scenario),"workflow-link");button.type="button";button.addEventListener("click",e=>{e.stopPropagation();go("detail",r.id)});name.append(button,el("span",short(r.id),"run-id"));tr.append(name);
  const st=el("td");st.append(badge(r.state));tr.append(st,el("td",label(r.checkpoint),"mono"),el("td",formatDate(r.created)),el("td",r.events.length,"right mono"),el("td","↗","open-arrow"));tr.addEventListener("click",()=>go("detail",r.id));tbody.append(tr);
 }
}
function allowed(r){if(state.role==="viewer")return[];if(state.role==="operator")return["running","interrupted"].includes(r.state)?[["resume","Resume"]]:[];return ({review:[["approve","Approve repair"],["reject","Reject"]],interrupted:[["resume","Resume from checkpoint"]],running:[["resume","Resume"]],completed:[["rollback","Roll back"]]})[r.state]||[]}
function renderDiff(r){
 $("diff-section").hidden=r.state!=="review"||!r.proposal;
 if($("diff-section").hidden)return;
 const box=$("diff-content");box.replaceChildren();
 $("diff-json").classList.toggle("active",diffMode==="json");$("diff-json").setAttribute("aria-pressed",String(diffMode==="json"));$("diff-table").classList.toggle("active",diffMode==="table");$("diff-table").setAttribute("aria-pressed",String(diffMode==="table"));
 const before=state.inventory.slice().sort((a,b)=>a.sku.localeCompare(b.sku)),after=r.proposal.slice().sort((a,b)=>a.sku.localeCompare(b.sku));
 if(diffMode==="table"){
  const t=el("table"),h=el("thead"),tr=el("tr");for(const v of ["SKU","Current price","Proposed price","Current stock","Proposed stock"])tr.append(el("th",v));h.append(tr);t.append(h);const b=el("tbody");
  for(const item of after){const old=before.find(x=>x.sku===item.sku);const row=el("tr");for(const v of [item.sku,old?dollars(old.price_cents):"—",dollars(item.price_cents),old?.stock??"—",item.stock])row.append(el("td",v));b.append(row)}t.append(b);const wrap=el("div",undefined,"table-scroll");wrap.append(t);box.append(wrap);return;
 }
 const stable=rows=>JSON.stringify(rows.map(x=>({sku:x.sku,price_cents:x.price_cents,stock:x.stock})),null,2).split("\n");
 const oldLines=stable(before),newLines=stable(after),grid=el("div",undefined,"diff-grid");
 for(const [title,lines,other,sign] of [["Current inventory",oldLines,newLines,"−"],["Proposed repair",newLines,oldLines,"+"]]){
  const pane=el("div",undefined,"diff-pane");pane.append(el("div",title,"diff-title"));const code=el("div",undefined,"diff-code");
  lines.forEach((line,i)=>{const changed=line!==other[i],entry=el("div",undefined,"diff-line"+(changed?" changed":""));entry.append(el("span",i+1,"line-num"),el("span",changed?sign:" "),el("span",line));code.append(entry)});pane.append(code);grid.append(pane)
 }box.append(grid)
}
function renderDetail(id){
 const r=state.runs.find(x=>x.id===id);
 $("detail-crumb").textContent=short(id);$("run-title").textContent=r?label(r.scenario):"Run unavailable";$("run-meta").textContent=r?r.id:"Waiting for the run to become available";$("selected-state").replaceChildren(...(r?[badge(r.state)]:[]));$("actions").replaceChildren();$("detail").replaceChildren();$("metadata").replaceChildren();$("event-count").textContent=r?r.events.length+" events":"";$("run-error").hidden=!r?.error;$("diff-section").hidden=true;
 if(!r)return;
 for(const [action,title] of allowed(r)){const b=el("button",title,action==="approve"||action==="resume"?"primary":"pill");b.disabled=busy||state.jobs.some(j=>j.run_id===r.id&&["queued","running"].includes(j.state));b.addEventListener("click",()=>perform("/v1/runs/"+r.id+"/commands",{action}));$("actions").append(b)}
 for(const event of r.events){const line=el("div",undefined,"log-row");line.append(el("span",time(event.at),"log-time"),el("span",label(event.kind),"log-type"),el("span",event.detail,"log-detail"));$("detail").append(line)}
 for(const [name,value] of [["Run ID",r.id],["Checkpoint",r.checkpoint],["Schema",r.version||"—"],["Started",formatDate(r.created)],["Updated",formatDate(r.updated)]]){$("metadata").append(el("dt",name),el("dd",value,name==="Run ID"?"mono":""))}
 if(r.error){$("run-error").replaceChildren(el("strong","Error"),el("span",r.error))}
 renderDiff(r)
}
function renderQueue(){
 const list=$("jobs");list.replaceChildren();$("empty-jobs").hidden=!!state.jobs.length;$("queue-count").textContent=state.jobs.length+" recent commands";
 $("queue-summary").replaceChildren();for(const [kind,count] of Object.entries(state.queue)){const chip=el("span");chip.append(el("b",count),document.createTextNode(label(kind)));$("queue-summary").append(chip)}
 for(const j of state.jobs){const tr=el("tr"),r=el("td"),link=el("button",short(j.run_id),"workflow-link mono");link.addEventListener("click",()=>go("detail",j.run_id));r.append(link);const st=el("td");st.append(badge(j.state));if(j.error)st.append(el("div",j.error,"muted"));tr.append(el("td",label(j.action)),r,el("td",j.actor),el("td",j.attempts,"mono"),st);list.append(tr)}
}
function renderInventory(){$("revision").textContent=state.inventory.length+" products · Revision "+state.revision;const list=$("inventory");list.replaceChildren();for(const p of state.inventory){const tr=el("tr");tr.append(el("td",p.sku,"mono"),el("td",dollars(p.price_cents),"mono"),el("td",p.stock,"mono"));list.append(tr)}}
function render(){
 if(!state)return;const {view,id}=route();$("access").textContent=state.role;
 for(const page of pages)$(page+"-page").hidden=page!==view;
 $("view-label").textContent=({runs:"Runs",detail:"Runs",queue:"Command queue",inventory:"Inventory"})[view];
 document.querySelectorAll("[data-view]").forEach(b=>{if(b.dataset.view===(view==="detail"?"runs":view))b.setAttribute("aria-current","page");else b.removeAttribute("aria-current")});
 if(view==="runs")renderRuns();if(view==="detail")renderDetail(id);if(view==="queue")renderQueue();if(view==="inventory")renderInventory();
}
async function refresh(){
 if(refreshing||!token)return;refreshing=true;const epoch=generation;
 try{const r=await fetch("/v1/state",{headers:{"Authorization":"Bearer "+token}});if(epoch!==generation)return;if(!r.ok)throw Error(r.status===401?"Invalid access key":r.status===429?"Rate limit reached":"Could not load workflow state");state=await r.json();if(epoch!==generation)return;if(pendingJob){const job=state.jobs.find(j=>j.id===pendingJob);if(job?.state==="completed"){pendingJob=null;notify("")}else if(job?.state==="dead"){pendingJob=null;notify(job.error||"Command failed")}}document.querySelector(".connection").classList.remove("offline");$("connection-text").textContent="Connected";render()}catch(e){document.querySelector(".connection").classList.add("offline");$("connection-text").textContent="Offline";throw e}finally{refreshing=false}
}
async function perform(path,data){
 if(busy||!token)return;busy=true;notify("");render();const epoch=generation;
 try{const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json","Authorization":"Bearer "+token,"Idempotency-Key":crypto.randomUUID()},body:JSON.stringify(data)});const result=await r.json();if(epoch!==generation)return;if(!r.ok)throw Error(typeof result.detail==="string"?result.detail:"Request failed");pendingJob=result.id;notify("Command queued · "+short(result.id));if(path==="/v1/scenarios")go("detail",result.run_id);await refresh()}catch(e){if(epoch===generation)notify(e.message)}finally{busy=false;render()}
}
$("auth").addEventListener("submit",async e=>{e.preventDefault();generation++;token=$("key").value;$("key").value="";$("login-error").textContent="";try{await refresh();$("login").hidden=true;$("console").hidden=false;$("logout").hidden=false;$("access").hidden=false;$("workspace-nav").hidden=false;$("connection").hidden=false;clearInterval(timer);timer=setInterval(()=>{if(!busy&&!document.hidden)refresh().catch(e=>notify(e.message))},2500)}catch(e){token=null;$("login-error").textContent=e.message}});
$("logout").addEventListener("click",()=>{clearInterval(timer);generation++;token=null;state=null;pendingJob=null;$("console").hidden=true;$("login").hidden=false;$("logout").hidden=true;$("access").hidden=true;$("workspace-nav").hidden=true;$("connection").hidden=true;closeViewMenu();$("run-dialog").close();notify("");location.hash=""});
$("new-run").addEventListener("click",()=>$("run-dialog").showModal());$("close-dialog").addEventListener("click",()=>$("run-dialog").close());$("cancel-run").addEventListener("click",()=>$("run-dialog").close());
$("launch").addEventListener("submit",e=>{e.preventDefault();$("run-dialog").close();perform("/v1/scenarios",{scenario:$("scenario").value})});
$("refresh").addEventListener("click",()=>refresh().catch(e=>notify(e.message)));
$("home").addEventListener("click",()=>go("runs"));$("back-runs").addEventListener("click",()=>go("runs"));
function closeViewMenu(focus=false){$("view-menu").hidden=true;$("view-trigger").setAttribute("aria-expanded","false");if(focus)$("view-trigger").focus()}
$("view-trigger").addEventListener("click",()=>{const open=$("view-menu").hidden;$("view-menu").hidden=!open;$("view-trigger").setAttribute("aria-expanded",String(open));if(open)$("view-menu").querySelector('[aria-current="page"]')?.focus()});
document.querySelectorAll("[data-view]").forEach(b=>b.addEventListener("click",()=>{closeViewMenu();go(b.dataset.view);$("view-trigger").focus()}));
document.addEventListener("click",e=>{if(!e.target.closest(".view-switch"))closeViewMenu()});
document.addEventListener("keydown",e=>{if(e.key==="Escape"&&!$("view-menu").hidden)closeViewMenu(true)});
$("search").addEventListener("input",()=>state&&renderRuns());$("state-filter").addEventListener("change",()=>state&&renderRuns());
$("diff-json").addEventListener("click",()=>{diffMode="json";render()});$("diff-table").addEventListener("click",()=>{diffMode="table";render()});
window.addEventListener("hashchange",render);
