"""Translate free-text must-haves ("楼下要有超市", "near a dog park") into amenity needs.

The LLM maps each phrase onto a closed set of types; code then enforces that the
type has a real dataset behind it (otherwise "unsupported" — we say so instead of
pretending) and fills default walking limits.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from rental_agent import llm
from rental_agent.contracts import AmenityNeed
from rental_agent.geo import amenities as am
from rental_agent.geo.agent import translate_needs_keywords

SYSTEM = """Map each phrase about a home's surroundings to one amenity type. Output JSON only.
Types: mrt (MRT/LRT station), hawker (hawker centre / food centre), supermarket, park, dog_run, unsupported
(anything else: gym, pool, school, clinic, mall, bus stop, ...).
max_walk_min: only if the user gave a walking time or distance ("5 分钟" -> 5; "500m" -> 7); otherwise null.
strength: "must" for 一定/必须/要有/must/need; otherwise "nice"."""


class One(BaseModel):
    phrase: str
    amenity_type: Literal["mrt", "hawker", "supermarket", "park", "dog_run", "unsupported"]
    max_walk_min: int | None = None
    strength: Literal["must", "nice"] = "nice"


class Out(BaseModel):
    items: list[One] = Field(default_factory=list)


def translate(needs: list[AmenityNeed]) -> list[AmenityNeed]:
    if not needs:
        return []
    phrases = "\n".join(f"- {n.raw_text}" for n in needs)
    try:
        out = llm.generate("translate_needs:v1", SYSTEM, f"Phrases:\n{phrases}", Out).parsed
    except llm.LLMUnavailable:
        return translate_needs_keywords(needs)
    by_phrase = {i.phrase.strip(): i for i in out.items}
    result = []
    for k, n in enumerate(needs):
        it = by_phrase.get(n.raw_text.strip()) or (out.items[k] if k < len(out.items) else None)
        n = n.model_copy()
        if it is None:
            result.extend(translate_needs_keywords([n]))
            continue
        t = it.amenity_type
        has_data = t != "unsupported" and bool(am.load(t)[1])
        n.amenity_type = t if t != "unsupported" else None
        n.supported = has_data
        n.strength = "must" if (it.strength == "must" or n.strength == "must") else "nice"
        n.max_walk_min = (it.max_walk_min or n.max_walk_min or am.DEFAULT_MAX_WALK.get(t)) if has_data else None
        result.append(n)
    return result
