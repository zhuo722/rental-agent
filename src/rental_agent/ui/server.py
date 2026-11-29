"""Web app: FastAPI backend + one-page front-end (chat, map, approvals, memory, trace, evaluation).

    PYTHONPATH=src .venv/bin/python -m rental_agent.ui.server        # http://127.0.0.1:8000

All logic lives in ChatAgent; this file only exposes it over HTTP. Approvals made by
clicking buttons go through exactly the same code paths as typed replies.

Reply language: every POST accepts an optional "lang" ("zh" default | "en"; anything else = zh).
On /api/session it sets the session's language; on /api/chat, /api/shortlist, /api/send and
/api/relax it applies to that request and becomes the session's language from then on.
GET /api/landing?lang=en returns the landing data in English. Responses keep the same keys in
both languages.
"""
from __future__ import annotations

import gc
import json
import threading
from datetime import datetime
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from rental_agent.config import ROOT
from rental_agent.contracts import new_id
from rental_agent.geo.transit import load_graph
from rental_agent.learn import learner
from rental_agent.observability import trace
from rental_agent.orchestrator.chat import ChatAgent, Reply, profile_payload, requirement_payload

STATIC = Path(__file__).parent / "static"
app = FastAPI(title="SG Rental Agent")
app.add_middleware(GZipMiddleware, minimum_size=2000)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
_agents: dict[str, ChatAgent] = {}
_lock = threading.Lock()


def agent(session_id: str) -> ChatAgent:
    a = _agents.get(session_id)
    if a is None:
        raise HTTPException(404, "unknown session")
    return a


def pack(a: ChatAgent, r: Reply, trace_id: str | None = None) -> dict:
    if trace_id and "trace_id" not in r.data:
        r.data["trace_id"] = trace_id
    return {"text": r.text, "kind": r.kind, "data": r.data, "plan": r.plan, "intents": r.intents,
            "pending": a.pending, "profile": profile_payload(a.profile, a.lang),
            "requirement": requirement_payload(a.req, a.lang)}


class SessionIn(BaseModel):
    lang: str | None = None


class ChatIn(BaseModel):
    session_id: str
    message: str
    lang: str | None = None


class ShortlistIn(BaseModel):
    session_id: str
    decisions: list[dict]
    lang: str | None = None


class SendIn(BaseModel):
    session_id: str
    action: str
    n: int | str
    body: str | None = None
    lang: str | None = None


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.post("/api/session")
def new_session(body: SessionIn | None = Body(default=None), lang: str | None = None):
    """Optional JSON body {"lang": "en"} (or ?lang=en); no body = Chinese, as before."""
    sid = new_id("web")
    with _lock:
        _agents[sid] = a = ChatAgent(session_id=sid, lang=(body.lang if body and body.lang else lang) or "zh")
    # the learned profile is shared across sessions, so a new page already shows what was learned before
    return {"session_id": sid, "lang": a.lang, "profile": profile_payload(a.profile, a.lang)}


@app.post("/api/chat")
def chat(body: ChatIn):
    a = agent(body.session_id)
    with _lock:
        return pack(a, a.handle(body.message, lang=body.lang))


@app.post("/api/shortlist")
def shortlist(body: ShortlistIn):
    a = agent(body.session_id)
    if not a.session.result:
        raise HTTPException(400, "no shortlist yet")
    with _lock, trace.session(a.session_id), trace.turn() as tid:
        a.set_lang(body.lang)
        r = a.apply_shortlist([dict(d, channel="ui") for d in body.decisions])
    return pack(a, r, tid)


@app.post("/api/send")
def send(body: SendIn):
    a = agent(body.session_id)
    if not a.send_approval:
        raise HTTPException(400, "no drafts awaiting approval")
    with _lock, trace.session(a.session_id), trace.turn() as tid:
        a.set_lang(body.lang)
        r = a.on_send({"action": body.action, "n": body.n, "body": body.body})
    return pack(a, r, tid)


@app.post("/api/relax")
def relax(body: dict):
    a = agent(body["session_id"])
    with _lock, trace.session(a.session_id), trace.turn() as tid:
        a.set_lang(body.get("lang"))
        r = a.apply_relax(int(body["index"]))
    return pack(a, r, tid)


