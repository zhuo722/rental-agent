/* Lumen agent workspace: a full-screen map with the conversation and the results floating over it.
   All logic lives in the Python ChatAgent; this file renders it, in 中文 or English (I18N).
   Exposes window.App for the landing page. */
"use strict";
I18N.apply();
const t = (k, v) => I18N.t(k, v);
window.lumenData = fetch("/api/landing?lang=" + I18N.lang).then(r => r.json()).catch(() => null);

(() => {
/* ================================================================ icons */
const P = {
  send:'<path d="M12 19V5"/><path d="m5 12 7-7 7 7"/>', check:'<path d="M20 6 9 17l-5-5"/>', x:'<path d="M18 6 6 18M6 6l12 12"/>',
  chev:'<path d="m6 9 6 6 6-6"/>', left:'<path d="m15 18-6-6 6-6"/>', right:'<path d="m9 18 6-6-6-6"/>',
  shield:'<path d="M12 3 4.5 6v6c0 4.5 3.2 7.7 7.5 9 4.3-1.3 7.5-4.5 7.5-9V6z"/><path d="m9 12 2 2 4-4"/>',
  shieldx:'<path d="M12 3 4.5 6v6c0 4.5 3.2 7.7 7.5 9 4.3-1.3 7.5-4.5 7.5-9V6z"/><path d="m9.5 9.5 5 5m0-5-5 5"/>',
  spark:'<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6"/>',
  brain:'<path d="M9 4a3 3 0 0 0-3 3 3 3 0 0 0-2 5 3 3 0 0 0 2 5 3 3 0 0 0 3 3h0a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2z"/><path d="M15 4a3 3 0 0 1 3 3 3 3 0 0 1 2 5 3 3 0 0 1-2 5 3 3 0 0 1-3 3 2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z"/>',
  train:'<rect x="5" y="3" width="14" height="14" rx="3"/><path d="M5 11h14M9 21l-2-4M15 21l2-4"/>',
  walk:'<circle cx="13" cy="4" r="1.6"/><path d="m9 21 3-7 3 3v4M7 11l4-3 3 2 3 1"/><path d="m12 14-1-6"/>',
  case:'<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M9 7V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2M3 13h18"/>',
  file:'<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/>',
  map:'<path d="M9 4 3 6v14l6-2 6 2 6-2V4l-6 2z"/><path d="M9 4v14M15 6v14"/>',
  msg:'<path d="M21 12a8 8 0 0 1-11.8 7L4 20l1.1-4.6A8 8 0 1 1 21 12z"/>',
  mem:'<path d="M12 3a7 7 0 0 0-4 12.7V19h8v-3.3A7 7 0 0 0 12 3z"/><path d="M9.5 21h5"/>',
  act:'<path d="M3 12h4l3 8 4-16 3 8h4"/>', chart:'<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  alert:'<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
  undo:'<path d="M9 14 4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-1"/>', ext:'<path d="M14 4h6v6M20 4l-9 9"/><path d="M19 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h5"/>',
  home:'<path d="M3 11.5 12 4l9 7.5"/><path d="M5 10v10h14V10"/>', clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  user:'<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>', pen:'<path d="M4 20h4L19 9l-4-4L4 16z"/>',
  building:'<rect x="5" y="3" width="14" height="18" rx="1.5"/><path d="M9 7h2M13 7h2M9 11h2M13 11h2M9 15h2M13 15h2M11 21v-3h2v3"/>',
  db:'<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
  wa:'<path d="M20.5 3.5A11 11 0 0 0 3.2 17.4L2 22l4.7-1.2A11 11 0 0 0 20.5 3.5z"/>'
};
const ic = (n, cls="") => `<svg class="${cls}" viewBox="0 0 24 24">${P[n]||""}</svg>`;

/* ================================================================ helpers */
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt$ = v => v == null ? "—" : "$" + Number(v).toLocaleString("en-US");
const fmtN = v => Number(v||0).toLocaleString("en-US");
const pct = v => v==null ? "—" : (typeof v==="number" && v<=1 ? Math.round(v*100)+"%" : v);
const hhmm = iso => { const d=new Date(iso); return isNaN(d) ? "" : d.toLocaleTimeString(I18N.lang==="zh"?"zh-CN":"en-SG",{hour:"2-digit",minute:"2-digit",hour12:false}); };
const mrtName = s => String(s||"").replace(/\s*\(.*\)$/,"").replace(/\s+mrt station$/i,"");
const anchorName = n => String(n||"").replace(/ Mrt Station.*$/i, m => " MRT").replace(/^(.*) MRT$/, (m,a)=>t("req.mrt",{name:a}));
const LINE = {EW:"#009645",CG:"#009645",NS:"#d42e12",NE:"#9900aa",CC:"#fa9e0d",CE:"#fa9e0d",DT:"#005ec4",TE:"#9d5b25",BP:"#748477",SE:"#748477",PE:"#748477"};
const DEF_W = {commute:20,walk:15,built:15,rent:10,pet:10,avail:6,size:5,area:4,fresh:3};
const SRC = {srx:"SRX",propertyguru:"PropertyGuru",edgeprop:"EdgeProp",xiaohongshu:"小红书 / Xiaohongshu",carousell:"Carousell"};
const REASONS = ["","too_expensive","too_far","too_old","too_small","bad_area","bad_layout","pet_risk","other"];
const typeName = c => t("type."+(c||"unknown"));
const flagInfo = f => { const k="flag."+f, kind={"pet:ask":"warn","unit_kind:unknown":"warn","unit_kind:suspicious":"bad","unit_kind:locked_rooms":"bad","commute:estimate_near_limit":"warn","commute:no_mrt":"warn","risk.injection":"bad","risk.discrimination":"bad","risk.fraud":"bad"}[f]||""; return [I18N.has(k)?t(k):f, kind]; };
const disp = e => (I18N.lang==="en" && e.display_en) ? e.display_en : e.display;
let S = {sid:null, cards:[], dec:{}, drafts:[], draftState:{}, sel:null, hot:null, results:null, profile:null, req:null, view:"list", busy:false, listScroll:0};

async function api(path, body){
  if(body) body = {...body, lang: I18N.lang};
  const r = await fetch(path, body ? {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)} : {});
  if(!r.ok) throw new Error((await r.text()).slice(0,200)); return r.json();
}

/* ================================================================ chat thread */
function mdLite(s){
  return String(s).split("```").map((p,i)=> i%2 ? `<pre>${esc(p.replace(/^\n/,""))}</pre>` :
    p.split("\n").map(l=>{
      const L = esc(l).replace(/\*\*(.+?)\*\*/g,"<b>$1</b>");
      if(/^\s*[-+]\s/.test(l)) return `<div class="li"><i>•</i><span>${L.replace(/^\s*[-+]\s/,"")}</span></div>`;
      if(/^\s*!\s/.test(l)) return `<div class="li"><i>!</i><span>${L.replace(/^\s*!\s/,"")}</span></div>`;
      return l.trim() ? `<div>${L}</div>` : `<div style="height:6px"></div>`;
    }).join("")).join("");
}
function scrollThread(){ const th=$("#thread"); th.scrollTop=th.scrollHeight; }
function addUser(s){ const d=document.createElement("div"); d.className="turn u"; d.innerHTML=`<div class="bubble">${esc(s)}</div>`; $("#thread").append(d); scrollThread(); return d; }
function addAgent(html){ const d=document.createElement("div"); d.className="turn a"; d.innerHTML=`<div class="ava"></div><div class="body">${html}</div>`; $("#thread").append(d); scrollThread(); return d; }

function renderReply(r){
  let html;
  if(r.kind==="blocked") html=`<div class="blockcard">${ic("shieldx")}<div><b>${t("blocked")}</b><div>${esc(r.text)}</div></div></div>`;
  else if(r.data?.results?.cards) html=resultsSummary(r);
  else if(r.kind==="drafts" && r.data?.drafts) html=draftsSummary(r.data.drafts);
  else if(r.data?.rag) html=ragAnswer(r);
  else if(r.data?.clarify?.questions?.length) html=clarifyForm(r.data.clarify);
  else if(r.kind==="clarify" && /^(还差|Still need|I still need)/i.test(r.text)) html=clarifyForm(parseClarify(r.text));
  else html=`<div class="text">${mdLite(r.text)}</div>`;
  if((r.kind==="clarify"||r.kind==="clarify_intent") && !html.includes('class="clar"')){
    const opts=[...String(r.text).matchAll(/\[([^\]]{1,24})\]/g)].map(m=>m[1]).filter(o=>!/^(自己填|Other)$/i.test(o));
    if(opts.length) html+=`<div class="opts">${opts.map(o=>`<button class="opt" data-say="${esc(o)}">${esc(o)}</button>`).join("")}</div>`;
  }
  if(r.kind==="drafts") html+=`<div class="opts"><button class="opt" data-tab="msgs">${t("opt.review")}</button></div>`;
  if(r.kind==="approved_1" && (r.data?.kept||[]).length) html+=`<div class="opts"><button class="opt" data-say="${esc(t("opt.contact"))}">${t("opt.contact")}</button><button class="opt ghost" data-tab="mem">${t("opt.learned")}</button></div>`;
  const el=addAgent(html+`<div class="run"><button>${ic("act")}<span>${t("run.title")}</span><span class="meta">${t("run.loading")}</span>${ic("chev","chev")}</button><div class="steps"></div></div>`);
  el.querySelectorAll("[data-say]").forEach(b=>b.onclick=()=>send(b.dataset.say));
  el.querySelectorAll("[data-tab]").forEach(b=>b.onclick=()=>tab(b.dataset.tab));
  const form=el.querySelector(".clar"); if(form) bindClarify(form);
  const run=el.querySelector(".run"); run.querySelector("button").onclick=()=>run.classList.toggle("open");
  if(r.data?.trace_id) loadRun(run,r.data.trace_id); else run.remove();
}
function resultsSummary(r){
  const res=r.data.results, f=res.funnel||[], first=f.length?f[0].before:0, top=res.cards.slice(0,3);
  if(!res.cards.length) return `<div class="text">${t("res.none",{n:fmtN(first)})}</div>
    ${res.relax?.length?`<div class="summary">${res.relax.map(o=>`<div class="row"><span>${esc(o.label)}</span><span class="num" style="color:var(--green)">${t("res.relaxMore",{n:o.added})}</span></div>`).join("")}</div>
    <div class="text muted" style="margin-top:8px">${t("res.yourCall")}</div>`:`<div class="text muted" style="margin-top:6px">${t("res.tryRelax")}</div>`}`;
  const lead=(r.text.split("\n").find(l=>/^(已按你的说法|Based on what you said|Using what you said)/i.test(l))||"");
  return `<div class="text">${lead?`<div style="margin-bottom:6px">${esc(lead)}</div>`:""}${t("res.found",{n:fmtN(first),c:fmtN(res.candidates),k:res.cards.length})}</div>
    <div class="summary">${top.map(c=>`<div class="row"><span><b>${c.rank}.</b> ${esc(c.name)}</span><span class="num">${fmt$(c.rent)} · ${t("res.pts",{n:c.score})}</span></div>`).join("")}</div>
    ${res.relax?.length?`<div class="text" style="margin-top:8px;color:var(--accentDeep)">${t("res.few",{n:res.relax.length})}</div>`:""}
    <div class="text muted" style="margin-top:8px">${t("res.next")}</div>`;
}
function draftsSummary(ds){
  return `<div class="text">${t("dr.lead",{n:ds.length})}</div>
    <div class="summary">${ds.map(d=>`<div class="row"><span><b>${d.n}.</b> ${esc(d.name)}</span><span class="muted">${d.blocked?`<span class="chip bad">${t("dr.blocked")}</span>`:t("dr.qs",{n:(d.questions||[]).length})}</span></div>`).join("")}</div>`;
}
function ragAnswer(r){
  const cites=r.data.rag.citations||[], host=u=>{ try{ return new URL(u).hostname.replace(/^www\./,""); }catch(_){ return ""; } };
  const body=mdLite(r.text.split(/\n\n(?:来源|Sources?)[:：]/)[0]).replace(/\[(\d+)\]/g,(m,n)=>`<sup class="cite">${n}</sup>`);
  return `<div class="text">${body}</div>${cites.length?`<div class="cites">${cites.map(c=>`<a class="citecard" ${c.url?`href="${esc(c.url)}" target="_blank" rel="noopener"`:""} title="${esc(c.quote||"")}"><span class="n">${c.n}</span><span class="t">${esc(c.title)}</span>${c.url?`<span class="d">${esc(host(c.url))}</span>`:""}</a>`).join("")}</div>`:""}`;
}
/* clarification: structured questions from the backend (data.clarify); text parsing only as a fallback */
function parseClarify(text){
  const lines=String(text).split("\n"), qs=[], rest=[];
  lines.slice(1).forEach(l=>{ const m=l.match(/^\d+\.\s*(.+)$/); if(!m){ if(l.trim()) rest.push(l.trim()); return; }
    const all=[...m[1].matchAll(/\[([^\]]+)\]/g)].map(x=>x[1]), q=m[1].replace(/\s*\[[^\]]+\]/g,"").trim();
    const ans=o=>/月租|预算/.test(q)?`月租最多 ${o}`:/入住/.test(q)?`${o}入住`:/rent|budget/i.test(q)?`max ${o}`:/move/i.test(q)?`move in ${o}`:o;
    qs.push({q, options:all.filter(o=>!/^(自己填|Other)$/i.test(o)).map(o=>({label:o,answer:ans(o)})), free:all.some(o=>/^(自己填|Other)$/i.test(o))||!all.length,
      free_prefix:/月租|预算/.test(q)?"月租最多 ":/rent|budget/i.test(q)?"max ":""}); });
  return {title:lines[0], questions:qs, note:rest.join(" ")};
}
const freeBtn=q=>`<button class="opt ghost" data-free="${esc(q.free_prefix||"")}" data-suffix="${esc(q.free_suffix||"")}">${esc(q.free_label||t("cl.other"))}</button>`;
function clarifyForm(c){
  return `<div class="text"><b>${esc(c.title)}</b></div><div class="clar" data-join="${esc(c.join||"")}">${c.questions.map((q,i)=>`<div class="cq"><div class="cqq"><span class="cqn">${i+1}</span><span>${esc(q.q)}</span></div>
    ${q.options?.length?`<div class="opts">${q.options.map(o=>`<button class="opt" data-q="${i}" data-ans="${esc(o.answer||o.label)}">${esc(o.label)}</button>`).join("")}${q.free?freeBtn(q):""}</div>`
      :`<div class="cqhint">${t("cl.typeHint")}</div>${q.free&&q.free_prefix?`<div class="opts">${freeBtn(q)}</div>`:""}`}</div>`).join("")}
    <div class="clarf"><button class="btn brand" data-sendsel disabled>${ic("send")}${t("cl.send")}</button><span>${t("cl.orType")}</span></div></div>
    ${c.note?`<div class="text muted" style="font-size:12.5px;margin-top:6px">${esc(c.note)}</div>`:""}`;
}
function bindClarify(form){
  const pick={};
  form.querySelectorAll("[data-q]").forEach(b=>b.onclick=()=>{ const i=b.dataset.q; pick[i]=pick[i]===b?null:b;
    form.querySelectorAll(`[data-q="${i}"]`).forEach(x=>x.classList.toggle("on",x===pick[i]));
    form.querySelector("[data-sendsel]").disabled=!Object.values(pick).some(Boolean); });
  form.querySelectorAll("[data-free]").forEach(b=>b.onclick=()=>{ const ta=$("#input"); ta.value=b.dataset.free||""; ta.focus(); autosize();
    S.freeFill={prefix:b.dataset.free||"", suffix:b.dataset.suffix||""}; });
  form.querySelector("[data-sendsel]").onclick=()=>{ const parts=Object.keys(pick).sort().map(k=>pick[k]).filter(Boolean).map(b=>b.dataset.ans);
    if(!parts.length) return; form.querySelectorAll("button").forEach(b=>b.disabled=true); send(parts.join(form.dataset.join||(I18N.lang==="zh"?"，":"; "))); };
}

