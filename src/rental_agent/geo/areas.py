"""Area rules: places the user wants to live in, exclude or down-rank.

A named area is a URA planning area when the name is one (or an alias such as Sentosa, which lies in the
Southern Islands planning area): its boundary from data/geo/planning_areas.json decides. Any other place is
a box of about 1.3 km around where OneMap puts it. The Geylang rule is hand-made: "core" is the red-light
stretch (even-numbered Lorongs 4–24 and the Geylang Road frontage); the wider box runs from Sims Avenue to
Guillemard Road and from Lorong 1 to Paya Lebar Road.
"""
from __future__ import annotations

import re

from rental_agent.contracts import AreaRule

GEYLANG = AreaRule(name="芽笼", bbox=(1.3045, 1.3205, 103.869, 103.8935), mode="exclude")

# Names people use that are not planning-area names themselves.
AREA_ALIASES = {"sentosa": "Southern Islands", "sentosa cove": "Southern Islands", "sentosa island": "Southern Islands",
                "圣淘沙": "Southern Islands", "圣淘沙岛": "Southern Islands", "圣淘沙湾": "Southern Islands"}
BOX = 0.012                                            # half-width in degrees (~1.3 km) for other places


def planning_area_name(name: str) -> str | None:
    from rental_agent.geo import planning
    key = re.sub(r"\s+", " ", (name or "").strip().lower())
    if key not in AREA_ALIASES:
        key = re.sub(r"\s*(island|岛上|岛)$", "", key)
    if key in AREA_ALIASES:
        return AREA_ALIASES[key]
    return next((a["name"] for a in planning.areas() if a["name"].lower() == key), None)


def resolve_area(name: str, geocode, mode: str = "exclude") -> AreaRule | None:
    """A place the user named, as an area rule (None if it cannot be placed)."""
    name = (name or "").strip()
    if not name:
        return None
    if re.search(r"(?i)geylang|芽笼", name):
        return GEYLANG.model_copy(update={"mode": mode})
    if pa := planning_area_name(name):
        return AreaRule(name=name, planning_area=pa, mode=mode)
    places = geocode(name)
    if not places:
        return None
    c = places[0].latlng
    return AreaRule(name=name, bbox=(c.lat - BOX, c.lat + BOX, c.lng - BOX, c.lng + BOX), mode=mode)


def inside(rule: AreaRule, lat: float, lng: float) -> bool:
    if rule.planning_area:
        from rental_agent.geo import planning
        k = planning.area_of(lat, lng)
        return k is not None and planning.areas()[k]["name"] == rule.planning_area
    if rule.bbox:
        lat_min, lat_max, lng_min, lng_max = rule.bbox
        return lat_min <= lat <= lat_max and lng_min <= lng <= lng_max
    return False


def geylang_core(name: str | None, address: str | None, district: int | None) -> bool:
    text = f"{name or ''} {address or ''}"
    if district not in (None, 14):
        return False
    if m := re.search(r"Lorong (\d+)[A-Za-z]? Geylang", text, re.I):
        n = int(m[1])
        return 4 <= n <= 24 and n % 2 == 0
    if re.search(r"Treasures ?@ ?G(20|6)\b", text, re.I):
        return True
    return bool(re.search(r"Geylang Road", text, re.I))


def area_flag(lat: float, lng: float, name: str | None, address: str | None, district: int | None,
              rules: list[AreaRule]) -> dict:
    """{'in_rule': rule name or None, 'mode': 'exclude'/'penalize'/'only'/None, 'core': bool}.
    Exclude and penalize rules are checked before 'only' ones, so a warning is never hidden."""
    for rule in sorted(rules, key=lambda r: r.mode == "only"):
        core = rule.name == GEYLANG.name and geylang_core(name, address, district)
        if core or inside(rule, lat, lng):
            return {"in_rule": rule.name, "mode": rule.mode, "core": core}
    return {"in_rule": None, "mode": None, "core": False}
