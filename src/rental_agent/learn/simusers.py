"""Simulated users with hidden preferences, for an honest before/after evaluation of Learn.

Each simulated user has hidden weights over the scoring dimensions plus hidden dislikes.
Protocol per user (no LLM needed, fully reproducible with a seed):
  round 1  show the top 10 by the current weights; the user keeps the ones in the top 30 %
           of *their* utility among those shown, excludes the rest with the reason code of the
           dimension that hurt most, flips 10 % of decisions (people are inconsistent) and, for a
           dimension they ignore, says "I don't care about X" with probability 0.5;
  learn    the learner updates the weights;
  round 2+ rank only listings never shown before (no evaluating on training data) and measure
           NDCG@10 / P@5 against the hidden utility.
Compared methods: no learning, the old "minimum kept score" threshold, and the learner.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from rental_agent.contracts import REASON_TO_DIM, FeedbackEvent, PreferenceDelta, PreferenceProfile, ScoreBreakdown
from rental_agent.learn import learner
from rental_agent.orchestrator.scoring import DEFAULT_WEIGHTS

DIM_TO_REASON = {v: k for k, v in REASON_TO_DIM.items()}


@dataclass
class SimUser:
    name: str
    weights: dict[str, float]
    dislikes: dict[str, float] = field(default_factory=dict)   # dim -> penalty when that dim scores < 40
    ignores: list[str] = field(default_factory=list)            # dims with hidden weight 0 the user may mention

    def utility(self, parts: dict[str, int]) -> float:
        ws = sum(self.weights.values())
        u = sum(self.weights.get(d, 0) * s for d, s in parts.items()) / ws
        for d, pen in self.dislikes.items():
            if parts.get(d, 100) < 40:
                u -= pen
        return u


USERS = [
    SimUser("commuter", {**DEFAULT_WEIGHTS, "commute": 40, "walk": 20, "built": 5, "fresh": 0}, {"commute": 15}, ["fresh"]),
    SimUser("new_building_fan", {**DEFAULT_WEIGHTS, "built": 40, "size": 10, "walk": 5}, {"built": 20}),
    SimUser("budget_first", {**DEFAULT_WEIGHTS, "rent": 45, "built": 5, "size": 2}, {"rent": 15}),
    SimUser("pet_owner_no_geylang", {**DEFAULT_WEIGHTS, "pet": 30, "area": 25, "fresh": 0}, {"area": 30}, ["fresh"]),
    SimUser("space_lover", {**DEFAULT_WEIGHTS, "size": 35, "commute": 10, "walk": 5}, {"size": 15}),
]


def dcg(rels: list[float]) -> float:
    return sum(r / math.log2(i + 2) for i, r in enumerate(rels))


def ndcg_at(ranked_ids: list[str], util: dict[str, float], k: int = 10) -> float:
    lo = min(util.values())
    rel = {i: u - lo for i, u in util.items()}
    ideal = sorted(rel.values(), reverse=True)[:k]
    got = [rel[i] for i in ranked_ids[:k]]
    return dcg(got) / dcg(ideal) if dcg(ideal) else 0.0


def rank_ids(parts: dict[str, dict[str, int]], weights: dict[str, float], ids: list[str]) -> list[str]:
    ws = sum(weights.values()) or 1
    score = {i: sum(weights.get(d, 0) * s for d, s in parts[i].items()) / ws for i in ids}
    return sorted(ids, key=lambda i: (-score[i], i))


def run(parts: dict[str, dict[str, int]], user: SimUser, method: str, rounds: int = 3, seed: int = 0) -> list[dict]:
    """parts: listing_id -> {dim: sub-score}. Returns per-round metrics on unseen listings."""
    rng = random.Random(f"{user.name}-{seed}")
    util = {i: user.utility(p) for i, p in parts.items()}
    profile = PreferenceProfile(weights=dict(DEFAULT_WEIGHTS))
    seen: set[str] = set()
    threshold = None
    out = []
    for rnd in range(1, rounds + 1):
        unseen = [i for i in parts if i not in seen]
        if len(unseen) < 20:
            break
        ranked = rank_ids(parts, profile.weights, unseen)
        if method == "threshold" and threshold is not None:
            ws = sum(DEFAULT_WEIGHTS.values())
            ranked = [i for i in ranked if sum(DEFAULT_WEIGHTS[d] * s for d, s in parts[i].items()) / ws >= threshold] or ranked
        u_unseen = {i: util[i] for i in unseen}
        top_true = set(sorted(unseen, key=lambda i: -util[i])[: max(1, len(unseen) // 5)])
        out.append({"round": rnd, "ndcg10": round(ndcg_at(ranked, u_unseen, 10), 3),
                    "p5": round(sum(1 for i in ranked[:5] if i in top_true) / 5, 2)})
        shown = ranked[:10]
        seen.update(shown)
        if method == "none":
            continue
        cutoff = sorted((util[i] for i in shown), reverse=True)[2]       # top 30 % of what was shown
        events = []
        for i in shown:
            keep = util[i] >= cutoff
            if rng.random() < 0.1:
                keep = not keep
            sb = ScoreBreakdown(listing_id=i, total=0, parts=[
                {"dim": d, "weight": profile.weights.get(d, 0), "score": s, "why": ""} for d, s in parts[i].items()])
            if keep:
                events.append(FeedbackEvent(session_id="sim", listing_id=i, kind="keep", score_snapshot=sb))
            else:
                worst = min(parts[i], key=lambda d: user.weights.get(d, 0) * (parts[i][d] - 100))
                events.append(FeedbackEvent(session_id="sim", listing_id=i, kind="exclude",
                                            reason_code=DIM_TO_REASON.get(worst, "other"), score_snapshot=sb))
        if method == "threshold":
            ws = sum(DEFAULT_WEIGHTS.values())
            kept_scores = [sum(DEFAULT_WEIGHTS[d] * s for d, s in parts[e.listing_id].items()) / ws
                           for e in events if e.kind == "keep"]
            threshold = min(kept_scores) if kept_scores else threshold
            continue
        statements = [PreferenceDelta(kind="drop_dim", target=d, value=0, note=f"sim says ignore {d}")
                      for d in user.ignores if rng.random() < 0.5 and d not in profile.dropped_dims]
        profile, _ = learner.update(profile, events, statement_deltas=statements)
    return out
