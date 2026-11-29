"""Nearby amenities from local datasets (downloaded once, never fetched at run time).

Each dataset file is {"meta": {...source...}, "items": [{"name", "lat", "lng", ...}]}.
Supported types are a closed set; anything else must be reported as unsupported,
never guessed.
"""
from __future__ import annotations

import json
from functools import lru_cache

from rental_agent.config import GEO_DIR
from rental_agent.geo.transit import dist_m, js_round, walk_min

DATASETS = {"mrt": "stations.json", "hawker": "hawkers.json", "dog_run": "dog_runs.json",
            "supermarket": "supermarkets.json", "park": "parks.json"}
DEFAULT_MAX_WALK = {"mrt": 6, "hawker": 10, "supermarket": 10, "park": 15, "dog_run": 20}


@lru_cache(maxsize=None)
def load(amenity_type: str) -> tuple[dict, list[dict]]:
    path = GEO_DIR / DATASETS[amenity_type]
    if not path.exists():
        return {}, []
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data["items"]
    if amenity_type == "mrt":
        items = [s for s in items if not s["code"].startswith("CE")]
    return data.get("meta", {}), items


def available_types() -> list[str]:
    return [t for t in DATASETS if load(t)[1]]


def nearby(lat: float, lng: float, amenity_type: str, radius_m: int = 2000, k: int = 3) -> list[dict]:
    meta, items = load(amenity_type)
    found = []
    for it in items:
        d = dist_m(lat, lng, it["lat"], it["lng"])
        if d <= radius_m:
            label = f"{it['name']}（{it['code']}）" if "code" in it else it["name"]
            found.append({"type": amenity_type, "name": label, "m": js_round(d), "walk_min": walk_min(d),
                          "lat": it["lat"], "lng": it["lng"], "dataset": meta.get("source", DATASETS[amenity_type])})
    return sorted(found, key=lambda x: x["m"])[:k]
