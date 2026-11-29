"""Relaxation options when too few listings pass: each option shows how many it adds.

Only constraints the user did not mark as red lines are offered, and nothing is
relaxed without the user picking it. Each option has a Chinese "label" and an English "label_en".
"""
from __future__ import annotations

from rental_agent.contracts import AreaRule, UserRequirement
from rental_agent.i18n import place
from rental_agent.orchestrator import prefilter

K_MIN = 8


def options(listings, ev, req: UserRequirement, current: int) -> list[dict]:
    cands: list[tuple[str, str, str, UserRequirement]] = []      # field, label, label_en, relaxed requirement
    hard = set(req.hard)
    if req.budget_max and "budget_max" not in hard:
        for step in (100, 200, 300):
            cands.append(("budget_max", f"预算上限 ${req.budget_max:,} → ${req.budget_max + step:,}",
                          f"Budget cap ${req.budget_max:,} → ${req.budget_max + step:,}",
                          req.model_copy(update={"budget_max": req.budget_max + step})))
    if req.max_commute_min and "max_commute_min" not in hard:
        for step in (5, 10):
            cands.append(("max_commute_min", f"通勤上限 {req.max_commute_min} → {req.max_commute_min + step} 分钟",
                          f"Commute limit {req.max_commute_min} → {req.max_commute_min + step} min",
                          req.model_copy(update={"max_commute_min": req.max_commute_min + step})))
    if req.max_walk_mrt_min and "max_walk_mrt_min" not in hard:
        for step in (3, 5):
            cands.append(("max_walk_mrt_min", f"走到地铁上限 {req.max_walk_mrt_min} → {req.max_walk_mrt_min + step} 分钟",
                          f"Walk-to-MRT limit {req.max_walk_mrt_min} → {req.max_walk_mrt_min + step} min",
                          req.model_copy(update={"max_walk_mrt_min": req.max_walk_mrt_min + step})))
    if req.min_built_year and "min_built_year" not in hard:
        for step in (5, 10):
            cands.append(("min_built_year", f"接受 {req.min_built_year - step} 年以后建成的楼",
                          f"Accept buildings built in {req.min_built_year - step} or later",
                          req.model_copy(update={"min_built_year": req.min_built_year - step})))
    if req.property_types and "property_types" not in hard and "hdb" not in req.property_types:
        cands.append(("property_types", "房型加上组屋", "Include HDB flats",
                      req.model_copy(update={"property_types": req.property_types + ["hdb"]})))
    if "areas" not in hard:
        for r in req.areas:
            if r.mode == "exclude":
                softer = [AreaRule(name=x.name, bbox=x.bbox, mode="penalize") if x is r else x for x in req.areas]
                cands.append(("areas", f"{r.name}不再整片排除，只扣分",
                              f"Stop excluding {place(r.name, 'en')} outright; just score it lower",
                              req.model_copy(update={"areas": softer})))
    out = []
    for field, label, label_en, new_req in cands:
        ids, _, _ = prefilter.run(listings, ev, new_req)
        if len(ids) > current:
            out.append({"field": field, "label": label, "label_en": label_en, "added": len(ids) - current,
                        "requirement": new_req})
    # Smallest step per field first, then by how much it adds.
    best: dict[str, dict] = {}
    for o in out:
        if o["field"] not in best:
            best[o["field"]] = o
    ranked = sorted(best.values(), key=lambda o: -o["added"])[:3]
    if len(ranked) >= 2:
        a, b = ranked[0], ranked[1]
        merged = a["requirement"].model_copy(update={b["field"]: getattr(b["requirement"], b["field"])})
        ids, _, _ = prefilter.run(listings, ev, merged)
        ranked.append({"field": f"{a['field']}+{b['field']}", "label": f"{a['label']}，并且{b['label']}",
                       "label_en": f"{a['label_en']}, and {b['label_en'][:1].lower()}{b['label_en'][1:]}",
                       "added": len(ids) - current, "requirement": merged})
    red = [f for f in hard]
    return [dict(o, red_lines=red) for o in ranked]
