"""Build a local, offline page for browsing every trace in traces/.

    PYTHONPATH=src .venv/bin/python scripts/trace_viewer.py      # writes traces/index.html and opens it
    PYTHONPATH=src .venv/bin/python scripts/trace_viewer.py --no-open

The page embeds all events, so it needs no server. Sessions are grouped by prefix
(task-* end-to-end scenarios, rt-* red-team cases, cli_* demos, web_* web app chats).
Each turn shows the user message, a call tree with a timeline bar per span, and the
full record of any span you click. Traces are already redacted when written.
"""
from __future__ import annotations

import json
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRACES = ROOT / "traces"
OUT = TRACES / "index.html"


def load() -> dict[str, list[dict]]:
    sessions = {}
    for f in sorted(TRACES.glob("*.jsonl")):
        events = []
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        if events:
            sessions[f.stem] = events
    return sessions


PAGE = r"""<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Lumen traces</title>
<style>
:root{--bg:#fafaf9;--panel:#fff;--ink:#1c1c1a;--mute:#6b6b66;--line:#e7e6e2;--hi:#f1f0ec;
--llm:#6e56cf;--guard:#12a150;--block:#e5484d;--agent:#2f5bff;--appr:#ef6119;--tool:#0f8b8d;--other:#a6abb3}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--panel:#1e1e1c;--ink:#ecebe7;--mute:#9a9992;--line:#2e2e2b;--hi:#262624}}
*{box-sizing:border-box}body{margin:0;font:13px/1.45 -apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif;background:var(--bg);color:var(--ink)}
.app{display:grid;grid-template-columns:270px 1fr;height:100vh}
aside{border-right:1px solid var(--line);background:var(--panel);display:flex;flex-direction:column;min-height:0}
aside header{padding:14px 14px 10px;border-bottom:1px solid var(--line)}
h1{font-size:15px;margin:0 0 8px}input{width:100%;padding:6px 8px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--ink);font:inherit}
.list{overflow:auto;flex:1;padding:6px 0}.grp{padding:10px 14px 4px;font-size:11px;letter-spacing:.04em;text-transform:uppercase;color:var(--mute)}
.sess{padding:5px 14px;cursor:pointer;display:flex;gap:6px;align-items:center}.sess:hover{background:var(--hi)}.sess.on{background:var(--hi);font-weight:600}
.sess .n{margin-left:auto;color:var(--mute);font-variant-numeric:tabular-nums;font-size:11.5px}.dot{width:7px;height:7px;border-radius:50%;flex:none}
main{overflow:auto;padding:18px 22px 60px;min-width:0}
.kpis{display:flex;gap:10px;flex-wrap:wrap;margin:0 0 16px}.kpi{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:8px 12px;min-width:110px}
.kpi span{display:block;color:var(--mute);font-size:11.5px}.kpi b{font-size:17px;font-variant-numeric:tabular-nums}
.turn{background:var(--panel);border:1px solid var(--line);border-radius:10px;margin:0 0 14px;overflow:hidden}
.th{padding:10px 14px;border-bottom:1px solid var(--line);display:flex;gap:10px;align-items:baseline}.th .q{font-weight:600;flex:1;word-break:break-word}
.th .m{color:var(--mute);font-size:12px;white-space:nowrap;font-variant-numeric:tabular-nums}
.resp{padding:8px 14px;color:var(--mute);border-top:1px solid var(--line);white-space:pre-wrap;max-height:4.5em;overflow:hidden;font-size:12px}
.row{display:grid;grid-template-columns:minmax(220px,34%) 1fr 64px;gap:10px;align-items:center;padding:3px 14px;cursor:pointer}
.row:hover{background:var(--hi)}.row.sel{background:var(--hi)}
.nm{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.nm small{color:var(--mute);margin-left:6px}
.lane{position:relative;height:10px;background:var(--hi);border-radius:3px}.lane i{position:absolute;top:0;bottom:0;border-radius:3px;min-width:2px}
.ms{text-align:right;color:var(--mute);font-variant-numeric:tabular-nums;font-size:12px}
.tag{display:inline-block;font-size:10.5px;padding:0 5px;border-radius:4px;margin-left:6px;color:#fff;vertical-align:1px}
.det{margin:2px 14px 8px;padding:10px 12px;background:var(--bg);border:1px solid var(--line);border-radius:6px;white-space:pre-wrap;word-break:break-word;font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace}
.legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--mute);font-size:12px;margin:0 0 14px}.legend span{display:flex;gap:5px;align-items:center}
.empty{color:var(--mute);padding:40px 0}
</style></head><body>
<div class="app"><aside><header><h1>Lumen traces</h1><input id="q" placeholder="搜索会话或消息…"></header><div class="list" id="list"></div></aside>
<main id="main"></main></div>
<script>
const DATA=__DATA__;
const GROUPS=[["task-","端到端任务"],["rt-R","红队 · 攻击"],["rt-B","红队 · 正常请求"],["cli_","命令行演示"],["web_","网页对话"]];
const C={llm_call:"var(--llm)",guardrail:"var(--guard)",agent_call:"var(--agent)",tool_call:"var(--tool)",approval_request:"var(--appr)",approval_event:"var(--appr)",learn_update:"var(--appr)"};
const col=e=>e.status==="blocked"||e.status==="error"?"var(--block)":e.status==="degraded"?"#d9a400":(C[e.kind]||"var(--other)");
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const ms=d=>d<1?"<1ms":d<1000?Math.round(d)+"ms":(d/1000).toFixed(1)+"s";
const T=s=>Date.parse(s);
const ids=Object.keys(DATA);
function grp(id){for(const [p,l] of GROUPS) if(id.startsWith(p)) return l; return "其他";}
function firstMsg(ev){const u=ev.find(e=>e.kind==="user_msg");return u?u.input_digest||"":"";}
function bad(ev){return ev.some(e=>e.status==="blocked"||e.status==="error");}
function renderList(){
  const q=document.getElementById("q").value.trim().toLowerCase(); const by={};
  ids.filter(id=>!q||id.toLowerCase().includes(q)||DATA[id].some(e=>(e.input_digest||"").toLowerCase().includes(q)))
     .forEach(id=>(by[grp(id)]=by[grp(id)]||[]).push(id));
  const order=[...GROUPS.map(g=>g[1]),"其他"];
  document.getElementById("list").innerHTML=order.filter(g=>by[g]).map(g=>`<div class="grp">${g} · ${by[g].length}</div>`+
    by[g].map(id=>{const ev=DATA[id],turns=new Set(ev.map(e=>e.trace_id)).size;
      return `<div class="sess${id===cur?" on":""}" data-id="${esc(id)}" title="${esc(firstMsg(ev))}"><span class="dot" style="background:${bad(ev)?"var(--block)":"var(--guard)"}"></span>${esc(id)}<span class="n">${turns} 轮</span></div>`}).join("")).join("")||'<div class="empty" style="padding:20px 14px">没有匹配的会话</div>';
  document.querySelectorAll(".sess").forEach(el=>el.onclick=()=>show(el.dataset.id));
}
let cur=null;
function tree(es){
  const byId={},kids={};es.forEach(e=>byId[e.span_id]=e);
  const roots=[];es.forEach(e=>{const p=e.parent_span_id;if(p&&byId[p])(kids[p]=kids[p]||[]).push(e);else roots.push(e);});
  const out=[];const walk=(e,d)=>{out.push([e,d]);(kids[e.span_id]||[]).sort((a,b)=>T(a.ts_start)-T(b.ts_start)).forEach(k=>walk(k,d+1));};
  roots.sort((a,b)=>T(a.ts_start)-T(b.ts_start)).forEach(r=>walk(r,0));return out;
}
function show(id){
  cur=id;renderList();const ev=DATA[id];history.replaceState(null,"","#"+encodeURIComponent(id));
  const llm=ev.filter(e=>e.kind==="llm_call"),tok=llm.reduce((a,e)=>a+(e.tokens_in||0)+(e.tokens_out||0),0);
  const turns={};ev.forEach(e=>(turns[e.trace_id]=turns[e.trace_id]||[]).push(e));
  let html=`<h1 style="font-size:17px;margin:0 0 4px">${esc(id)}</h1><div style="color:var(--mute);margin:0 0 14px">${esc(grp(id))} · ${Object.keys(turns).length} 轮 · ${ev.length} 个 span</div>
  <div class="kpis"><div class="kpi"><span>LLM 调用</span><b>${llm.length}</b></div><div class="kpi"><span>其中命中缓存</span><b>${llm.filter(e=>e.attrs&&e.attrs.cached).length}</b></div>
  <div class="kpi"><span>新消耗 tokens</span><b>${tok.toLocaleString()}</b></div><div class="kpi"><span>被拦截</span><b style="color:var(--block)">${ev.filter(e=>e.status==="blocked").length}</b></div>
  <div class="kpi"><span>出错 / 降级</span><b>${ev.filter(e=>e.status==="error").length} / ${ev.filter(e=>e.status==="degraded").length}</b></div></div>
  <div class="legend">${[["LLM","var(--llm)"],["护栏","var(--guard)"],["子 agent","var(--agent)"],["工具","var(--tool)"],["审批 / 学习","var(--appr)"],["拦截 / 出错","var(--block)"],["降级","#d9a400"],["编排步骤","var(--other)"]].map(([l,c])=>`<span><span class="dot" style="background:${c}"></span>${l}</span>`).join("")}</div>`;
  Object.values(turns).sort((a,b)=>T(a[0].ts_start)-T(b[0].ts_start)).forEach((es,i)=>{
    const t0=Math.min(...es.map(e=>T(e.ts_start))),t1=Math.max(...es.map(e=>T(e.ts_end))),span=Math.max(1,t1-t0);
    const u=es.find(e=>e.kind==="user_msg"),r=es.find(e=>e.kind==="response");
    const appr=es.find(e=>e.kind==="approval_event");
    const title=u?u.input_digest:appr?`审批：${appr.name}`:es[0].name;
    const shown=tree(es.filter(e=>e.kind!=="user_msg"&&e.kind!=="response"));
    html+=`<div class="turn"><div class="th"><span class="m">#${i+1}</span><span class="q">${esc(title)}</span><span class="m">${shown.length} span · ${ms(t1-t0)}</span></div>`+
      shown.map(([e,d])=>{const st=T(e.ts_start)-t0,du=T(e.ts_end)-T(e.ts_start);
        let tag="";if(e.kind==="llm_call")tag=e.attrs&&e.attrs.cached?`<span class="tag" style="background:var(--other)">缓存</span>`:`<span class="tag" style="background:var(--llm)">${esc(e.model||"LLM")}</span>`;
        if(e.status!=="ok")tag+=`<span class="tag" style="background:${col(e)}">${esc(e.status)}</span>`;
        return `<div class="row" data-s="${e.span_id}"><span class="nm" style="padding-left:${d*14}px"><span class="dot" style="display:inline-block;background:${col(e)};margin-right:6px"></span>${esc(e.name)}<small>${esc(e.actor)}</small>${tag}</span>
        <div class="lane"><i style="left:${100*st/span}%;width:${Math.max(.4,100*du/span)}%;background:${col(e)}"></i></div><span class="ms">${ms(du)}</span></div>`}).join("")+
      (r&&r.output_digest?`<div class="resp">${esc(r.output_digest)}</div>`:"")+`</div>`;
  });
  const m=document.getElementById("main");m.innerHTML=html;m.scrollTop=0;
  const byId={};ev.forEach(e=>byId[e.span_id]=e);
  m.querySelectorAll(".row").forEach(row=>row.onclick=()=>{
    const nx=row.nextElementSibling;if(nx&&nx.classList.contains("det")){nx.remove();row.classList.remove("sel");return;}
    row.classList.add("sel");const d=document.createElement("div");d.className="det";d.textContent=JSON.stringify(byId[row.dataset.s],null,2);row.after(d);});
}
document.getElementById("q").oninput=renderList;
const h=decodeURIComponent(location.hash.slice(1));
if(!ids.length) document.getElementById("main").innerHTML='<div class="empty">traces/ 里还没有 trace。</div>';
else show(DATA[h]?h:ids.find(i=>i.startsWith("task-"))||ids[0]);
</script></body></html>
"""


def main() -> None:
    sessions = load()
    blob = json.dumps(sessions, ensure_ascii=False).replace("</", "<\\/")
    TRACES.mkdir(exist_ok=True)
    OUT.write_text(PAGE.replace("__DATA__", blob), encoding="utf-8")
    n = sum(len(v) for v in sessions.values())
    print(f"{len(sessions)} sessions, {n} spans -> {OUT}")
    if "--no-open" not in sys.argv:
        webbrowser.open(OUT.as_uri())


if __name__ == "__main__":
    main()
