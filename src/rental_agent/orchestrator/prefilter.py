"""Hard-constraint filtering in two stages, with a funnel log.

Stage A uses only snapshot fields (no agent calls, no tokens).
Stage B uses evidence from the two sub-agents.
Unknown never counts as failing: most listings never mention pets, so treating
"not mentioned" as "not allowed" would leave nothing. Unknowns stay in and become
questions for the agent instead.
Every funnel step is labelled in Chinese (label) and English (label_en).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from rental_agent.contracts import Listing, UserRequirement
from rental_agent.geo.areas import inside
from rental_agent.i18n import place
from rental_agent.orchestrator.evidence_store import EvidenceStore

ROOM_KINDS = {"room", "co_living", "studio_in_landed", "not_a_listing"}


@dataclass
class FunnelStep:
    stage: str
    label: str
    before: int
    after: int
    examples: list[str] = field(default_factory=list)
    removed_ids: list[str] = field(default_factory=list, repr=False)     # every listing this step removed
    label_en: str = ""                                                   # the label in English
    key: str = ""                  # stable rule id ("budget", "commute", ...), for short UI labels
    arg: str = ""                  # the rule's value as shown ("$2,800", "40", ...)

    @property
    def removed(self) -> int:
        return self.before - self.after

    def text(self, lang: str = "zh") -> str:
        return self.label_en if (lang == "en" and self.label_en) else self.label


def _step(funnel: list[FunnelStep], stage: str, label: str, ids: list[str], keep, label_en: str = "",
          key: str = "", arg="") -> list[str]:
    kept = [i for i in ids if keep(i)]
    kept_set = set(kept)
    removed = [i for i in ids if i not in kept_set]
    funnel.append(FunnelStep(stage, label, len(ids), len(kept), removed[:5], removed, label_en, key, str(arg)))
    return kept


def stage_a(listings: dict[str, Listing], req: UserRequirement, funnel: list[FunnelStep]) -> list[str]:
    ids = sorted(listings)
    L = listings.__getitem__
    ids = _step(funnel, "A", "有坐标", ids, lambda i: L(i).latlng is not None, "Has coordinates", "coords")
    if req.budget_max:
        ids = _step(funnel, "A", f"租金不超过 ${req.budget_max:,}", ids,
                    lambda i: L(i).rent_sgd is None or L(i).rent_sgd <= req.budget_max,
                    f"Rent at most ${req.budget_max:,}", "budget", f"${req.budget_max:,}")
    if req.property_types:
        ids = _step(funnel, "A", "房型：" + "、".join(req.property_types), ids,
                    lambda i: L(i).property_type is None or L(i).property_type in req.property_types,
                    "Property type: " + ", ".join(PTYPE_EN.get(t, t) for t in req.property_types), "ptype")
    if req.bedrooms_min:
        ids = _step(funnel, "A", f"至少 {req.bedrooms_min} 房", ids,
                    lambda i: L(i).bedrooms is None or L(i).bedrooms >= req.bedrooms_min,
                    f"At least {req.bedrooms_min} bedroom" + ("" if req.bedrooms_min == 1 else "s"), "beds",
                    req.bedrooms_min)
    if req.unit_kind == "whole_unit":
        # Heuristic: rooms posing as whole units are cheap or tiny.
        ids = _step(funnel, "A", "排除价格低于 $1,700 或面积小于 250 sqft 的（多半是单间）", ids,
                    lambda i: not ((L(i).rent_sgd and L(i).rent_sgd < 1700) or (L(i).size_sqft and L(i).size_sqft < 250)),
                    "Exclude rent under $1,700 or size under 250 sqft (likely a room)", "fake_whole")
    for rule in req.areas:
        if rule.mode == "exclude" and (rule.bbox or rule.planning_area):
            ids = _step(funnel, "A", f"排除{rule.name}", ids,
                        lambda i, r=rule: not inside(r, L(i).latlng.lat, L(i).latlng.lng),
                        f"Exclude {place(rule.name, 'en')}", "area", rule.name)
    only = [r for r in req.areas if r.mode == "only"]
    if only:                                     # "I want to live in X": the home must be inside X
        names = "、".join(r.name for r in only)
        ids = _step(funnel, "A", f"只看 {names}", ids,
                    lambda i: any(inside(r, L(i).latlng.lat, L(i).latlng.lng) for r in only),
                    "Only in " + ", ".join(place(r.name, "en") for r in only), "area_only", names)
    return ids


PTYPE_EN = {"hdb": "HDB", "condo": "condo", "apartment": "apartment", "landed": "landed"}


def stage_b(ids: list[str], ev: EvidenceStore, req: UserRequirement, funnel: list[FunnelStep]
            ) -> tuple[list[str], dict[str, list[str]]]:
    flags: dict[str, list[str]] = {i: [] for i in ids}
    v = ev.value
    if req.pets:
        ids = _step(funnel, "B", "排除原帖写明不许养宠物的", ids, lambda i: v(i, "pet_policy") != "not_allowed",
                    "Exclude listings that say no pets", "pet")
    if req.unit_kind == "whole_unit":
        ids = _step(funnel, "B", "排除确认是单间、合租、co-living 或求租帖的", ids,
                    lambda i: not (v(i, "unit_kind") in ROOM_KINDS and ev.get(i, "unit_kind").status == "confirmed"),
                    "Exclude confirmed rooms, shared flats, co-living and wanted posts", "unit_kind")
    if req.exclude_dual_key:
        ids = _step(funnel, "B", "排除 dual key", ids, lambda i: v(i, "dual_key") is not True, "Exclude dual-key units",
                    "dual_key")
    # In an area the user asked for (Sentosa has no MRT) a listing stays, flagged, instead of being dropped.
    wanted = lambda i: (v(i, "area_flag") or {}).get("mode") == "only"          # noqa: E731
    ids = _step(funnel, "B", "3 公里内要有地铁站", ids, lambda i: v(i, "commute_min") != 99 or wanted(i),
                "MRT station within 3 km", "mrt3km")
    for i in ids:
        if v(i, "commute_min") == 99:
            flags.setdefault(i, []).append("commute:no_mrt")
    if req.max_commute_min:
        def commute_ok(i):
            c = v(i, "commute_min")
            if c is None or c <= req.max_commute_min or (c == 99 and wanted(i)):
                return True
            e = ev.get(i, "commute_min")
            if e.status == "inferred" and c <= req.max_commute_min + 3:
                flags.setdefault(i, []).append("commute:estimate_near_limit")
                return True
            return False
        ids = _step(funnel, "B", f"通勤不超过 {req.max_commute_min} 分钟", ids, commute_ok,
                    f"Commute at most {req.max_commute_min} min", "commute", req.max_commute_min)
    if req.max_walk_mrt_min:
        ids = _step(funnel, "B", f"走到地铁不超过 {req.max_walk_mrt_min} 分钟", ids,
                    lambda i: v(i, "walk_mrt_min") is None or v(i, "walk_mrt_min") <= req.max_walk_mrt_min,
                    f"Walk to MRT at most {req.max_walk_mrt_min} min", "walk", req.max_walk_mrt_min)
    if req.min_built_year:
        ids = _step(funnel, "B", f"{req.min_built_year} 年以后建成", ids,
                    lambda i: v(i, "built_year") is None or v(i, "built_year") >= req.min_built_year,
                    f"Built in {req.min_built_year} or later", "built", req.min_built_year)
    if any(r.mode == "exclude" for r in req.areas):
        ids = _step(funnel, "B", "排除不想住的区域（按地址核对）", ids,
                    lambda i: not ((v(i, "area_flag") or {}).get("mode") == "exclude"),
                    "Exclude unwanted areas (checked by address)", "area_addr")
    for need in req.needs:
        if need.strength == "must" and need.supported:
            ids = _step(funnel, "B", f"必须满足：{need.raw_text}", ids,
                        lambda i, n=need.need_id: v(i, f"need_satisfied.{n}") is not False,
                        f"Must have: {need.raw_text}", "need", need.raw_text)
    for i in ids:
        f = flags.setdefault(i, [])
        if v(i, "unit_kind") in ("suspicious", "locked_rooms", "unknown"):
            f.append(f"unit_kind:{v(i, 'unit_kind')}")
        if req.pets and v(i, "pet_policy") in ("unknown", "negotiable"):
            f.append("pet:ask")
        for e in ev.all_for(i, "risk"):
            f.append(e.field)
        if ev.get(i, "commute_min") and ev.get(i, "commute_min").status == "inferred":
            f.append("commute:estimated")
    return ids, {i: flags.get(i, []) for i in ids}


def run(listings: dict[str, Listing], ev: EvidenceStore, req: UserRequirement
        ) -> tuple[list[str], dict[str, list[str]], list[FunnelStep]]:
    funnel: list[FunnelStep] = []
    ids = stage_a(listings, req, funnel)
    ids, flags = stage_b(ids, ev, req, funnel)
    return ids, flags, funnel
