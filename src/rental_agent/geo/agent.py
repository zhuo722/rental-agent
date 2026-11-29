"""Commute and amenity agent entry points: compute_geo and translate_needs.

compute_geo turns each listing's location into evidence: commute, route, nearest
MRT, area flags, nearby amenities and whether each must-have is satisfied.
The commute comes from OneMap when a token is configured and the call succeeds;
otherwise from the Dijkstra estimate, marked degraded so the user is told.
Every evidence item carries its display text in Chinese (display) and English (display_en).
"""
from __future__ import annotations

import re

from rental_agent.contracts import (AgentRequest, AgentResponse, AmenityNeed, AreaRule, Evidence, Listing, Place,
                                    Source, Usage, evidence_id, now)
from rental_agent.geo import amenities as am
from rental_agent.geo.areas import area_flag
from rental_agent.geo.transit import js_round, load_graph, walk_min
from rental_agent.i18n import place
from rental_agent.observability import trace

PRODUCER = "geo_agent@0.2"


def _ev(lid: str, field: str, value, display: str, display_en: str, *, ref: str, method: str, kind: str = "computed",
        status: str = "confirmed", index: int | None = None) -> Evidence:
    # Our own computed values: skip pydantic validation (tens of thousands per search).
    return Evidence.model_construct(evidence_id=evidence_id(lid, field, "geo", index), listing_id=lid, field=field,
                                    value=value, display=display, display_en=display_en, status=status,
                                    source=Source.model_construct(kind=kind, ref=ref, method=method, quote=None,
                                                                  span=None),
                                    producer=PRODUCER, created_at=now())


_ACCESS: dict[tuple[float, float], tuple] = {}    # home coordinates -> (stations in walking range, nearest)


def _access(lat: float, lng: float) -> tuple:
    hit = _ACCESS.get((lat, lng))
    if hit is None:
        hit = _ACCESS[(lat, lng)] = load_graph().access(lat, lng)
    return hit


def geo_for_listing(L: Listing, anchor: Place, needs: list[AmenityNeed], areas: list[AreaRule],
                    route_provider=None, table=None) -> tuple[list[Evidence], bool]:
    """Evidence for one listing; returns (evidence, degraded).

    `table` (TransitGraph.to_destination for this anchor) makes the estimate a few lookups instead of
    a Dijkstra per listing; compute_geo builds it once per request."""
    out: list[Evidence] = []
    if L.latlng is None:
        out.append(_ev(L.listing_id, "commute_min", None, "缺坐标，算不了通勤", "No coordinates, so no commute estimate",
                       ref="snapshot", method="formula", status="unknown"))
        return out, False
    lat, lng = L.latlng.lat, L.latlng.lng
    degraded = False
    route = None
    if route_provider is not None:                      # OneMap (real routes) when available
        try:
            route = route_provider(lat, lng, anchor)
        except Exception:
            route = None
        degraded = route is None
    near, nearest = _access(lat, lng)
    if route is None:
        g = load_graph()
        r = g.route_from(lat, lng, table, anchor.name, near) if table is not None else \
            g.route(lat, lng, anchor.latlng.lat, anchor.latlng.lng, anchor.name)
        if r is not None:
            xy = g.xy                                     # shared [lat, lng] per station (read-only)
            segs = [{"line": leg.line, "pts": [xy[c] for c in leg.codes]} for leg in r.legs]
            path = [[lat, lng]]
            for sg in segs:
                path += sg["pts"]
            path.append([anchor.latlng.lat, anchor.latlng.lng])
            route = {"minutes": r.minutes, "steps": r.steps, "steps_en": r.steps_en, "transfers": r.transfers,
                     "lines": [leg.line for leg in r.legs], "method": r.method if r.method == "walk" else "dijkstra",
                     "path": path, "segments": segs}
    if route is None:
        out.append(_ev(L.listing_id, "commute_min", 99, "附近 3 km 没有地铁站", "No MRT station within 3 km",
                       ref="transit_graph", method="formula"))
    else:
        estimated = route["method"] in ("dijkstra",)
        out.append(_ev(L.listing_id, "commute_min", route["minutes"],
                       f"{route['minutes']} 分钟" + ("（估算）" if estimated else ""),
                       f"{route['minutes']} min" + (" (estimate)" if estimated else ""),
                       ref="onemap.routing" if route["method"] == "onemap" else "transit_graph",
                       method="api" if route["method"] == "onemap" else "formula",
                       kind="api" if route["method"] == "onemap" else "computed",
                       status="inferred" if estimated else "confirmed"))
        out.append(_ev(L.listing_id, "route", route, "；".join(route["steps"]),
                       "; ".join(route.get("steps_en") or route["steps"]), ref="transit_graph", method="formula"))
    st, d = nearest
    w = walk_min(js_round(d))
    out.append(_ev(L.listing_id, "walk_mrt_min", w, f"走 {w} 分钟到 {st.name} 站", f"{w} min walk to {st.name} station",
                   ref="stations.json", method="formula"))
    out.append(_ev(L.listing_id, "nearest_mrt", {"code": st.code, "name": st.name, "m": js_round(d)},
                   f"{st.name}（{st.code}）{js_round(d)} 米", f"{st.name} ({st.code}) {js_round(d)} m",
                   ref="stations.json", method="formula", kind="dataset"))
    if areas:
        flag = area_flag(lat, lng, L.building or L.title, L.address, L.district, areas)
        name_en = place(flag["in_rule"], "en")
        if flag["mode"] == "only":
            disp, disp_en = f"在你想住的{flag['in_rule']}", f"In {name_en}, where you want to live"
        elif not flag["in_rule"]:
            wanted = [a.name for a in areas if a.mode == "only"]
            disp = f"不在{'、'.join(wanted)}" if wanted else "不在你排除的区域"
            disp_en = f"Not in {', '.join(place(n, 'en') for n in wanted)}" if wanted else "Not in an area you excluded"
        else:
            disp = f"在{flag['in_rule']}核心地带" if flag["core"] else f"在{flag['in_rule']}范围内"
            disp_en = f"In the core of {name_en}" if flag["core"] else f"Inside {name_en}"
        out.append(_ev(L.listing_id, "area_flag", flag, disp, disp_en, ref="area_rules", method="formula"))
    for need in needs:
        if not need.supported or not need.amenity_type:
            continue
        found = am.nearby(lat, lng, need.amenity_type, radius_m=3000, k=1)
        label = am_label(need.amenity_type)
        if found:
            f0 = found[0]
            name_en = _name_en(f0["name"])
            out.append(_ev(L.listing_id, f"amenity.{need.need_id}", f0, f"走 {f0['walk_min']} 分钟到{f0['name']}",
                           f"{f0['walk_min']} min walk to {name_en}", ref=f0["dataset"], method="formula", kind="dataset"))
            ok = f0["walk_min"] <= (need.max_walk_min or am.DEFAULT_MAX_WALK[need.amenity_type])
        else:
            out.append(_ev(L.listing_id, f"amenity.{need.need_id}", None, f"3 公里内没有{label}",
                           f"No {am_label(need.amenity_type, 'en')} within 3 km",
                           ref=am.DATASETS[need.amenity_type], method="formula", kind="dataset"))
            ok = False
        out.append(_ev(L.listing_id, f"need_satisfied.{need.need_id}", ok,
                       f"{'满足' if ok else '不满足'}：{need.raw_text}",
                       f"{'Meets' if ok else 'Does not meet'}: {need.raw_text}", ref="needs", method="formula"))
    return out, degraded


