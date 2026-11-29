"""Trace logging: one JSON line per step, written to traces/{session_id}.jsonl.

Usage:
    with trace.session("sess_1"), trace.turn():
        with trace.span("orchestrator", "intent", "classify") as s:
            ...
            s.set(model="gemini-…", tokens_in=120, tokens_out=30, output="new_search")

Nothing personal is written: inputs/outputs are stored as short redacted digests.
Spans nest (parent_span_id), so a viewer can draw the call tree and a timeline.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from rental_agent.config import TRACE_DIR
from rental_agent.contracts import GuardrailDecision, TraceEvent
from rental_agent.guardrails.pii import redact

_session: contextvars.ContextVar[str] = contextvars.ContextVar("session", default="no-session")
_trace: contextvars.ContextVar[str] = contextvars.ContextVar("trace", default="no-trace")
_parent: contextvars.ContextVar[str | None] = contextvars.ContextVar("parent", default=None)

TRACE_DIR_OVERRIDE: Path | None = None
MEMORY: list[TraceEvent] = []          # recent events, for the UI and tests
MEMORY_LIMIT = 5000


def _id() -> str:
    return uuid.uuid4().hex[:12]


def digest(value, limit: int = 160) -> str | None:
    if value is None:
        return None
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    short = redact(text).text
    if len(short) > limit:
        short = short[:limit] + f"…(+{len(text) - limit} chars, sha {hashlib.sha256(text.encode()).hexdigest()[:8]})"
    return short


@contextmanager
def session(session_id: str):
    tok = _session.set(session_id)
    try:
        yield session_id
    finally:
        _session.reset(tok)


@contextmanager
def turn(trace_id: str | None = None):
    """One user turn = one trace id."""
    tok = _trace.set(trace_id or _id())
    try:
        yield _trace.get()
    finally:
        _trace.reset(tok)


def current() -> tuple[str, str, str | None]:
    return _session.get(), _trace.get(), _parent.get()


def bind(fn):
    """Wrap fn so that, run in a worker thread, it logs under the caller's session, turn and parent span.

    Thread pools do not inherit context variables; without this, spans from workers would be
    written to traces/no-session.jsonl. Each call gets its own copy, so one wrapper is safe to
    use from many threads at once (pool.map).
    """
    ctx = contextvars.copy_context()

    def wrapper(*a, **kw):
        return ctx.copy().run(fn, *a, **kw)
    return wrapper


class Span:
    def __init__(self, actor: str, kind: str, name: str, attrs: dict):
        self.actor, self.kind, self.name = actor, kind, name
        self.span_id = _id()
        self.status = "ok"
        self.fields: dict = {}
        self.attrs = dict(attrs)

    def set(self, **kw) -> None:
        for k in ("model", "tokens_in", "tokens_out"):
            if k in kw:
                self.fields[k] = kw.pop(k)
        if "input" in kw:
            self.fields["input_digest"] = digest(kw.pop("input"))
        if "output" in kw:
            self.fields["output_digest"] = digest(kw.pop("output"))
        if "guardrail" in kw:
            g = kw.pop("guardrail")
            self.fields["guardrail"] = g if isinstance(g, GuardrailDecision) else GuardrailDecision(**g)
        if "status" in kw:
            self.status = kw.pop("status")
        self.attrs.update(kw)


@contextmanager
def span(actor: str, kind: str, name: str, **attrs):
    s = Span(actor, kind, name, attrs)
    session_id, trace_id, parent = current()
    tok = _parent.set(s.span_id)
    start = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    try:
        yield s
    except Exception as e:
        s.status = "error"
        s.attrs["error"] = f"{type(e).__name__}: {e}"[:300]
        raise
    finally:
        _parent.reset(tok)
        s.attrs["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        ev = TraceEvent(trace_id=trace_id, span_id=s.span_id, parent_span_id=parent, session_id=session_id,
                        actor=actor, kind=kind, name=name, ts_start=start, ts_end=datetime.now(timezone.utc),
                        status=s.status, attrs=s.attrs, **s.fields)
        write(ev)


def event(actor: str, kind: str, name: str, **attrs) -> None:
    """A zero-duration record (e.g. a guardrail decision or an approval)."""
    with span(actor, kind, name) as s:
        s.set(**attrs)


def write(ev: TraceEvent) -> None:
    MEMORY.append(ev)
    if len(MEMORY) > MEMORY_LIMIT:
        del MEMORY[: len(MEMORY) - MEMORY_LIMIT]
    folder = TRACE_DIR_OVERRIDE or TRACE_DIR
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{ev.session_id}.jsonl").open("a", encoding="utf-8") as f:
        f.write(ev.model_dump_json(exclude_none=True) + "\n")


def load(session_id: str) -> list[TraceEvent]:
    path = (TRACE_DIR_OVERRIDE or TRACE_DIR) / f"{session_id}.jsonl"
    if not path.exists():
        return []
    return [TraceEvent.model_validate_json(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