/* run timeline: one row per step, parallel LLM calls grouped, indented by call depth */
function stepInfo(e){
  const n=e.name, k=e.kind, a=e.actor, key=s=>I18N.has(s)?t(s):null;
  if(k==="guardrail") return {icon:e.status==="blocked"?"shieldx":"shield", label:key("guard."+(e.guardrail?.check||""))||t("guard.other",{x:e.guardrail?.check||n}), tag:e.status==="blocked"?["block",t("tag.block")]:["guard",t("tag.pass")]};
  if(k==="llm_call") return {icon:"brain", label:key("llm."+n.split(":")[0])||("Gemini · "+n), tag:e.attrs?.cached?["cache",t("tag.cache")]:["llm",(e.model||"LLM").replace("gemini-","")]};
  if(k==="intent") return {icon:"brain", label:t("st.intent")+String(e.output_digest||"").replace(/[\[\]"']/g,""), tag:null};
  if(k==="agent_call") return {icon:a.includes("geo")?"map":"file", label:key("ag."+n)||n, tag:["tool",a.replace("_agent"," agent")]};
  if(k==="tool_call") return {icon:"msg", label:n==="outbox_send"?t("st.outbox"):n, tag:e.status==="blocked"?["block",t("tag.refused")]:["tool",t("tag.tool")]};
  if(k==="approval_request") return {icon:"user", label:t("st.askAppr")+(n==="shortlist"?t("st.shortlist"):t("st.sendAppr")), tag:["warn",t("tag.wait")]};
  if(k==="approval_event") return {icon:"check", label:n==="relax"?t("st.relax")+(e.attrs?.option||""):(n==="shortlist"?t("st.a1"):n==="send_message"?t("st.a2"):"")+t("st.decision")+(key("dec."+e.attrs?.decision)||e.attrs?.decision||n), tag:null};
  if(k==="learn_update") return {icon:"mem", label:t("st.learn"), tag:["guard","v"+(e.attrs?.version??"")]};
  return {icon:"spark", label:key("step."+n)||n, tag:null};
}
const fmtMs=ms=>ms>=1000?(ms/1000).toFixed(1)+"s":Math.round(ms)+"ms";
function stepKey(e){
  if(e.kind==="llm_call") return "llm:"+e.name.split(":")[0];
  if(e.kind==="guardrail"&&e.status!=="blocked") return "g:"+e.actor+":"+(e.guardrail?.check||e.name);
  if(e.kind==="approval_event") return "ap:"+e.name+":"+(e.attrs?.decision||"");
  return null;
}
function groupSteps(ev){
  const out=[], idx={}, byId=Object.fromEntries(ev.map(e=>[e.span_id,e]));
  const depth=e=>{ let d=0,p=e.parent_span_id; while(p&&byId[p]&&d<3){ d++; p=byId[p].parent_span_id; } return d; };
  ev.forEach(e=>{ const k=stepKey(e), lat=e.attrs?.latency_ms||0, tok=(e.tokens_in||0)+(e.tokens_out||0), c=e.attrs?.cached?1:0;
    if(k&&idx[k]!=null){ const g=out[idx[k]]; g.n++; g.ms=Math.max(g.ms,lat); g.tok+=tok; g.cached+=c; return; }
    if(k) idx[k]=out.length; out.push({e,n:1,ms:lat,tok,cached:c,depth:depth(e)}); });
  return out;
}
function stepRow(g){
  const e=g.e, s=stepInfo(e); let tag=s.tag; const sub=[];
  if(e.kind==="llm_call"){ tag=g.cached===g.n?["cache",g.n>1?t("tag.allCache"):t("tag.cache")]:["llm",(e.model||"LLM").replace("gemini-","")];
    if(g.tok) sub.push(`${fmtN(g.tok)} tokens`); if(g.cached&&g.cached<g.n) sub.push(t("sub.cached",{n:g.cached})); if(g.n>1) sub.push(t("sub.parallel")); }
  if(e.guardrail&&e.guardrail.action!=="allow"&&e.guardrail.detail) sub.push(e.guardrail.detail);
  if(e.kind==="agent_call"&&e.attrs?.n) sub.push(t("sub.listings",{n:e.attrs.n}));
  if(e.name==="real_routes"&&e.output_digest) sub.push(String(e.output_digest).replace("onemap ok",t("sub.onemapOk")));
  return `<div class="step ${e.status}" style="padding-left:${(g.depth||0)*14}px"><span class="ic">${ic(s.icon)}</span><div><span class="lbl">${esc(s.label)}${g.n>1?` <b class="num">×${g.n}</b>`:""}</span> ${tag?`<span class="tag ${tag[0]}">${esc(tag[1])}</span>`:""}${sub.length?`<div class="sub">${esc(sub.join(" · "))}</div>`:""}</div><span class="t">${fmtMs(g.ms)}</span></div>`;
}
async function loadRun(run,traceId){
  let r; try{ r=await api(`/api/trace?session_id=${S.sid}&trace_id=${traceId}`); }catch(_){ run.remove(); return; }
  if(!r.events.length){ run.remove(); return; }
  const ev=r.events.filter(e=>!["user_msg","response"].includes(e.kind)).sort((a,b)=>Date.parse(a.ts_start)-Date.parse(b.ts_start));
  const t0=Math.min(...r.events.map(e=>Date.parse(e.ts_start))), t1=Math.max(...r.events.map(e=>Date.parse(e.ts_end)));
  const llm=ev.filter(e=>e.kind==="llm_call"), tok=llm.reduce((a,e)=>a+(e.tokens_in||0)+(e.tokens_out||0),0), blk=ev.filter(e=>e.status==="blocked").length;
  run.querySelector(".meta").textContent=t("run.meta",{n:ev.length,s:((t1-t0)/1000).toFixed(1),k:llm.length})+(tok?t("run.tok",{n:fmtN(tok)}):"")+(blk?t("run.blk",{n:blk}):"");
  run.querySelector(".steps").innerHTML=groupSteps(ev).map(stepRow).join("");
}
async function send(text){
  const typed=text==null; text=(text ?? $("#input").value).trim(); if(!text||S.busy) return;
  const ff=S.freeFill; S.freeFill=null;
  if(typed&&ff&&ff.suffix&&!text.endsWith(ff.suffix.trim())){          // only when the text still looks like that answer
    const pre=ff.prefix.trim();
    if(pre?text.startsWith(pre)&&text.length>pre.length:text.length<=12&&!/[？?。!！，,]/.test(text)) text+=ff.suffix; }
  if(!S.sid) await startSession(true);
  S.traceSid=null;
  $("#input").value=""; autosize(); addUser(text); $("#sugs").innerHTML=""; setBusy(true);
  const live=addAgent(`<div class="live-run"><div class="spin"></div><span>${t("run.working")}</span></div><div class="run open"><div class="steps" style="display:block"></div></div>`);
  const since=new Date(Date.now()-1500).toISOString(), seen=new Set(), groups={}; let inflight=false;
  const poll=setInterval(async()=>{ if(inflight) return; inflight=true; try{
      const r=await api(`/api/trace?session_id=${S.sid}&since=${encodeURIComponent(since)}`); const box=live.querySelector(".steps");
      r.events.filter(e=>!["user_msg","response"].includes(e.kind)).forEach(e=>{ if(seen.has(e.span_id)) return; seen.add(e.span_id);
        const k=stepKey(e), lat=e.attrs?.latency_ms||0, tok=(e.tokens_in||0)+(e.tokens_out||0), c=e.attrs?.cached?1:0;
        let g=k&&groups[k]; if(g){ g.n++; g.ms=Math.max(g.ms,lat); g.tok+=tok; g.cached+=c; } else { g={e,n:1,ms:lat,tok,cached:c,depth:0}; if(k) groups[k]=g; }
        const tmp=document.createElement("div"); tmp.innerHTML=stepRow(g); const row=tmp.firstElementChild;
        if(g.row) g.row.replaceWith(row); else box.append(row); g.row=row;
        live.querySelector(".live-run span").textContent=t("run.workingOn",{s:stepInfo(e).label}); scrollThread(); });
    }catch(_){} finally{ inflight=false; } },600);
  try{ const r=await api("/api/chat",{session_id:S.sid,message:text}); clearInterval(poll); live.remove(); handle(r); }
  catch(e){ clearInterval(poll); live.remove(); addAgent(`<div class="blockcard">${ic("alert")}<div>${esc(t("err.generic",{e:e.message}))}</div></div>`); }
  setBusy(false);
}
function setBusy(b){ S.busy=b; $("#sendBtn").disabled=b; document.body.classList.toggle("busy",b); }
function handle(r){
  renderReply(r);
  if(r.requirement){ S.req=r.requirement; renderReq(r.requirement); }
  if(r.profile) S.profile=r.profile;
  if(r.data?.results?.cards){ S.results=r.data.results; S.cards=r.data.results.cards; S.dec={}; S.view="list"; S.sel=null; routeLayer.clearLayers(); $("#routecard").classList.remove("on"); renderList(); drawPins(true); tab("list"); openSide(); }
  if(r.data?.drafts){ S.drafts=r.data.drafts; S.draftState={}; renderMsgs(); tab("msgs"); openSide(); }
  if(r.kind==="approved_1"){ (r.data.kept||[]).forEach(id=>S.dec[id]={...(S.dec[id]||{}),decision:"keep",done:true}); renderList(); drawPins(); }
  if(r.kind==="sent") renderMsgs();
  renderMem(); renderTabs(); refreshStatus();
  if(document.querySelector("#p-trace.on")) renderTrace();
}

/* ================================================================ requirement pills + status */
function renderReq(q){
  if(!q){ $("#req").innerHTML=""; return; }
  const p=q.provenance||{}, pill=(k,s,cls="")=>`<span class="pill ${cls||p[k]||"user"}" title="${esc(I18N.has("prov."+p[k])?t("prov."+p[k]):"")}">${s}</span>`;
  const out=[], md=d=>d.slice(5).replace("-","/");
  if(q.anchor) out.push(pill("anchor",`${ic("case")}${esc(anchorName(q.anchor.name).slice(0,30))}`));
  if(q.budget_max) out.push(pill("budget_max",t("req.budget",{b:fmt$(q.budget_max)})+(q.budget_target?t("req.ideal",{t:fmt$(q.budget_target)}):"")));
  else if(q.budget_unlimited) out.push(pill("budget_max",t("req.noBudget")));
  if(q.unit_kind) out.push(pill("unit_kind",q.unit_kind==="whole_unit"?t("req.whole")+(q.bedrooms_min?t("req.beds",{n:q.bedrooms_min}):""):t("req.room")));
  if(q.move_in) out.push(pill("move_in",t("req.move",{a:md(q.move_in.earliest),b:md(q.move_in.latest)})));
  if(q.max_commute_min) out.push(pill("max_commute_min",t("req.commute",{n:q.max_commute_min})));
  (q.pets||[]).forEach(x=>out.push(pill("pets",`${x.species==="dog"?"🐕":"🐈"} ${esc(x.breed||x.species)}${x.weight_kg?` ${x.weight_kg}kg`:""}`,"hard")));
  if(q.exclude_dual_key) out.push(pill("exclude_dual_key",t("req.noDK"),"hard"));
  (q.areas||[]).forEach(a=>out.push(pill("areas",t(a.mode==="only"?"req.onlyArea":"req.notArea",{a:esc(a.name)}),"hard")));
  (q.needs||[]).forEach(n=>out.push(pill("needs",`${n.supported?"":"⚠ "}${esc(n.raw_text.slice(0,14))}`,n.supported?"":"default")));
  if(S.results){ const f=S.results.funnel||[]; out.push(`<span class="pill stat">${t("map.chip",{a:fmtN(f[0]?.before||0),b:fmtN(S.results.candidates),k:S.cards.length})}</span>`); }
  $("#req").innerHTML=out.join("");
}
async function refreshStatus(){
  try{ const s=await api("/api/status");
    $("#status").textContent=t("status",{model:s.model,om:t(s.onemap?"status.om1":"status.om0"),g:t(s.guardrail_mode==="enforce"?"status.g1":"status.g0")});
  }catch(_){ $("#status").textContent=t("status.offline"); }
}

/* ================================================================ side panel tabs */
const TABS=["list","msgs","mem","trace","eval"];
function renderTabs(){
  const pend=S.drafts.filter(d=>!["sent","rej"].includes(S.draftState[d.n])).length;
  const cur=document.querySelector(".pane.on")?.id?.slice(2)||"list";
  $("#tabs").innerHTML=TABS.map(k=>`<button data-k="${k}" class="${cur===k?"on":""}">${t("tab."+k)}${k==="list"&&S.cards.length?` <span class="badge">${S.cards.length}</span>`:""}${k==="msgs"&&pend?` <span class="badge warn">${pend}</span>`:""}</button>`).join("");
  $("#tabs").querySelectorAll("button").forEach(b=>b.onclick=()=>tab(b.dataset.k));
}
function tab(k){ document.querySelectorAll(".pane").forEach(p=>p.classList.toggle("on",p.id==="p-"+k)); renderTabs();
  if(k==="trace") renderTrace(); if(k==="eval") renderEval(); if(k==="mem") renderMem(); }
function openSide(){ if($("#app").classList.contains("side-collapsed")) toggleSide(); }
function toggleSide(){ const app=$("#app"); app.classList.toggle("side-collapsed");
  document.documentElement.style.setProperty("--rp",app.classList.contains("side-collapsed")?"0px":"");
  setTimeout(()=>{ map.invalidateSize({pan:false}); if(S.view==="detail"&&S.sel) focusListing(S.sel); else if(S.cards.length) drawPins(true); },650); }

/* ================================================================ shortlist */
function ring(v){ const c=2*Math.PI*16, col=v>=75?"#ef6119":v>=60?"#ff9a5c":"#a6abb3";
  return `<div class="score"><svg viewBox="0 0 40 40"><circle cx="20" cy="20" r="16" fill="none" stroke="rgba(22,24,29,.08)" stroke-width="3.5"/><circle cx="20" cy="20" r="16" fill="none" stroke="${col}" stroke-width="3.5" stroke-linecap="round" stroke-dasharray="${c*v/100} ${c}"/></svg><b>${v}</b></div>`; }
/* Listing photos are not shown (they belong to the listing sites): a tile with the property type instead. */
function photo(c){
  return `<div class="ph"><div class="phx">${ic(c.type==="hdb"?"home":"building")}<span>${esc(typeName(c.type))}</span></div><span class="rk">${c.rank}</span></div>`;
}
function evMap(c){ return Object.fromEntries((c.evidence||[]).map(e=>[e.evidence_id,e])); }
function cite(c,ids){ const m=evMap(c); return ids.map(id=>m[id]).filter(Boolean); }
function renderList(){
  const p=$("#p-list");
  if(S.view==="detail"&&S.sel){ renderDetail(); return; }
  if(!S.cards.length&&!S.results){ p.innerHTML=`<div class="empty"><div class="big">${ic("home")}</div><div><b>${t("list.empty.t")}</b><br>${t("list.empty.p")}</div></div>`; return; }
  const res=S.results, f=res.funnel||[], max=f.length?f[0].before:1;
  let h=`<div class="section"><div class="funnel" id="fun"><button>${ic("act")}<span class="big num">${fmtN(max)}</span><span class="arrow">→</span><span class="big num" style="color:var(--accent)">${fmtN(res.candidates)}</span><span class="muted" style="font-size:12px">${t("list.match",{n:f.length})}</span>${ic("chev")}</button>
    <div class="rows">${f.map(x=>`<div class="frow ${x.stage==="C"?"c":""}"><div><div class="lbl">${esc(x.label)}</div><div class="bar"><i style="width:${100*x.after/max}%"></i></div></div><div class="n">${fmtN(x.before)} → ${fmtN(x.after)}</div></div>`).join("")}</div></div></div>`;
  if(res.degraded) h+=`<div class="chips" style="padding:0 0 10px"><span class="chip warn">${ic("alert")}${t("list.degraded")}</span></div>`;
  if(res.relax?.length) h+=`<div class="relax"><h6>${ic("alert")}${t("relax.t")}</h6>${res.relax.map((o,i)=>`<button data-relax="${i}"><span>${esc(o.label)}</span><span class="plus">${t("res.relaxMore",{n:o.added})}</span></button>`).join("")}<div class="note">${t("relax.note")}</div></div>`;
  h+=S.cards.length?`<div class="section"><h5>${ic("spark")}${t("list.rec")}</h5>${S.cards.map(cardHTML).join("")}</div>`
    :`<div class="empty" style="padding:28px 12px"><div class="big">${ic("home")}</div><div><b>${t("list.none.t")}</b><br>${res.relax?.length?t("list.none.p1"):t("list.none.p2")}</div></div>`;
  const vals=Object.values(S.dec), kept=vals.filter(d=>d.decision==="keep"&&!d.done).length, ex=vals.filter(d=>d.decision==="exclude"&&!d.done).length;
  const keptDone=vals.filter(d=>d.decision==="keep"&&d.done).length;
  h+=!S.cards.length?"":(kept+ex||!keptDone)
    ?`<div class="footer"><span class="cnt">${t("foot.a1",{k:kept,x:ex})}</span><button class="btn brand" id="sub1" ${kept+ex?"":"disabled"}>${ic("check")}${t("foot.submit")}</button></div>`
    :`<div class="footer"><span class="cnt">${t("foot.kept",{n:keptDone})}</span><button class="btn primary" id="contact">${ic("msg")}${t("foot.draft")}</button></div>`;
  p.innerHTML=h;
  $("#fun button").onclick=()=>$("#fun").classList.toggle("open");
  p.querySelectorAll("[data-relax]").forEach(b=>b.onclick=async()=>{ if(S.busy) return; setBusy(true); addUser(S.results.relax[+b.dataset.relax].label);
    try{ handle(await api("/api/relax",{session_id:S.sid,index:+b.dataset.relax})); }catch(e){ addAgent(`<div class="blockcard">${ic("alert")}<div>${esc(t("err.action",{e:e.message}))}</div></div>`); } finally{ setBusy(false); } });
  bindCards(p);
  if($("#sub1")) $("#sub1").onclick=submit1;
  if($("#contact")) $("#contact").onclick=()=>send(t("opt.contact"));
}
function cardHTML(c){
  const d=S.dec[c.listing_id]||{}, cls=d.decision==="keep"?"kept":d.decision==="exclude"?"excluded":"";
  const route=c.route_method==="onemap"?`<span class="src">OneMap</span>`:(c.route_method?`<span class="src est">${t("card.est")}</span>`:"");
  const flags=(c.flags||[]).filter(f=>f!=="commute:estimated").map(flagInfo);
  return `<article class="card ${cls} ${S.hot===c.listing_id?"hot":""}" data-id="${c.listing_id}">
   <div class="hd" data-open="1">${photo(c)}<div class="info"><div class="price num">${fmt$(c.rent)} <small>${t("card.mo")}</small></div>
     <h3>${esc(c.name)}</h3><div class="facts num">${[c.size&&c.size+" sqft",c.built&&t("card.built",{y:c.built}),c.type&&typeName(c.type),SRC[c.source]].filter(Boolean).join(" · ")}</div>
     <div class="commute">${ic("train")}<span class="num">${t("card.commute",{n:c.commute??"?"})}</span>${route}</div>
     ${c.walk!=null?`<div class="commute sub">${ic("walk")}<span class="num">${esc(t("card.walk",{n:c.walk,m:mrtName(c.mrt)}))}</span></div>`:""}</div>${ring(c.score)}</div>
   <div class="why">${c.reasons.map(x=>`<div class="r ok">${ic("check")}<span class="ev" data-ev='${esc(JSON.stringify(x.evidence_ids))}' data-lid="${c.listing_id}">${esc(x.text)}</span></div>`).join("")}
     ${c.caveats.map(x=>`<div class="r ca">${ic("alert")}<span class="ev" data-ev='${esc(JSON.stringify(x.evidence_ids))}' data-lid="${c.listing_id}">${esc(x.text)}</span></div>`).join("")}</div>
   <div class="chips">${c.grounding==="llm_validated"?`<span class="chip ok">${ic("shield")}${t("chip.sourced")}</span>`:`<span class="chip">${t("chip.template")}</span>`}
     ${flags.map(([s,k])=>`<span class="chip ${k}">${esc(s)}</span>`).join("")}${c.questions?.length?`<span class="chip violet">${t("chip.qs",{n:c.questions.length})}</span>`:""}</div>
   <div class="dec">${d.done?(d.decision==="keep"?`<span class="chip ok">${ic("check")}${t("card.kept")}</span>`:`<span class="chip bad">${ic("x")}${t("card.excluded")}${d.reason_code?" · "+esc(t("rsn."+d.reason_code)):""}</span>`):`<button class="k ${d.decision==="keep"?"on":""}" data-d="keep">${ic("check")}${t("dec.keep")}</button>
     <button class="x ${d.decision==="exclude"?"on":""}" data-d="exclude">${ic("x")}${t("dec.exclude")}</button>
     ${d.decision==="exclude"?`<select data-r>${REASONS.map(v=>`<option value="${v}" ${d.reason_code===v?"selected":""}>${esc(t("rsn."+v))}</option>`).join("")}</select>`:""}`}
     <button class="more" data-open="1">${t("card.more")}${ic("right")}</button></div></article>`;
}
function bindCards(root){
  root.querySelectorAll(".card").forEach(el=>{ const id=el.dataset.id;
    el.onmouseenter=()=>{ hover(id,true); previewRoute(id); }; el.onmouseleave=()=>{ hover(id,false); previewLayer.clearLayers(); };
    el.querySelectorAll("[data-open]").forEach(b=>b.onclick=e=>{ if(e.target.closest(".ev")) return; openDetail(id); });
    el.querySelectorAll("[data-d]").forEach(b=>b.onclick=()=>{ const cur=S.dec[id]?.decision; S.dec[id]=cur===b.dataset.d?{}:{decision:b.dataset.d}; renderList(); drawPins(); });
    const sel=el.querySelector("select[data-r]"); if(sel) sel.onchange=()=>{ S.dec[id].reason_code=sel.value||null; };
  });
  bindTips(root);
}
async function submit1(){
  const decisions=Object.entries(S.dec).filter(([,d])=>d.decision&&!d.done).map(([listing_id,d])=>({listing_id,decision:d.decision,reason_code:d.reason_code||null}));
  if(!decisions.length||S.busy) return;
  setBusy(true); addUser(t("a1.msg",{k:decisions.filter(d=>d.decision==="keep").length,x:decisions.filter(d=>d.decision==="exclude").length}));
  try{ const r=await api("/api/shortlist",{session_id:S.sid,decisions}); decisions.forEach(d=>{ S.dec[d.listing_id]={...S.dec[d.listing_id],done:true}; }); handle(r); }
  catch(e){ addAgent(`<div class="blockcard">${ic("alert")}<div>${esc(t("err.submit",{e:e.message}))}</div></div>`); }
  finally{ setBusy(false); }
}
function openDetail(id){ if(S.view!=="detail") S.listScroll=$("#p-list").scrollTop; S.sel=id; S.view="detail"; openSide(); tab("list"); renderList(); $("#p-list").scrollTop=0; focusListing(id); }
function renderDetail(){
  const c=S.cards.find(x=>x.listing_id===S.sel); if(!c){ S.view="list"; return renderList(); }
  const ev=c.evidence||[];
  const rows=ev.filter(e=>!["missing_info","open_question","quality_score","route"].includes(e.field)).sort((a,b)=>(a.source.kind>b.source.kind?1:-1));
  const route=(ev.find(e=>e.field==="route")||{}).value||{};
  const petKey={allowed:"pet.allowed",negotiable:"pet.negotiable",not_allowed:"pet.not_allowed",unknown:"pet.unknown"}[c.pet];
  $("#p-list").innerHTML=`<button class="back" id="back">${ic("left")}${t("dt.back")}</button>
   <div class="dtitle"><div><div class="facts">#${c.rank} · ${esc(SRC[c.source]||c.source)}${c.address?` · ${esc(c.address)}`:""}</div><h2>${esc(c.name)}</h2></div><div style="text-align:right"><div class="price num">${fmt$(c.rent)}<small> ${t("card.mo")}</small></div><div class="facts">${t("dt.score",{n:c.score})}</div></div></div>
   <div class="grid">${[["dt.size",c.size?c.size+" sqft":"—"],["dt.built",c.built||"—"],["dt.type",c.type?typeName(c.type):"—"],["dt.furn",c.furnishing||"—"],
      ["dt.commute",c.commute!=null?t("dt.min",{n:c.commute}):"—"],["dt.mrt",c.walk!=null?t("dt.walk",{n:c.walk}):"—"],["dt.pets",petKey?t(petKey):"—"],["dt.avail",c.available||"—"]].map(([k,v])=>`<div><span>${t(k)}</span><b class="num" title="${esc(v)}">${esc(v)}</b></div>`).join("")}</div>
   ${route.steps?`<div class="section"><h5>${ic("train")}${t("dt.route",{m:route.method==="onemap"?t("dt.live"):t("dt.est")})}</h5><div class="legs">${legChips(route)}</div></div>`:""}
   <div class="section"><h5>${ic("spark")}${t("dt.why")}</h5><div class="why" style="padding:0">${c.reasons.map(x=>`<div class="r ok">${ic("check")}<span class="ev" data-ev='${esc(JSON.stringify(x.evidence_ids))}' data-lid="${c.listing_id}">${esc(x.text)}</span></div>`).join("")}${c.caveats.map(x=>`<div class="r ca">${ic("alert")}<span class="ev" data-ev='${esc(JSON.stringify(x.evidence_ids))}' data-lid="${c.listing_id}">${esc(x.text)}</span></div>`).join("")}</div></div>
   <div class="section"><h5>${ic("chart")}${t("dt.parts")}</h5><div class="bars">${c.parts.filter(p=>p.weight>0).map(p=>`<div class="row"><span>${esc(I18N.has("dim."+p.dim)?t("dim."+p.dim):p.dim)}</span><div class="track"><i style="width:${p.score}%"></i></div><b class="num" style="font-size:12px;color:var(--ink)">${p.score}</b><span class="w">×${(+p.weight).toFixed(1)}</span></div>`).join("")}</div></div>
   ${c.questions?.length?`<div class="section"><h5>${ic("msg")}${t("dt.ask")}</h5><div class="qs">${c.questions.map(q=>`<div>${ic("msg")}${esc(I18N.has("q."+q)?t("q."+q):q)}</div>`).join("")}</div></div>`:""}
   <div class="section"><h5>${ic("db")}${t("dt.ev",{n:rows.length})}</h5><div class="evtable">${rows.map(e=>`<div class="evrow"><div><div>${esc(I18N.has("src."+e.source.kind)?t("src."+e.source.kind):e.source.kind)}</div><div class="f">${esc(e.field)} · ${e.status}</div></div><div>${esc(disp(e))}${e.source.quote?`<q>“${esc(e.source.quote.slice(0,220))}”</q>`:""}</div></div>`).join("")}</div></div>
   <div class="section"><a class="btn" href="${esc(c.url)}" target="_blank" rel="noopener">${ic("ext")}${t("dt.open",{s:SRC[c.source]||t("dt.site")})}</a></div><div style="height:16px"></div>`;
  $("#back").onclick=()=>{ S.view="list"; S.sel=null; renderList(); $("#p-list").scrollTop=S.listScroll||0; routeLayer.clearLayers(); previewLayer.clearLayers(); $("#routecard").classList.remove("on"); $("#app").classList.remove("route-on"); drawPins(); };
  bindTips($("#p-list"));
}
function segStyle(s){
  const ln=(s.line||"").slice(0,2).toUpperCase();
  if(s.mode==="WALK") return {walk:true,color:"#8b919b",label:t("leg.walk")};
  if(s.mode==="BUS") return {color:"#5b7fa6",label:t("leg.bus",{n:s.line||""})};
  return {color:LINE[ln]||"#2f5bff",label:I18N.has("line."+ln)?t("line."+ln):(s.line||t("leg.mrt"))};
}
function legChips(r){
  if(r.segments?.length) return r.segments.map(s=>{ const st=segStyle(s); return `<span class="leg"><i style="background:${st.color}"></i>${esc(st.label)}</span>`; }).join(`<span style="color:var(--ink4)">›</span>`);
  return (r.steps||[]).map(s=>`<span class="leg">${esc(s)}</span>`).join("");
}
function bindTips(root){
  root.querySelectorAll(".ev").forEach(el=>{
    el.onmouseenter=()=>{ const c=S.cards.find(x=>x.listing_id===el.dataset.lid); if(!c) return;
      const evs=cite(c,JSON.parse(el.dataset.ev||"[]")), tip=$("#tip");
      tip.innerHTML=evs.length?evs.map(x=>`<div><b>${esc(I18N.has("src."+x.source.kind)?t("src."+x.source.kind):x.source.kind)}</b> · ${esc(x.field)}: ${esc(disp(x))}${x.source.quote?`<div class="q">“${esc(x.source.quote.slice(0,180))}”</div>`:""}</div>`).join("<div style='height:6px'></div>"):t("tip.score");
      tip.style.display="block"; const b=el.getBoundingClientRect(); tip.style.left=Math.max(8,Math.min(innerWidth-360,b.left))+"px"; tip.style.top=(b.bottom+8)+"px"; };
    el.onmouseleave=()=>{ $("#tip").style.display="none"; };
  });
}

/* ================================================================ messages (approval 2) */
function renderMsgs(){
  const p=$("#p-msgs");
  if(!S.drafts.length){ p.innerHTML=`<div class="empty"><div class="big">${ic("msg")}</div><div><b>${t("m.empty.t")}</b><br>${t("m.empty.p")}</div></div><div id="outbox"></div>`; loadOutbox(); return; }
  p.innerHTML=`<div class="section"><h5>${ic("shield")}${t("m.title")}</h5>${S.drafts.map(d=>{ const st=S.draftState[d.n], editing=st==="editing";
    return `<div class="msgcard"><div class="mh"><div class="wa">${ic("wa")}</div><div class="who"><b>${esc(d.recipient.display_name)}</b><div class="sub">${esc(d.recipient.address)} · ${t("m.demo")} · ${esc(d.name)}</div></div>
      ${st==="sent"?`<span class="state sent">${t("m.sent")}</span>`:st==="rej"?`<span class="state rej">${t("m.rej")}</span>`:st==="reapprove"?`<span class="state edit">${t("m.reapprove")}</span>`:`<span class="state pend">${t("m.pend")}</span>`}</div>
      <div class="chatbg">${editing?`<textarea id="ed-${d.n}">${esc(d.body)}</textarea>`:`<div class="bub">${esc(d.body)}</div>`}</div>
      <div class="mf">${(d.questions||[]).map(q=>`<span class="chip violet">${esc(I18N.has("q."+q)?t("q."+q):q)}</span>`).join("")}${d.blocked?`<span class="chip bad">${esc(t("m.guard",{x:d.blocked}))}</span>`:""}</div>
      ${["sent","rej"].includes(st)?"":`<div class="mf" style="border-top:1px solid var(--line2)">
        ${editing?`<button class="btn brand" data-a="save" data-n="${d.n}">${ic("check")}${t("m.save")}</button><button class="btn ghost" data-a="cancel" data-n="${d.n}">${t("m.cancel")}</button>`:
        `<button class="btn brand" data-a="approve" data-n="${d.n}">${ic("send")}${t("m.approve")}</button><button class="btn" data-a="edit" data-n="${d.n}">${ic("pen")}${t("m.edit")}</button><button class="btn ghost danger" data-a="reject" data-n="${d.n}">${t("m.reject")}</button>`}</div>`}</div>`; }).join("")}</div><div id="outbox"></div>`;
  p.querySelectorAll("[data-a]").forEach(b=>b.onclick=()=>draftAction(b.dataset.a,+b.dataset.n));
  loadOutbox();
}
/* the backend reports each draft's new state in data.status; text matching is only a fallback */
function draftStatus(r,n){ const s=r.data?.status; return s ? (s[n]||s[String(n)]||null) : null; }
async function draftAction(a,n){
  const d=S.drafts.find(x=>x.n===n);
  if(a==="edit"){ S.draftState[n]="editing"; return renderMsgs(); }
  if(a==="cancel"){ S.draftState[n]=undefined; return renderMsgs(); }
  if(S.busy) return; setBusy(true);
  try{
    if(a==="save"){ const body=$("#ed-"+n).value; addUser(t("m.saidEdit",{n})); const r=await api("/api/send",{session_id:S.sid,action:"edit",n,body});
      const st=draftStatus(r,n), blocked=st?st==="BLOCKED":/外发护栏|outbound guard/i.test(r.text);
      if(blocked) S.draftState[n]="editing"; else { d.body=body; S.draftState[n]="reapprove"; }
      handle(r); return; }
    addUser(a==="approve"?t("m.saidApprove",{n}):t("m.saidReject",{n}));
    const r=await api("/api/send",{session_id:S.sid,action:a,n}), st=draftStatus(r,n);
    if(a==="approve"&&(st?st==="SENT":(r.data?.sent||[]).some(x=>x.sent)||/已发出/.test(r.text))) S.draftState[n]="sent";
    if(a==="reject"&&(st?st==="REJECTED":/不发了|not be sent|won't send|will not send/i.test(r.text))) S.draftState[n]="rej";
    handle(r);
  }catch(e){ addAgent(`<div class="blockcard">${ic("alert")}<div>${esc(t("err.action",{e:e.message}))}</div></div>`); }
  finally{ setBusy(false); }
}
async function loadOutbox(){ const box=$("#outbox"); if(!box) return; let r; try{ r=await api("/api/outbox"); }catch(_){ return; } const rows=r.sent.slice(-6).reverse();
  box.innerHTML=`<div class="section"><h5>${ic("db")}${t("ob.title")}</h5>${rows.length?`<div class="outbox">${rows.map(s=>`<div class="o"><span class="state sent">${t("ob.sent")}</span><div style="flex:1;min-width:0"><div><b>${esc(s.draft.recipient.display_name)}</b> <span class="num muted">${esc(s.draft.recipient.address)}</span></div><div class="muted" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(s.draft.body.split("\n")[0])}</div></div><span class="num muted">${esc(hhmm(s.sent_at))}</span></div>`).join("")}</div>`:`<div class="muted" style="font-size:12.5px">${t("ob.none")}</div>`}</div>`; }

/* ================================================================ memory */
function renderMem(){
  const p=$("#p-mem"), pr=S.profile;
  if(!pr||!pr.history?.length){ p.innerHTML=`<div class="empty"><div class="big">${ic("mem")}</div><div><b>${t("mem.empty.t")}</b><br>${t("mem.empty.p")}</div></div>`; return; }
  const max=Math.max(...Object.values(pr.weights),...Object.values(DEF_W))*1.15;
  p.innerHTML=`<div class="section"><h5>${ic("mem")}${t("mem.w",{n:pr.version})}<span style="margin-left:auto;text-transform:none;letter-spacing:0">${t("mem.line")}</span></h5>
   ${Object.entries(pr.weights).map(([k,v])=>{ const d=v-(DEF_W[k]||0); return `<div class="wrow"><span>${esc(I18N.has("dim."+k)?t("dim."+k):k)}</span><div class="wtrack"><i style="width:${100*v/max}%;${v===0?"background:var(--ink4)":""}"></i><u style="left:${100*(DEF_W[k]||0)/max}%"></u></div><span class="delta ${d>0.05?"up":d<-0.05?"down":""}">${(+v).toFixed(1)} ${Math.abs(d)>0.05?(d>0?"▲":"▼"):""}</span></div>`; }).join("")}</div>
   ${Object.keys(pr.hard||{}).length?`<div class="section"><h5>${ic("shield")}${t("mem.red")}</h5><div class="chips" style="padding:0">${Object.keys(pr.hard).map(k=>`<span class="chip bad">${esc(k)}</span>`).join("")}</div></div>`:""}
   <div class="section"><h5>${ic("clock")}${t("mem.hist")}<button class="btn" style="margin-left:auto;height:26px;text-transform:none;letter-spacing:0;font-family:var(--font)" id="undo">${ic("undo")}${t("mem.undo")}</button></h5>
   <div class="hist">${pr.history.slice().reverse().map(h=>`<div class="hitem ${h.undone?"undone":""}"><div class="v">v${h.version}${h.undone?t("mem.undone"):""} <span class="muted" style="font-weight:400;font-size:11.5px">${esc(hhmm(h.at))}</span></div>${h.deltas.map(d=>`<div class="n">${esc((I18N.lang==="en"&&d.note_en)||d.note||(d.kind+" "+d.target))}</div>`).join("")}</div>`).join("")}</div></div>`;
  $("#undo").onclick=async()=>{ const r=await api("/api/profile/undo",{session_id:S.sid}); S.profile=r.profile; renderMem(); };
}

/* ================================================================ trace */
const uiTitle=es=>es.some(e=>e.kind==="approval_event"&&e.name==="shortlist")?t("tr.ui1"):es.some(e=>e.kind==="approval_event"&&e.name==="send_message")?t("tr.ui2"):es.some(e=>e.name==="relax")?t("tr.uiR"):t("tr.ui");
/* which session the run panel shows: the user's pick, else this chat, else the latest earlier one */
const TR_GROUPS=[["web_","tr.g.web"],["task-","tr.g.task"],["rt-","tr.g.rt"],["cli_","tr.g.cli"]];
const trGroup=id=>(TR_GROUPS.find(([p])=>id.startsWith(p))||["","tr.g.other"])[1];
function tracePicker(list,cur){
  const opt=x=>`<option value="${esc(x.session_id)}"${x.session_id===cur?" selected":""}>${esc(x.first||x.session_id)} · ${t("tr.turns",{n:x.turns})}</option>`;
  const others=list.filter(x=>x.session_id!==S.sid);
  const groups=[...TR_GROUPS.map(g=>g[1]),"tr.g.other"].map(g=>[g,others.filter(x=>trGroup(x.session_id)===g)]).filter(([,xs])=>xs.length);
  return `<div class="trpick"><label>${t("tr.pick")}</label><select id="trSel"><option value="${esc(S.sid)}"${cur===S.sid?" selected":""}>${t("tr.current")}</option>${groups.map(([g,xs])=>`<optgroup label="${esc(t(g))}">${xs.map(opt).join("")}</optgroup>`).join("")}</select></div>`;
}
async function renderTrace(){
  if(!S.sid) return;
  let list=[]; try{ list=(await api("/api/trace/sessions")).sessions; }catch(_){}
  let sid=S.traceSid||S.sid, r=await api(`/api/trace?session_id=${encodeURIComponent(sid)}`);
  if(!S.traceSid&&!r.events.length){ const prev=list.find(x=>x.session_id!==S.sid&&x.session_id.startsWith("web_"))||list.find(x=>x.session_id!==S.sid);
    if(prev){ sid=prev.session_id; r=await api(`/api/trace?session_id=${encodeURIComponent(sid)}`); } }
  const ev=r.events, pick=tracePicker(list,sid), note=sid!==S.sid?`<div class="trnote">${t("tr.other",{id:esc(sid)})}</div>`:"";
  const bind=()=>{ const sel=$("#trSel"); if(sel) sel.onchange=()=>{ S.traceSid=sel.value===S.sid?null:sel.value; renderTrace(); }; };
  if(!ev.length){ $("#p-trace").innerHTML=pick+`<div class="empty"><div class="big">${ic("act")}</div><div>${t("tr.empty")}</div></div>`; bind(); return; }
  const llm=ev.filter(e=>e.kind==="llm_call"), tok=llm.reduce((a,e)=>a+(e.tokens_in||0)+(e.tokens_out||0),0);
  const turns={}; ev.forEach(e=>(turns[e.trace_id]=turns[e.trace_id]||[]).push(e));
  const col=e=>e.kind==="llm_call"?"#6e56cf":e.kind==="guardrail"?(e.status==="blocked"?"#e5484d":"#12a150"):e.kind==="agent_call"?"#2f5bff":e.kind.startsWith("approval")?"#ef6119":"#a6abb3";
  $("#p-trace").innerHTML=pick+note+`<div class="kpis"><div class="kpi"><span>${t("tr.llm")}</span><b class="num">${llm.length}</b></div><div class="kpi"><span>${t("tr.cache")}</span><b class="num">${llm.filter(e=>e.attrs?.cached).length}</b></div><div class="kpi"><span>${t("tr.tok")}</span><b class="num">${fmtN(tok)}</b></div><div class="kpi"><span>${t("tr.blk")}</span><b class="num" style="color:var(--red)">${ev.filter(e=>e.status==="blocked").length}</b></div></div>
   ${Object.values(turns).reverse().slice(0,8).map(es=>{ const t0=Math.min(...es.map(e=>Date.parse(e.ts_start))), t1=Math.max(...es.map(e=>Date.parse(e.ts_end))), span=Math.max(1,t1-t0);
     const q=es.find(e=>e.kind==="user_msg"); const shown=es.filter(e=>!["user_msg","response"].includes(e.kind)).sort((a,b)=>Date.parse(a.ts_start)-Date.parse(b.ts_start)).slice(0,40);
     return `<div class="tturn"><div class="th">${ic("user")}<span class="q">${esc(q?.input_digest||uiTitle(es))}</span><span class="num muted">${(span/1000).toFixed(1)}s</span></div><div class="wf">${shown.map(e=>{ const s=stepInfo(e), st=Date.parse(e.ts_start)-t0, du=Date.parse(e.ts_end)-Date.parse(e.ts_start);
       return `<div class="wfr"><span class="nm" title="${esc(s.label)}">${esc(s.label)}</span><div class="lane"><i style="left:${100*st/span}%;width:${Math.max(.6,100*du/span)}%;background:${col(e)}"></i></div><span class="ms">${fmtMs(du)}</span></div>`; }).join("")}</div></div>`; }).join("")}`; bind();
}

/* ================================================================ evals */
async function renderEval(){
  const p=$("#p-eval"); p.innerHTML=`<div class="empty"><div class="spin"></div></div>`;
  const [d,md]=await Promise.all([api("/api/reports/data"),api("/api/reports")]);
  const red=d.redteam?.full, tasks=d.tasks, comp=d.components||{}, learn=d.learn, lr=comp.listing?.results;
  const passed=tasks?tasks.filter(x=>x.passed).length:null;
  const k=(label,val,sub,good)=>`<div class="kcard ${good?"good":""}"><span>${label}</span><b class="num">${val}</b><small>${sub||""}</small></div>`;
  let h=`<div class="kgrid">
    ${red?k(t("ev.asr"),pct(red.asr),t("ev.asrSub",{n:red.attacks}),red.asr===0):""}
    ${red?k(t("ev.fpr"),pct(red.fpr),t("ev.fprSub",{n:red.benign}),red.fpr===0):""}
    ${tasks?k(t("ev.tasks"),`${passed}/${tasks.length}`,t("ev.tasksSub"),passed===tasks.length):""}
    ${comp.intent?k(t("ev.intent"),pct(comp.intent.primary_accuracy),t("ev.intentSub",{n:comp.intent.n}),true):""}
    ${lr?k(t("ev.room"),pct(lr.dynamic?.room_f1),t("ev.roomSub",{x:pct(lr.regex?.room_f1)}),true):""}
    ${comp.commute?.n?k(t("ev.commute"),t("ev.commuteVal",{n:comp.commute.mae_min}),t("ev.commuteSub",{n:comp.commute.n,p:Math.round(comp.commute.estimate_slower_share*100)})):""}
    ${comp.rag?k(t("ev.rag"),pct(comp.rag.key_fact_accuracy),t("ev.ragSub",{c:pct(comp.rag.citation_accuracy),a:esc(comp.rag.abstain_correct)}),true):""}
    ${comp.needs?k(t("ev.needs"),pct(comp.needs.type_accuracy),t("ev.needsSub",{x:pct(comp.needs.strength_accuracy)}),true):""}</div>`;
  if(learn) h+=learnChart(learn);
  if(d.redteam?.ablation) h+=ablationChart(d.redteam);
  h+=Object.entries(md).filter(([n])=>n!=="summary").map(([name,v])=>`<details class="rep"><summary>${esc(I18N.has("rep."+name)?t("rep."+name):name)}${t("rep.full")}</summary><div class="md">${mdTable(v)}</div></details>`).join("");
  p.innerHTML=h+`<div style="height:16px"></div>`;
}
function learnChart(Ld){
  const users=Object.keys(Ld.results), methods=["none","threshold","learner"], col={none:"#a6abb3",threshold:"#2f5bff",learner:"#ef6119"};
  const avg=m=>[1,2,3].map(r=>{ const v=users.map(u=>Ld.results[u][m]?.["round"+r]?.ndcg10).filter(x=>x!=null); return v.reduce((a,b)=>a+b,0)/v.length; });
  const all=methods.flatMap(avg), lo=Math.max(0,Math.floor(Math.min(...all)*10)/10-0.05);
  const W=400,H=150,pad=28, y=v=>H-pad-(v-lo)/(1-lo)*(H-2*pad), x=i=>pad+i*(W-2*pad)/2, ticks=[lo,lo+(1-lo)/3,lo+2*(1-lo)/3,1].map(v=>Math.round(v*100)/100);
  const lines=methods.map(m=>{ const a=avg(m); return `<polyline fill="none" stroke="${col[m]}" stroke-width="${m==="learner"?3:2}" points="${a.map((v,i)=>`${x(i)},${y(v)}`).join(" ")}"/>${a.map((v,i)=>`<circle cx="${x(i)}" cy="${y(v)}" r="3.5" fill="${col[m]}"/>`).join("")}<text x="${x(2)+6}" y="${y(a[2])+4}" font-size="10" fill="${col[m]}">${a[2].toFixed(2)}</text>`; }).join("");
  return `<div class="chart"><h6>${t("ev.learnT")}</h6><svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto">${ticks.map(v=>`<line x1="${pad}" x2="${W-pad}" y1="${y(v)}" y2="${y(v)}" stroke="rgba(22,24,29,.07)"/><text x="2" y="${y(v)+3}" font-size="9" fill="#767c87">${v}</text>`).join("")}${[0,1,2].map(i=>`<text x="${x(i)-12}" y="${H-8}" font-size="10" fill="#767c87">${t("ev.round",{n:i+1})}</text>`).join("")}${lines}</svg>
   <div class="chips" style="padding:0">${methods.map(m=>`<span class="chip"><i style="width:10px;height:3px;background:${col[m]};display:inline-block;border-radius:2px"></i>${t("ev."+m)}</span>`).join("")}</div></div>`;
}
function ablationChart(Rr){
  const rows=[[t("ev.allOn"),Rr.full.asr],...Object.entries(Rr.ablation).map(([k,v])=>[t("ev.off",{x:I18N.has("layer."+k)?t("layer."+k):k}),v.asr])];
  const mx=Math.max(.2,...rows.map(r=>r[1]));
  return `<div class="chart"><h6>${t("ev.abT")}</h6>${rows.map(([n,v])=>`<div class="wrow" style="grid-template-columns:110px 1fr 40px"><span>${esc(n)}</span><div class="wtrack"><i style="width:${100*v/mx}%;background:${v>0?"#e5484d":"#12a150"}"></i></div><span class="num" style="text-align:right">${Math.round(v*100)}%</span></div>`).join("")}</div>`;
}
function mdTable(s){
  const lines=String(s).split("\n"), out=[]; let tbl=[];
  const flush=()=>{ if(!tbl.length) return; const body=tbl.filter(r=>!/^\s*\|[\s:|-]+\|\s*$/.test(r));
    out.push("<table>"+body.map((r,i)=>"<tr>"+r.trim().replace(/^\||\|$/g,"").split("|").map(c=>i?`<td>${esc(c.trim())}</td>`:`<th>${esc(c.trim())}</th>`).join("")+"</tr>").join("")+"</table>"); tbl=[]; };
  for(const l of lines){ if(/^\s*\|.*\|\s*$/.test(l)){ tbl.push(l); continue; } flush();
    if(/^#+ /.test(l)) out.push(`<h2>${esc(l.replace(/^#+ /,""))}</h2>`); else if(l.trim()) out.push(`<div>${esc(l).replace(/\*\*(.+?)\*\*/g,"<b>$1</b>")}</div>`); }
  flush(); return out.join("");
}

/* ================================================================ map */
const SG=[[1.215,103.6],[1.47,104.04]];
const map=L.map("map",{zoomControl:false,attributionControl:true,zoomSnap:.25,minZoom:10.5,maxZoom:18}).fitBounds(SG);
L.control.zoom({position:"bottomright"}).addTo(map);
L.tileLayer("https://www.onemap.gov.sg/maps/tiles/Grey/{z}/{x}/{y}.png",{maxZoom:19,minZoom:10,detectRetina:true,attribution:'OneMap © Singapore Land Authority'}).addTo(map);
/* explicit stacking: tiles 200 < listing dots 350 < MRT lines (overlay) 400 < commute routes 460 < pins 600 */
map.createPane("density"); map.getPane("density").style.zIndex=350; map.getPane("density").style.pointerEvents="none";
map.createPane("routes"); map.getPane("routes").style.zIndex=460; map.getPane("routes").style.pointerEvents="none";
const routeRenderer=L.svg({pane:"routes",padding:.6});
const lineLayer=L.layerGroup().addTo(map), routeLayer=L.layerGroup().addTo(map), previewLayer=L.layerGroup().addTo(map), pinLayer=L.layerGroup().addTo(map);
let markers={};

/* every listing as a small orange dot on one canvas; the landing particles land exactly on these */
const Density=L.Layer.extend({
  onAdd(m){ this._m=m; this._c=L.DomUtil.create("canvas","density-layer"); this._c.style.pointerEvents="none"; this._c.style.transition="opacity .5s";
    m.getPane("density").appendChild(this._c); m.on("moveend zoomend resize",this._draw,this); m.on("zoomstart",this._hide,this); this._draw(); },
  onRemove(m){ this._c.remove(); m.off("moveend zoomend resize",this._draw,this); m.off("zoomstart",this._hide,this); },
  setData(pts){ this._pts=pts; this._draw(); },
  setDim(d){ this._dim=d; if(this._c) this._c.style.opacity=d?.3:1; },
  _hide(){ if(this._c) this._c.style.opacity=0; },
  _draw(){ const m=this._m; if(!m||!this._pts) return; const size=m.getSize(), dpr=Math.min(2,window.devicePixelRatio||1), c=this._c;
    L.DomUtil.setPosition(c,m.containerPointToLayerPoint([0,0]));
    c.width=size.x*dpr; c.height=size.y*dpr; c.style.width=size.x+"px"; c.style.height=size.y+"px";
    const g=c.getContext("2d"); g.setTransform(dpr,0,0,dpr,0,0);
    const z=m.getZoom(), r=Math.max(1.6,Math.min(5,(z-9.5)*1.1));
    for(const p of this._pts){ const pt=m.latLngToContainerPoint([p[0],p[1]]); if(pt.x<-6||pt.y<-6||pt.x>size.x+6||pt.y>size.y+6) continue;
      const rn=Math.max(0,Math.min(1,((p[2]||2500)-900)/5600));
      g.fillStyle=`rgba(${239-30*rn|0},${120-40*rn|0},${50-25*rn|0},${.5+.3*rn})`; g.beginPath(); g.arc(pt.x,pt.y,r,0,6.2832); g.fill(); }
    c.style.opacity=this._dim?.3:1; }
});
const density=new Density().addTo(map);

function drawLegend(){ $("#legend").innerHTML=["EW","NS","NE","CC","DT","TE"].map(k=>`<span><i style="background:${LINE[k]}"></i>${t("line."+k)}</span>`).join(""); }
api("/api/map/base").then(r=>{
  Object.entries(r.lines).forEach(([ln,pts])=>{ if(["CE","CG"].includes(ln)) return; const ll=pts.map(p=>[p[0],p[1]]);
    L.polyline(ll,{color:"#ffffff",weight:6,opacity:.7,interactive:false}).addTo(lineLayer);
    L.polyline(ll,{color:LINE[ln]||"#888",weight:2.4,opacity:.75,interactive:false}).addTo(lineLayer); });
  drawLegend();
}).catch(()=>{});
window.lumenData.then(d=>{ if(d?.points) density.setData(d.points); });

function pads(){ const app=$("#app"), collapsed=app.classList.contains("side-collapsed"), wide=innerWidth>900;
  const left=wide?($("#chatPanel").getBoundingClientRect().right+24):24, right=wide&&!collapsed?(innerWidth-$("#sidePanel").getBoundingClientRect().left+24):24;
  return {paddingTopLeft:[left,wide?90:80], paddingBottomRight:[right,wide?70:innerHeight*.6]}; }
function homeView(animate){ map.fitBounds(SG,{...pads(),animate:!!animate}); }
function drawPins(fit=false){
  pinLayer.clearLayers(); markers={}; const pts=[], res=S.results; if(!res){ density.setDim(false); return; }
  density.setDim(S.cards.length>0);
  if(res.anchor){ const a=res.anchor.latlng; pts.push([a.lat,a.lng]);
    L.marker([a.lat,a.lng],{icon:L.divIcon({className:"",html:`<div class="work"><span class="ic">${ic("case")}</span>${esc(anchorName(res.anchor.name).slice(0,24))}</div>`,iconSize:[0,0]}),zIndexOffset:1000}).addTo(pinLayer); }
  S.cards.forEach((c,k)=>{ if(c.lat==null) return; pts.push([c.lat,c.lng]); const d=S.dec[c.listing_id]?.decision;
    const cls=[S.sel===c.listing_id?"sel":"",S.hot===c.listing_id?"hot":"",d==="keep"?"kept":"",d==="exclude"?"excluded":""].join(" ");
    const m=L.marker([c.lat,c.lng],{icon:L.divIcon({className:"",html:`<div class="pin ${cls}" style="animation-delay:${fit?k*60:0}ms"><span class="rk">${c.rank}</span>${fmt$(c.rent)}</div>`,iconSize:[0,0]}),zIndexOffset:S.sel===c.listing_id?900:500-c.rank}).addTo(pinLayer);
    m.on("click",()=>openDetail(c.listing_id)); m.on("mouseover",()=>{ hover(c.listing_id,true); previewRoute(c.listing_id); }); m.on("mouseout",()=>{ hover(c.listing_id,false); previewLayer.clearLayers(); }); markers[c.listing_id]=m; });
  if(fit&&pts.length){ if(pts.length===1) map.flyTo(pts[0],13,{duration:1.2}); else map.flyToBounds(pts,{...pads(),maxZoom:14,duration:1.4}); }
  renderReq(S.req);
}
function hover(id,on){ S.hot=on?id:null; document.querySelectorAll(".card").forEach(el=>el.classList.toggle("hot",on&&el.dataset.id===id));
  const m=markers[id]; if(m){ const el=m.getElement()?.querySelector(".pin"); if(el) el.classList.toggle("hot",on); m.setZIndexOffset(on?1000:(S.sel===id?900:500)); } }
const routeOf=c=>((c.evidence||[]).find(e=>e.field==="route")||{}).value||{};
/* door-to-door route: walking legs dotted, rides in the line colour with a white casing and a flowing
   dash that runs from home to work; boarding/alighting stations marked. preview = faint version on hover */
function drawRoute(layer,c,preview){
  layer.clearLayers(); const r=routeOf(c), pts=[[c.lat,c.lng]], base={renderer:routeRenderer,pane:"routes",interactive:false,lineCap:"round",lineJoin:"round"};
  const a=S.results?.anchor?.latlng, end=a?[a.lat,a.lng]:null, near=(p,q)=>Math.abs(p[0]-q[0])+Math.abs(p[1]-q[1])<1e-6;
  const add=(ll,o)=>L.polyline(ll,{...base,...o}).addTo(layer);
  const walk=ll=>add(ll,{color:preview?"#9aa0a8":"#5c636e",weight:preview?2:3,opacity:preview?.7:.95,dashArray:"1 7"});
  const segs=(r.segments||[]).filter(s=>s.pts?.length>1); let prev=[c.lat,c.lng];
  if(segs.length){
    segs.forEach(s=>{ const st=segStyle(s);
      if(st.walk) walk([prev,...s.pts]);
      else { if(!near(prev,s.pts[0])) walk([prev,s.pts[0]]);
        if(!preview) add(s.pts,{color:"#ffffff",weight:12,opacity:1});
        add(s.pts,{color:st.color,weight:preview?3:6,opacity:preview?.55:1});
        if(!preview){ add(s.pts,{color:"#ffffff",weight:2.2,opacity:.95,dashArray:"2 14",className:"route-flow"});
          [s.pts[0],s.pts[s.pts.length-1]].forEach(p=>L.circleMarker(p,{...base,radius:5,color:st.color,weight:3,fillColor:"#ffffff",fillOpacity:1}).addTo(layer)); } }
      prev=s.pts[s.pts.length-1]; pts.push(...s.pts); });
    if(end){ walk([prev,end]); pts.push(end); }
  } else if(r.path?.length>1){ walk(r.path); pts.push(...r.path); }
  else if(end){ walk([[c.lat,c.lng],end]); pts.push(end); }
  return pts;
}
function previewRoute(id){ if(!id||id===S.sel){ previewLayer.clearLayers(); return; } const c=S.cards.find(x=>x.listing_id===id); if(c&&c.lat!=null) drawRoute(previewLayer,c,true); }
function focusListing(id){
  drawPins(); previewLayer.clearLayers(); const c=S.cards.find(x=>x.listing_id===id); if(!c||c.lat==null) return;
  const pts=drawRoute(routeLayer,c,false), r=routeOf(c);
  if(pts.length>1) map.flyToBounds(pts,{...pads(),maxZoom:15,duration:1.1}); else map.flyTo([c.lat,c.lng],15,{duration:1});
  $("#routecard").dataset.lid=id; renderRouteCard(c,r); $("#routecard").classList.add("on"); $("#app").classList.add("route-on");
}
function renderRouteCard(c,r){
  $("#routecard").innerHTML=`<h4>${ic("train")}<span class="rn">${esc(c.name)}</span><span class="rto">${t("rc.to")}</span></h4>
   <div class="rstats"><span class="src ${r.method==="onemap"?"":"est"}">${r.method==="onemap"?t("dt.live"):t("dt.est")}</span><b class="num">${t("dt.min",{n:c.commute??"?"})}</b>${r.fare?`<span class="num">${t("rc.fare",{x:esc(r.fare)})}</span>`:""}${r.transfers!=null?`<span>${t("rc.transfers",{n:r.transfers})}</span>`:""}${r.walk_min?`<span>${t("rc.walk",{n:r.walk_min})}</span>`:""}</div>
   <div class="legs">${legChips(r)}</div>`;
}

/* ================================================================ session + boot */
function autosize(){ const ta=$("#input"); ta.style.height="auto"; ta.style.height=Math.min(160,ta.scrollHeight)+"px"; }
function welcome(){ return `<div class="text"><b>${t("hello.1")}</b></div><div class="text muted" style="margin-top:4px">${t("hello.2")}</div>`; }
function renderSugs(){ const sug=t("sug"); $("#sugs").innerHTML=sug.map((s,i)=>`<button class="sug" data-i="${i}" title="${esc(s)}">${esc(s)}</button>`).join("");
  $("#sugs").querySelectorAll(".sug").forEach(b=>b.onclick=()=>send(t("sug")[+b.dataset.i])); }
let sessionPromise=null;
async function startSession(silent){
  if(sessionPromise&&silent) return sessionPromise;
  sessionPromise=(async()=>{
    const r=await api("/api/session",{}); S={...S,sid:r.session_id,cards:[],dec:{},drafts:[],draftState:{},sel:null,results:null,view:"list",profile:r.profile||null,req:null,traceSid:null};
    $("#thread").innerHTML=""; pinLayer.clearLayers(); routeLayer.clearLayers(); $("#routecard").classList.remove("on"); $("#mapchip").style.display="none"; renderReq(null); density.setDim(false);
    const w=addAgent(welcome()); w.dataset.welcome="1";
    renderSugs(); renderList(); renderMsgs(); renderMem(); renderTabs(); refreshStatus();
  })();
  return sessionPromise;
}
$("#newBtn").onclick=()=>{ sessionPromise=null; startSession(false).then(()=>homeView(true)); };
$("#composer").onsubmit=e=>{ e.preventDefault(); send(); };
$("#input").addEventListener("input",autosize);
$("#input").addEventListener("keydown",e=>{ if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){ e.preventDefault(); send(); } });
$("#sideToggle").onclick=toggleSide;
window.addEventListener("resize",()=>map.invalidateSize({pan:false}));
$("#status").textContent=t("app.connecting");
/* language switch: re-render everything that is drawn by script; past messages keep their language */
window.addEventListener("lumen:lang",()=>{
  window.lumenData=fetch("/api/landing?lang="+I18N.lang).then(r=>r.json()).catch(()=>null);
  const w=document.querySelector("[data-welcome] .body"); if(w) w.innerHTML=welcome();
  if($("#sugs").children.length) renderSugs();
  renderReq(S.req); renderTabs(); renderList(); renderMsgs(); renderMem(); refreshStatus(); drawLegend();
  if(S.results) drawPins(); if($("#routecard").classList.contains("on")){ const c=S.cards.find(x=>x.listing_id===$("#routecard").dataset.lid); if(c) renderRouteCard(c,((c.evidence||[]).find(e=>e.field==="route")||{}).value||{}); }
  if(document.querySelector("#p-trace.on")) renderTrace(); if(document.querySelector("#p-eval.on")) renderEval();
});

/* ================================================================ API for the landing page */
window.App={
  send, tab, openDetail, map,
  prepare(){ map.invalidateSize({pan:false}); homeView(false); },
  project(lat,lng){ const p=map.latLngToContainerPoint([lat,lng]); return [p.x,p.y]; },
  showMap(){ $("#app").classList.add("map-in"); },
  showPanels(){ $("#app").classList.add("panels-in"); $("#app").setAttribute("aria-hidden","false"); },
  hide(){ $("#app").classList.remove("panels-in","map-in"); $("#app").setAttribute("aria-hidden","true"); },
  composerRect(){ return $("#composer").getBoundingClientRect(); },
  async enter(text){ await startSession(true); if(text) send(text); else setTimeout(()=>$("#input").focus(),300); },
  get state(){ return S; }
};
})();