@app.post("/api/profile/undo")
def undo(body: dict):
    a = agent(body["session_id"])
    a.set_lang(body.get("lang"))
    a.profile = learner.undo_last(a.profile)
    learner.save(a.profile, a.profile_path)
    return {"profile": profile_payload(a.profile, a.lang)}


@app.get("/api/trace/sessions")
def trace_sessions(limit: int = 120):
    """Sessions that have a trace on disk, newest first: earlier web chats and replayed
    evaluation / CLI runs, so the run panel can show more than the current chat."""
    from rental_agent.config import TRACE_DIR
    files = sorted(TRACE_DIR.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True) if TRACE_DIR.exists() else []
    out = []
    for f in [f for f in files if f.stem != "no-session"][:limit]:
        first, turns = "", set()
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                turns.add(e.get("trace_id"))
                if not first and e.get("kind") == "user_msg":
                    first = e.get("input_digest") or ""
        if turns:
            out.append({"session_id": f.stem, "turns": len(turns), "first": first[:80],
                        "mtime": datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds")})
    return {"sessions": out}


@app.get("/api/trace")
def get_trace(session_id: str, trace_id: str | None = None, since: str | None = None):
    events = trace.load(session_id)
    if trace_id:
        events = [e for e in events if e.trace_id == trace_id]
    if since:
        cut = datetime.fromisoformat(since.replace("Z", "+00:00"))
        events = [e for e in events if e.ts_end > cut]
    return {"events": [e.model_dump(mode="json") for e in events[-400:]]}


@app.get("/api/status")
def status():
    from rental_agent import llm
    from rental_agent.config import env
    return {"model": llm.model_chain()[0], "llm": llm.available(), "onemap": bool(env("ONEMAP_EMAIL")),
            "usage": llm.USAGE, "guardrail_mode": env("GUARDRAIL_MODE", "enforce")}


@app.get("/api/reports/data")
def reports_data():
    folder = ROOT / "evals" / "reports"
    out = {}
    for name in ("learn", "redteam", "tasks", "components"):
        p = folder / f"{name}.json"
        if p.exists():
            out[name] = json.loads(p.read_text(encoding="utf-8"))
    return out


@app.get("/api/outbox")
def outbox():
    from rental_agent.config import OUTBOX_DIR
    p = OUTBOX_DIR / "sent.jsonl"
    rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []
    return {"sent": rows[-50:]}


@app.get("/api/reports")
def reports():
    folder = ROOT / "evals" / "reports"
    out = {}
    for p in sorted(folder.glob("*.md")) if folder.exists() else []:
        out[p.stem] = p.read_text(encoding="utf-8")
    return out


@app.get("/api/landing")
def landing_data(lang: str | None = None):
    from rental_agent.ui import landing
    return landing.payload(lang)


@app.get("/api/map/base")
def map_base():
    g = load_graph()
    lines: dict[str, list] = {}
    for code, s in sorted(g.st.items(), key=lambda kv: (kv[1].line, kv[1].number)):
        lines.setdefault(s.line, []).append([s.lat, s.lng, code, s.name])
    return {"lines": lines}


@app.on_event("startup")
def _warm_up() -> None:
    """Background warm-up so the first search and the first page load do not wait: read the
    snapshot, load (or compute and save) every listing's request-independent facts, then build
    the landing data in both languages. Requests that arrive earlier simply do the work themselves."""
    def run():
        from rental_agent.data.snapshot import load_snapshot
        from rental_agent.listing.agent import warm
        from rental_agent.ui import landing
        try:
            warm(load_snapshot())
            for lang in ("zh", "en"):
                landing.payload(lang)
        except Exception as e:                    # never take the server down over a cache
            print("warm-up failed:", e)
        # The snapshot and its caches are a few hundred thousand long-lived objects; moving them out of
        # the garbage collector's view makes every later search about twice as fast.
        gc.collect()
        gc.freeze()
    threading.Thread(target=run, name="warm-up", daemon=True).start()


def main(host: str = "127.0.0.1", port: int = 8000) -> None:
    import uvicorn
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
