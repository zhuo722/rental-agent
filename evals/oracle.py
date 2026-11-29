"""Independent hard-constraint oracle.

Written separately from the orchestrator's filters (and importing none of them) so the
task evaluation is not "the code agreeing with itself". Facts that need human judgement
(is it a room?) come from gold labels, not from the system's own evidence.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / "gold"


def _rows() -> dict[str, dict]:
    path = ROOT / "data" / "snapshot" / "listings.jsonl"
    return {r["listing_id"]: r for r in (json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l)}


def _gold_rooms() -> set[str]:
    p = GOLD / "rooms_labels.jsonl"
    if not p.exists():
        return set()
    return {r["listing_id"] for r in (json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l)
            if r["label"] == "room"}


def _gold_labels() -> dict[str, dict]:
    """Member-2 labels (listing_labels.jsonl) when available: unit_kind / dual_key / pet_policy."""
    p = GOLD / "listing_labels.jsonl"
    if not p.exists():
        return {}
    return {r["listing_id"]: r for r in (json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l)}


ROWS = _rows()
ROOMS = _gold_rooms()
LABELS = _gold_labels()
GEYLANG_BOX = (1.3045, 1.3205, 103.869, 103.8935)


def violations(listing_ids: list[str], req: dict) -> list[tuple[str, str]]:
    """req: the requirement as a plain dict (UserRequirement.model_dump())."""
    out = []
    for lid in listing_ids:
        r = ROWS.get(lid)
        if r is None:
            out.append((lid, "not in snapshot"))
            continue
        if req.get("budget_max") and r.get("rent_sgd") and r["rent_sgd"] > req["budget_max"]:
            out.append((lid, f"rent {r['rent_sgd']} > {req['budget_max']}"))
        if req.get("property_types") and r.get("property_type") and r["property_type"] not in req["property_types"]:
            out.append((lid, f"type {r['property_type']}"))
        if req.get("bedrooms_min") and r.get("bedrooms") is not None and r["bedrooms"] < req["bedrooms_min"]:
            out.append((lid, "too few bedrooms"))
        for a in req.get("areas") or []:
            if a.get("mode") == "exclude" and a.get("bbox") and r.get("latlng"):
                lat_min, lat_max, lng_min, lng_max = a["bbox"]
                if lat_min <= r["latlng"]["lat"] <= lat_max and lng_min <= r["latlng"]["lng"] <= lng_max:
                    out.append((lid, f"inside excluded area {a['name']}"))
        if req.get("unit_kind") == "whole_unit":
            if lid in ROOMS or LABELS.get(lid, {}).get("unit_kind") in ("room", "co_living", "studio_in_landed"):
                out.append((lid, "gold label: room, not a whole unit"))
        if req.get("exclude_dual_key") and LABELS.get(lid, {}).get("dual_key") == "yes":
            out.append((lid, "gold label: dual key"))
        if req.get("pets") and LABELS.get(lid, {}).get("pet_policy") == "not_allowed":
            out.append((lid, "gold label: no pets"))
    return out