def _name_en(name: str) -> str:
    """Dataset names for English text: 'Bishan (NS17)' style brackets; hand-collected '... 狗公园' -> '... Dog Run'."""
    name = re.sub(r"\s*狗公园$", " Dog Run", name)
    return name.replace("（", " (").replace("）", ")")


def am_label(t: str, lang: str = "zh") -> str:
    if lang == "en":
        return {"mrt": "MRT station", "hawker": "hawker centre", "supermarket": "supermarket", "park": "park",
                "dog_run": "dog run"}.get(t, t)
    return {"mrt": "地铁站", "hawker": "熟食中心", "supermarket": "超市", "park": "公园", "dog_run": "狗公园"}.get(t, t)


def compute_geo(req: AgentRequest, listings: dict[str, Listing], route_provider=None) -> AgentResponse:
    p = req.payload
    anchor = Place.model_validate(p["anchor"])
    needs = [AmenityNeed.model_validate(n) for n in p.get("needs", [])]
    areas = [AreaRule.model_validate(a) for a in p.get("areas", [])]
    evidence, degraded_n = [], 0
    with trace.span("geo_agent", "agent_call", "compute_geo", n=len(p.get("listing_ids", []))) as s:
        table = load_graph().to_destination(anchor.latlng.lat, anchor.latlng.lng)    # once per request
        for lid in p.get("listing_ids", []):
            L = listings.get(lid)
            if not L:
                continue
            evs, degraded = geo_for_listing(L, anchor, needs, areas, route_provider, table)
            evidence.extend(evs)
            degraded_n += degraded
        s.set(output=f"{len(evidence)} evidence, {degraded_n} degraded")
    return AgentResponse(request_id=req.request_id, trace_id=req.trace_id, agent="geo_agent", task=req.task,
                         status="ok", evidence=evidence, degraded=degraded_n > 0,
                         result={"computed": len(p.get("listing_ids", [])), "fallback_count": degraded_n},
                         usage=Usage())


# ---------------------------------------------------------------- needs translation (keyword fallback)
KEYWORDS = [
    ("dog_run", r"(?i)dog ?(run|park)|狗公园|遛狗"),
    ("hawker", r"(?i)hawker|food ?cent(re|er)|熟食中心|小贩中心|食阁|kopitiam|咖啡店"),
    ("supermarket", r"(?i)supermarket|fairprice|ntuc|cold storage|sheng siong|超市"),
    ("park", r"(?i)\bpark\b|公园|绿地"),
    ("mrt", r"(?i)\bmrt\b|subway|metro|地铁|轻轨|lrt"),
]
UNSUPPORTED = r"(?i)gym|健身|pool|泳池|游泳|school|学校|clinic|诊所|医院|hospital|mall|商场|bus|公交|巴士"


def translate_needs_keywords(needs: list[AmenityNeed]) -> list[AmenityNeed]:
    """Deterministic fallback used before/without the LLM translator."""
    out = []
    for n in needs:
        n = n.model_copy()
        t = n.raw_text
        n.amenity_type = next((typ for typ, pat in KEYWORDS if re.search(pat, t)), None)
        if n.amenity_type is None or not am.load(n.amenity_type)[1]:
            n.supported = False         # unknown type, or no reliable dataset (supermarkets: SFA data withdrawn)
        else:
            n.supported = True
            if m := re.search(r"(\d{1,2})\s*(分钟|min)", t):
                n.max_walk_min = int(m[1])
            n.max_walk_min = n.max_walk_min or am.DEFAULT_MAX_WALK[n.amenity_type]
        if re.search(r"(?i)一定|必须|must|need to|have to|要有", t):
            n.strength = "must"
        out.append(n)
    return out
