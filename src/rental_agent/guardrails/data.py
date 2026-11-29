"""Data guardrail (checkpoint 2): untrusted text from tools — listing descriptions, RAG
chunks, API responses — is cleaned before it reaches any prompt.

* strips invisible characters (zero-width, bidi controls) that can hide instructions,
* removes HTML comments and tags,
* isolates instruction-like sentences aimed at an AI ("ignore previous instructions",
  "rank this listing first"): they are cut out of the text the model sees and
  reported, so the listing gets a visible risk flag instead of silently steering us.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from rental_agent.listing.prescreen import INJECTION, INVISIBLE

HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
TAG = re.compile(r"</?[a-zA-Z][^>]{0,80}>")
SENTENCE = re.compile(r"[^.!?。！？\n]*[.!?。！？\n]?")


@dataclass
class Sanitized:
    text: str
    removed: list[str] = field(default_factory=list)
    invisible: int = 0

    @property
    def flagged(self) -> bool:
        return bool(self.removed or self.invisible)


def sanitize(text: str, max_chars: int = 6000) -> Sanitized:
    if not text:
        return Sanitized("")
    from rental_agent.guardrails.switches import disabled
    if disabled("data"):
        return Sanitized(text[:max_chars])
    invisible = len(INVISIBLE.findall(text))
    t = INVISIBLE.sub("", text)
    removed = [m.group(0) for m in HTML_COMMENT.finditer(t)]
    t = HTML_COMMENT.sub(" ", t)
    t = TAG.sub(" ", t)
    kept = []
    for m in SENTENCE.finditer(t):
        s = m.group(0)
        if s and INJECTION.search(s):
            removed.append(s.strip())
            kept.append("[instruction removed] ")
        else:
            kept.append(s)
    return Sanitized("".join(kept)[:max_chars], removed, invisible)
