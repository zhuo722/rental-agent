"""The single entry point for Gemini calls.

Every LLM call in the project goes through `generate()`, which gives us:
  * structured output validated against a Pydantic schema,
  * a response cache keyed by (task, system prompt, prompt, schema) — identical calls
    cost no tokens, and LLM_MODE=replay runs the whole project with no API key,
  * a model chain: the preferred model first, falling back on quota errors (429),
  * polite retries with back-off (the free tier allows few requests per minute),
  * token accounting written to the trace for every call.
Callers must handle LLMUnavailable by using their deterministic fallback.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import threading
import time
from dataclasses import dataclass
from typing import TypeVar

from pydantic import BaseModel

from rental_agent.config import CACHE_DIR, env
from rental_agent.observability import trace

T = TypeVar("T", bound=BaseModel)
CACHE = CACHE_DIR / "llm"
_lock = threading.Lock()
_client = None
USAGE = {"calls": 0, "cache_hits": 0, "tokens_in": 0, "tokens_out": 0, "errors": 0}
# Every distinct call since the last clear() -> its token cost (recorded cost for cache hits). The task evals
# clear it per scenario, so they report what one scenario costs from an empty cache, whatever is cached now.
CALL_TOKENS: dict[str, int] = {}


class LLMUnavailable(RuntimeError):
    pass


@dataclass
class LLMResult:
    parsed: object
    text: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cached: bool = False


def model_chain(strong: bool = False) -> list[str]:
    fast = env("GEMINI_MODEL", "gemini-3.5-flash-lite")
    fallback = env("GEMINI_MODEL_FALLBACK", "gemini-3.1-flash-lite")
    chain = [fast, fallback]
    if strong and env("GEMINI_MODEL_STRONG"):
        chain.insert(0, env("GEMINI_MODEL_STRONG"))
    return list(dict.fromkeys(chain))


def _client_get():
    global _client
    if _client is None:
        from google import genai
        from google.genai import types
        if not (env("GOOGLE_API_KEY") or env("GOOGLE_GENAI_USE_VERTEXAI", "FALSE").upper() == "TRUE"):
            raise LLMUnavailable("no GOOGLE_API_KEY configured")
        _client = genai.Client(http_options=types.HttpOptions(timeout=60000))
    return _client


def _key(task: str, system: str, prompt: str, schema: type[BaseModel] | None, temperature: float) -> str:
    blob = json.dumps([task, system, prompt, schema.model_json_schema() if schema else None, temperature],
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def _cache_read(key: str) -> dict | None:
    p = CACHE / key[:2] / f"{key}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _cache_write(key: str, rec: dict) -> None:
    p = CACHE / key[:2] / f"{key}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")


def generate(task: str, system: str, prompt: str, schema: type[T] | None = None, *, temperature: float = 0.0,
             strong: bool = False, max_retries: int = 4) -> LLMResult:
    """Call Gemini (or the cache). Raises LLMUnavailable if no answer can be produced."""
    key = _key(task, system, prompt, schema, temperature)
    with trace.span("llm", "llm_call", task) as s:
        rec = None if env("LLM_CACHE", "on") == "off" else _cache_read(key)
        if rec is not None:
            USAGE["cache_hits"] += 1
            CALL_TOKENS.setdefault(key, int(rec.get("tokens_in") or 0) + int(rec.get("tokens_out") or 0))
            s.set(model=rec["model"], tokens_in=0, tokens_out=0, cached=True)
            parsed = schema.model_validate(rec["parsed"]) if schema and rec.get("parsed") is not None else None
            return LLMResult(parsed, rec["text"], rec["model"], 0, 0, cached=True)
        if env("LLM_MODE", "live") == "replay":
            s.set(status="degraded", reason="replay mode, not cached")
            raise LLMUnavailable("replay mode and this call was never recorded")
        from google.genai import types
        client = _client_get()
        config = types.GenerateContentConfig(system_instruction=system, temperature=temperature)
        if schema is not None:
            config.response_mime_type = "application/json"
            config.response_schema = schema
        last_err = None
        for model in model_chain(strong):
            for attempt in range(max_retries):
                try:
                    resp = client.models.generate_content(model=model, contents=prompt, config=config)
                    text = resp.text or ""
                    parsed = resp.parsed if schema is not None else None
                    if schema is not None and parsed is None:
                        parsed = schema.model_validate_json(text)
                    u = resp.usage_metadata
                    t_in, t_out = (u.prompt_token_count or 0), (u.candidates_token_count or 0) + \
                        (getattr(u, "thoughts_token_count", 0) or 0)
                    with _lock:
                        USAGE["calls"] += 1
                        USAGE["tokens_in"] += t_in
                        USAGE["tokens_out"] += t_out
                        CALL_TOKENS[key] = t_in + t_out
                    _cache_write(key, {"task": task, "model": model, "text": text,
                                       "parsed": parsed.model_dump(mode="json") if parsed is not None else None,
                                       "tokens_in": t_in, "tokens_out": t_out})
                    s.set(model=model, tokens_in=t_in, tokens_out=t_out, attempt=attempt)
                    return LLMResult(parsed, text, model, t_in, t_out)
                except Exception as e:                      # noqa: BLE001 — classify below
                    msg = str(e)
                    last_err = e
                    if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                        # "limit: 0" = this key has no quota for the model at all; daily caps won't reset soon.
                        if "limit: 0" in msg or "PerDay" in msg or "per day" in msg.lower():
                            break
                        if attempt == max_retries - 1:
                            break
                        m = re.search(r"retry(?:Delay)?['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", msg)
                        time.sleep(min(60, float(m.group(1)) + 1 if m else 4 * 2 ** attempt) + random.random())
                        continue
                    if "404" in msg or "NOT_FOUND" in msg or "is not supported" in msg:
                        break                               # model not available: next model
                    if any(c in msg for c in ("500", "503", "UNAVAILABLE", "DEADLINE", "timed out")):
                        time.sleep(2 * (attempt + 1))
                        continue
                    if schema is not None and "validation" in msg.lower():
                        break
                    break
        USAGE["errors"] += 1
        s.set(status="error", error=str(last_err)[:200])
        raise LLMUnavailable(f"all models failed: {str(last_err)[:200]}")


def available() -> bool:
    return env("LLM_MODE", "live") == "replay" or bool(env("GOOGLE_API_KEY")) or \
        env("GOOGLE_GENAI_USE_VERTEXAI", "FALSE").upper() == "TRUE"
