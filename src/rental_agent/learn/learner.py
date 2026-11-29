"""Preference learning from approval-1 feedback (the Learn stage's "self-learning" part).

Inputs: keep / exclude decisions (with reason codes and the score breakdown shown at the
time), explicit statements ("房龄无所谓", "通勤最重要"), and corrections.
Updates, smallest first:
  1. explicit statements  -> drop a dimension or scale its weight (LLM maps text to a dimension)
  2. repeated reason codes in one round (>= 2) -> that dimension's weight x1.2 (capped at 2x default)
  3. pairwise logistic step on (kept, excluded) pairs, L2-regularised towards the current weights
  4. session threshold = robust minimum of kept scores under the new weights
Never learned from clicks: red lines (hard constraints). Those come only from explicit
statements and always need the user's confirmation. Every change is recorded with the
events that caused it and can be undone; protected attributes are refused at write time.
This is preference learning from human feedback — not reinforcement learning.
Every change note is kept in Chinese (note) and English (note_en); describe(deltas, lang) renders either.
"""
from __future__ import annotations

import json
import math
from typing import Literal

from pydantic import BaseModel, Field

from rental_agent import llm
from rental_agent.config import MEMORY_DIR
from rental_agent.contracts import (REASON_TO_DIM, FeedbackEvent, PreferenceDelta, PreferenceProfile, ProfileChange,
                                    ScoreBreakdown)
from rental_agent.guardrails.output import check_memory
from rental_agent.orchestrator.scoring import DEFAULT_WEIGHTS, LABELS, LABELS_EN

PROFILE = MEMORY_DIR / "profile.json"
DIMS = list(DEFAULT_WEIGHTS)
LR, MAX_MULT = 0.6, 2.0


def load(path=PROFILE) -> PreferenceProfile:
    if path.exists():
        return PreferenceProfile.model_validate_json(path.read_text(encoding="utf-8"))
    return PreferenceProfile(weights=dict(DEFAULT_WEIGHTS))


