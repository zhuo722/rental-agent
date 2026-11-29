"""Recommendation reasons that can only cite evidence.

Two paths, same guarantee:
  * fallback_reasons()  — deterministic: the top contributing score parts, rendered
                          from evidence `display` strings. Always available.
  * the LLM path (explain_llm.py) writes sentences with {E1}-style placeholders that
    code fills in and validates; if validation fails, this fallback is used.
Either way, every number and name shown to the user comes from an Evidence record.
lang="en" renders the same reasons from the English texts (ScorePart.why_en, Evidence.display_en).
"""
from __future__ import annotations

from rental_agent.contracts import ReasonItem, ScoreBreakdown
from rental_agent.orchestrator.evidence_store import EvidenceStore

CAVEAT_FIELDS = {
    "pet:ask": ("pet_policy", "{}，要问房东和物业"),
    "unit_kind:suspicious": ("unit_kind", "{}"),
    "unit_kind:locked_rooms": ("unit_kind", "{}"),
    "unit_kind:unknown": ("unit_kind", "{}"),
    "risk.injection": ("risk.injection", "{}"),
    "risk.discrimination": ("risk.discrimination", "{}"),
    "risk.fraud": ("risk.fraud", "{}"),
    "commute:estimate_near_limit": ("commute_min", "通勤 {}，接近你的上限"),
    "commute:estimated": ("commute_min", "通勤 {}"),
    "commute:no_mrt": ("nearest_mrt", "3 公里内没有地铁站，最近的是 {}，通勤要靠巴士或接驳"),
}
CAVEAT_TEMPLATES_EN = {"pet:ask": "{}; ask the landlord and the condo management",
                       "commute:estimate_near_limit": "Commute {}, close to your limit",
                       "commute:estimated": "Commute {}",
                       "commute:no_mrt": "No MRT within 3 km (nearest: {}); you would rely on buses or shuttles"}


def fallback_reasons(sb: ScoreBreakdown, ev: EvidenceStore, flags: list[str], k: int = 3, lang: str = "zh"
                     ) -> tuple[list[ReasonItem], list[ReasonItem]]:
    en = lang == "en"
    contrib = sorted((p for p in sb.parts if p.weight > 0 and p.score >= 60),
                     key=lambda p: -p.weight * p.score)[:k]
    reasons = [ReasonItem(template=f"{{{p.dim}}}", text=(p.why_en or p.why) if en else p.why,
                          evidence_ids=p.evidence_ids)
               for p in contrib if p.evidence_ids]
    caveats = []
    if "commute:estimate_near_limit" in flags:            # one commute caveat is enough
        flags = [f for f in flags if f != "commute:estimated"]
    for flag in flags:
        key = flag if flag in CAVEAT_FIELDS else flag.split(".")[0] if flag.startswith("risk.") else None
        if key not in CAVEAT_FIELDS:
            continue
        field, tpl = CAVEAT_FIELDS[key]
        e = ev.get(sb.listing_id, field) or next(iter(ev.all_for(sb.listing_id, field)), None)
        if e:
            if en:
                tpl = CAVEAT_TEMPLATES_EN.get(key, tpl)
                caveats.append(ReasonItem(template=tpl, text=tpl.format(e.display_en or e.display),
                                          evidence_ids=[e.evidence_id]))
            else:
                caveats.append(ReasonItem(template=tpl, text=tpl.format(e.display), evidence_ids=[e.evidence_id]))
    return reasons, caveats[:3]
