"""Evidence store: everything the orchestrator knows about a listing, with its source.

Append-only and keyed by deterministic evidence ids. Scoring, filtering and the
recommendation text read facts only from here — never from raw descriptions.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from rental_agent.contracts import Evidence, UserRequirement
from rental_agent.orchestrator.scoring import Facts

# Which evidence fields each scoring dimension depends on (for citing).
DIM_FIELDS = {"commute": ["commute_min", "route"], "walk": ["walk_mrt_min", "nearest_mrt"], "built": ["built_year"],
              "rent": ["rent"], "pet": ["pet_policy"], "avail": ["availability"], "size": ["size_sqft"],
              "area": ["area_flag"], "fresh": ["listed_on"]}


class EvidenceStore:
    def __init__(self):
        self.by_id: dict[str, Evidence] = {}
        self.by_listing: dict[str, dict[str, Evidence]] = defaultdict(dict)

    def add_all(self, evidence: list[Evidence]) -> None:
        for e in evidence:
            self.by_id[e.evidence_id] = e
            if e.listing_id:
                # indexed fields (open_question.0, risk.fraud.1) keep one entry per index
                key = e.evidence_id.split("#", 1)[1].rsplit("@", 1)[0]
                self.by_listing[e.listing_id][key] = e

    def get(self, lid: str, field: str) -> Evidence | None:
        return self.by_listing.get(lid, {}).get(field)

    def value(self, lid: str, field: str, default=None):
        e = self.get(lid, field)
        return default if e is None else e.value

    def all_for(self, lid: str, prefix: str) -> list[Evidence]:
        return [e for k, e in self.by_listing.get(lid, {}).items() if k == prefix or k.startswith(prefix + ".")]

    def has(self, lid: str, field: str) -> bool:
        return field in self.by_listing.get(lid, {})

    def facts(self, lid: str, req: UserRequirement) -> Facts:
        v = lambda f, d=None: self.value(lid, f, d)          # noqa: E731
        avail = v("availability") or {}
        area = v("area_flag") or {}
        listed = v("listed_on")
        f = Facts(
            commute_min=v("commute_min"), walk_mrt_min=v("walk_mrt_min"), built_year=v("built_year"),
            rent=v("rent"), pet_policy=v("pet_policy", "unknown") or "unknown",
            available_from=date.fromisoformat(avail["from"]) if avail.get("from") else None,
            available_text=avail.get("text"), size_sqft=v("size_sqft"),
            area_core=bool(area.get("core")), area_mode=area.get("mode") if area.get("in_rule") else None,
            area_name=area.get("in_rule"), listed_on=date.fromisoformat(listed) if listed else None,
        )
        for need in req.needs:
            a = v(f"amenity.{need.need_id}")
            if a:
                f.amenity_walk[need.need_id] = a["walk_min"]
        for dim, fields in DIM_FIELDS.items():
            f.evidence[dim] = [self.get(lid, fl).evidence_id for fl in fields if self.get(lid, fl)]
        for need in req.needs:
            e = self.get(lid, f"amenity.{need.need_id}")
            if e:
                f.evidence[f"amenity.{need.need_id}"] = [e.evidence_id]
        return f