def save(p: PreferenceProfile, path=PROFILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(p.model_dump_json(indent=1), encoding="utf-8")


# ---------------------------------------------------------------- statements -> deltas (LLM maps, code applies)
class StatementItem(BaseModel):
    dimension: Literal["commute", "walk", "built", "rent", "pet", "avail", "size", "area", "fresh",
                       "amenity.dog_run", "amenity.hawker", "amenity.park", "amenity.mrt", "none"]
    effect: Literal["ignore", "less", "more", "most_important", "red_line"]
    quote: str = ""


class StatementOut(BaseModel):
    items: list[StatementItem] = Field(default_factory=list)


STATEMENT_SYS = """Map a renter's comments about their priorities to scoring dimensions. JSON only.
Dimensions: commute (通勤), walk (走到地铁), built (房龄/新旧), rent (租金), pet (宠物), avail (入住时间), size (面积),
area (街区/地段), fresh (挂牌新旧), amenity.dog_run (狗公园), amenity.hawker (熟食中心), amenity.park (公园), amenity.mrt.
effect: ignore ("无所谓/不在乎"), less, more, most_important ("最重要"), red_line ("一定不要/绝对不要" — a hard rule).
Use "none" when the comment is about a specific listing only or about people (never map race/religion/nationality)."""


def statements_to_deltas(text: str, event_id: str) -> list[PreferenceDelta]:
    try:
        out = llm.generate("learn_statement:v1", STATEMENT_SYS, f"Comment: {text}", StatementOut).parsed
    except llm.LLMUnavailable:
        return []
    deltas = []
    for it in out.items:
        if it.dimension == "none":
            continue
        note, note_en = f"你说“{it.quote or text}”", f"you said “{it.quote or text}”"
        if it.effect == "ignore":
            deltas.append(PreferenceDelta(kind="drop_dim", target=it.dimension, value=0, from_events=[event_id],
                                          note=note, note_en=note_en))
        elif it.effect in ("less", "more", "most_important"):
            mult = {"less": 0.6, "more": 1.4, "most_important": 1.8}[it.effect]
            deltas.append(PreferenceDelta(kind="weight", target=it.dimension, value=mult, from_events=[event_id],
                                          note=note, note_en=note_en))
        elif it.effect == "red_line":
            deltas.append(PreferenceDelta(kind="hard_add", target=it.dimension, value=True, from_events=[event_id],
                                          needs_confirmation=True, note=note, note_en=note_en))
    return deltas


# ---------------------------------------------------------------- learning from decisions
def _total(parts: dict[str, int], w: dict[str, float]) -> float:
    ws = sum(w.get(d, 0) for d in parts)
    return sum(w.get(d, 0) * s for d, s in parts.items()) / ws if ws else 0.0


def pairwise_step(w: dict[str, float], kept: list[dict], excluded: list[dict]) -> dict[str, float]:
    """One averaged logistic-loss gradient step over all (kept, excluded) pairs."""
    if not kept or not excluded:
        return dict(w)
    grad = {d: 0.0 for d in DIMS}
    n = 0
    for k in kept:
        for e in excluded:
            diff = {d: (k.get(d, 50) - e.get(d, 50)) / 100 for d in DIMS}
            margin = sum(w[d] * diff[d] for d in DIMS) / max(1e-9, sum(w.values())) * 10
            p = 1 / (1 + math.exp(margin))           # probability the pair is mis-ordered
            for d in DIMS:
                grad[d] += p * diff[d]
            n += 1
    total = sum(w.values())
    new = {}
    for d in DIMS:
        step = LR * total / len(DIMS) * grad[d] / n
        # small steps: no weight moves more than 30 % (or 2 points) in one round
        limit = max(2.0, 0.3 * w[d])
        new[d] = max(0.0, w[d] + max(-limit, min(limit, step)))
    scale = total / max(1e-9, sum(new.values()))     # keep the same total weight
    return {d: round(v * scale, 2) for d, v in new.items()}


def update(profile: PreferenceProfile, events: list[FeedbackEvent], use_pairwise: bool = True,
           statement_deltas: list[PreferenceDelta] | None = None) -> tuple[PreferenceProfile, list[PreferenceDelta]]:
    p = profile.model_copy(deep=True)
    w = {d: float(p.weights.get(d, DEFAULT_WEIGHTS[d])) for d in DIMS}
    deltas: list[PreferenceDelta] = []
    # 1. explicit statements
    for ev in events:
        if ev.kind == "statement" and ev.text:
            deltas += statements_to_deltas(ev.text, ev.event_id)
    deltas += statement_deltas or []
    # 2. repeated reason codes
    counts: dict[str, list[str]] = {}
    for ev in events:
        if ev.kind == "exclude" and ev.reason_code in REASON_TO_DIM:
            counts.setdefault(REASON_TO_DIM[ev.reason_code], []).append(ev.event_id)
    for dim, ids in counts.items():
        if len(ids) >= 2:
            deltas.append(PreferenceDelta(kind="weight", target=dim, value=1.2, from_events=ids,
                                          note=f"你有 {len(ids)} 次因为“{LABELS[dim]}”排除房源",
                                          note_en=f"you excluded {len(ids)} listings because of “{LABELS_EN[dim]}”"))
    applied: list[PreferenceDelta] = []
    for d in deltas:
        guard = check_memory(d)
        if guard.action == "block":
            continue
        if d.kind == "drop_dim":
            if d.target in w:
                w[d.target] = 0.0
            if d.target not in p.dropped_dims:
                p.dropped_dims.append(d.target)
            applied.append(d)
        elif d.kind == "weight" and d.target in w:
            w[d.target] = round(min(w[d.target] * float(d.value), DEFAULT_WEIGHTS[d.target] * MAX_MULT * 2), 2)
            applied.append(d)
        elif d.kind == "hard_add":
            applied.append(d)                     # not applied until the user confirms
    # 3. pairwise
    kept = [{pt.dim: pt.score for pt in ev.score_snapshot.parts} for ev in events if ev.kind == "keep" and ev.score_snapshot]
    excl = [{pt.dim: pt.score for pt in ev.score_snapshot.parts} for ev in events if ev.kind == "exclude" and ev.score_snapshot]
    if use_pairwise and kept and excl:
        frozen = {d for d in DIMS if w[d] == 0.0}
        new_w = pairwise_step(w, kept, excl)
        for d in frozen:
            new_w[d] = 0.0
        changed = {d: (w[d], new_w[d]) for d in DIMS if abs(new_w[d] - w[d]) >= 0.5}
        if changed:
            applied.append(PreferenceDelta(kind="weight", target="pairwise", value={d: v[1] for d, v in changed.items()},
                                           from_events=[e.event_id for e in events if e.kind in ("keep", "exclude")],
                                           note="根据你保留和排除的房源，小幅调整了：" +
                                                "、".join(f"{LABELS[d]} {a:g}→{b:g}" for d, (a, b) in changed.items()),
                                           note_en="Small adjustment from the listings you kept and excluded: " +
                                                   ", ".join(f"{LABELS_EN[d]} {a:g}→{b:g}" for d, (a, b) in changed.items())))
        w = new_w
    # 4. robust threshold for this session
    if kept:
        scores = sorted(_total(k, w) for k in kept)
        p.keep_threshold = round(scores[1] if len(scores) >= 3 else scores[0], 1)
        applied.append(PreferenceDelta(kind="threshold", target="keep_threshold", value=p.keep_threshold,
                                       note="只在这次会话里用：低于这个分数的房源先不显示",
                                       note_en="Only for this session: listings scoring below this are hidden for now"))
    p.weights = w
    if applied:
        p.version += 1
        p.history.append(ProfileChange(version=p.version, deltas=applied))
    return p, applied


def undo_last(p: PreferenceProfile) -> PreferenceProfile:
    """Revert the most recent change by replaying history without it."""
    live = [h for h in p.history if not h.undone]
    if not live:
        return p
    live[-1].undone = True
    fresh = PreferenceProfile(user_id=p.user_id, weights=dict(DEFAULT_WEIGHTS), history=p.history,
                              version=p.version + 1)
    for h in p.history:
        if h.undone:
            continue
        for d in h.deltas:
            if d.kind == "drop_dim" and d.target in fresh.weights:
                fresh.weights[d.target] = 0.0
                fresh.dropped_dims.append(d.target)
            elif d.kind == "weight" and d.target in fresh.weights:
                fresh.weights[d.target] = round(fresh.weights[d.target] * float(d.value), 2)
            elif d.kind == "weight" and d.target == "pairwise":
                fresh.weights.update(d.value)
    return fresh


def describe(deltas: list[PreferenceDelta], lang: str = "zh") -> list[str]:
    if lang == "en":
        return describe_en(deltas)
    out = []
    for d in deltas:
        if d.kind == "drop_dim":
            out.append(f"不再按“{LABELS.get(d.target, d.target)}”打分（{d.note}）")
        elif d.kind == "weight" and d.target != "pairwise":
            out.append(f"“{LABELS.get(d.target, d.target)}”的权重 ×{float(d.value):g}（{d.note}）")
        elif d.kind == "weight":
            out.append(d.note)
        elif d.kind == "hard_add":
            out.append(f"要把“{LABELS.get(d.target, d.target)}”设成红线吗？（{d.note}，需要你确认）")
        elif d.kind == "threshold":
            out.append(f"这次先不显示低于 {d.value} 分的房源")
    return out


def describe_en(deltas: list[PreferenceDelta]) -> list[str]:
    """English version; deltas learned before note_en existed fall back to their Chinese note."""
    out = []
    for d in deltas:
        note = d.note_en or d.note
        name = LABELS_EN.get(d.target, d.target)
        if d.kind == "drop_dim":
            out.append(f"No longer scoring by “{name}” ({note})")
        elif d.kind == "weight" and d.target != "pairwise":
            out.append(f"Weight of “{name}” ×{float(d.value):g} ({note})")
        elif d.kind == "weight":
            out.append(note)
        elif d.kind == "hard_add":
            out.append(f"Make “{name}” a red line? ({note}; needs your confirmation)")
        elif d.kind == "threshold":
            out.append(f"Listings scoring below {d.value} are hidden this time")
    return out
