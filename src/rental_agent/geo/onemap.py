"""OneMap REST client: token handling, search (geocode) and public-transport routing.

Tokens are fetched with ONEMAP_EMAIL / ONEMAP_PASSWORD and cached in state/ (never
printed, never in traces). The REST token lasts 3 days and does not auto-renew,
so it is refreshed shortly before expiry. Every successful response is cached on
disk under cache/onemap/, so evaluation and grading can replay without an account
(and OneMap's "date at most one month ahead" rule cannot break old runs).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import date, timedelta

import httpx

from rental_agent.config import CACHE_DIR, LLM_MODE, STATE_DIR, env
from rental_agent.contracts import LatLng, Place

BASE = "https://www.onemap.gov.sg"
TOKEN_FILE = STATE_DIR / "onemap_token.json"
CACHE = CACHE_DIR / "onemap"


class OneMapError(RuntimeError):
    pass


def _cache_path(kind: str, key: str):
    return CACHE / kind / (hashlib.sha256(key.encode()).hexdigest()[:24] + ".json")


def _cached(kind: str, key: str):
    p = _cache_path(kind, key)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _store(kind: str, key: str, value) -> None:
    p = _cache_path(kind, key)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def token() -> str:
    """Valid REST access token (fetched or refreshed as needed)."""
    if TOKEN_FILE.exists():
        t = json.loads(TOKEN_FILE.read_text())
        if float(t.get("expiry_timestamp", 0)) - time.time() > 3600:
            return t["access_token"]
    email, password = env("ONEMAP_EMAIL"), env("ONEMAP_PASSWORD")
    if not (email and password):
        raise OneMapError("ONEMAP_EMAIL / ONEMAP_PASSWORD not set")
    r = httpx.post(f"{BASE}/api/auth/post/getToken", json={"email": email, "password": password}, timeout=15)
    if r.status_code != 200:
        raise OneMapError(f"token request failed: HTTP {r.status_code}")
    data = r.json()
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps({"access_token": data["access_token"],
                                      "expiry_timestamp": data["expiry_timestamp"]}))
    TOKEN_FILE.chmod(0o600)
    return data["access_token"]


MCP_URL = "https://public-onemap-gateway-hoaiixjtvz.gateway.bedrock-agentcore.ap-southeast-1.amazonaws.com/mcp"
MCP_TOKEN_FILE = STATE_DIR / "onemap_mcp_token.json"


def mcp_access_token() -> str:
    """Access token for OneMap's official MCP server: refresh token (30 days) -> access token (24 h)."""
    state = json.loads(MCP_TOKEN_FILE.read_text()) if MCP_TOKEN_FILE.exists() else {}
    now = time.time()
    if state.get("access_token") and float(state.get("access_exp", 0)) - now > 600:
        return state["access_token"]
    email, password = env("ONEMAP_EMAIL"), env("ONEMAP_PASSWORD")
    if not (email and password):
        raise OneMapError("ONEMAP_EMAIL / ONEMAP_PASSWORD not set")
    if not state.get("refresh_token") or float(state.get("refresh_exp", 0)) - now < 3600:
        r = httpx.post(f"{BASE}/api/mcp/auth/v1/token/refresh", json={"email": email, "password": password}, timeout=15)
        if r.status_code != 200:
            raise OneMapError(f"MCP refresh token failed: HTTP {r.status_code}")
        d = r.json()
        state.update(refresh_token=d["refresh_token"], refresh_exp=d.get("expiry_timestamp", now + 29 * 86400))
    r = httpx.post(f"{BASE}/api/mcp/auth/v1/token", json={"email": email, "refreshToken": state["refresh_token"]},
                   timeout=15)
    if r.status_code != 200:
        raise OneMapError(f"MCP access token failed: HTTP {r.status_code}")
    d = r.json()
    state.update(access_token=d["access_token"], access_exp=d.get("expiry_timestamp", now + 23 * 3600))
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    MCP_TOKEN_FILE.write_text(json.dumps(state))
    MCP_TOKEN_FILE.chmod(0o600)
    return state["access_token"]


def _get(path: str, params: dict, kind: str) -> dict:
    key = path + "?" + json.dumps(params, sort_keys=True)
    if (hit := _cached(kind, key)) is not None:
        return hit
    if LLM_MODE == "replay" or env("ONEMAP_FAIL") == "1":
        raise OneMapError("OneMap unavailable (replay mode or ONEMAP_FAIL=1) and no cached response")
    r = httpx.get(f"{BASE}{path}", params=params, headers={"Authorization": token()}, timeout=10)
    if r.status_code == 429:
        raise OneMapError("rate limited")
    if r.status_code != 200:
        raise OneMapError(f"HTTP {r.status_code}: {r.text[:120]}")
    data = r.json()
    _store(kind, key, data)
    return data


def search(query: str, limit: int = 5) -> list[Place]:
    data = _get("/api/common/elastic/search",
                {"searchVal": query, "returnGeom": "Y", "getAddrDetails": "Y", "pageNum": 1}, "search")
    out = []
    for x in data.get("results", [])[:limit]:
        name = x.get("BUILDING") if x.get("BUILDING") not in (None, "", "NIL") else x.get("ADDRESS")
        out.append(Place(name=name.title(), latlng=LatLng(lat=float(x["LATITUDE"]), lng=float(x["LONGITUDE"])),
                         source="onemap", postal=x.get("POSTAL") if x.get("POSTAL") not in ("NIL", "") else None))
    return out


def _norm_station(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(mrt|lrt|station|stn)\b", "", s.lower()))


def _is_station_name(q: str) -> bool:
    """True when the text is just an MRT/LRT station name (e.g. 'Bishan', 'one-north MRT')."""
    from rental_agent.geo.transit import load_graph
    return bool(q) and _norm_station(q) in {_norm_station(st.name) for st in load_graph().st.values()}


def resolve_place(query: str) -> list[Place]:
    """Best guess for a work/study location. Area names ('Raffles Place') resolve to the MRT
    station, because the top OneMap hit for an area name is often a landmark rather than the station."""
    q = query.strip()
    if _is_station_name(q):                 # 'Bishan' should be the MRT station, not Bishan-AMK Park
        try:
            mrt = search(q + " MRT STATION")
        except OneMapError:
            mrt = []
        if mrt:
            return mrt
    try:
        res = search(q)
    except OneMapError:
        res = []
    first = res[0].name.lower() if res else ""
    if res and q.lower() in first and not first.startswith("former"):
        return res
    try:
        mrt = search(q + " MRT STATION")
    except OneMapError:
        mrt = []
    return mrt or res


def next_weekday_830(today: date | None = None) -> tuple[str, str]:
    """Fixed departure (next weekday 08:30) so results are comparable and cacheable."""
    d = (today or date.today()) + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.strftime("%m-%d-%Y"), "08:30:00"


def route_pt(lat: float, lng: float, dest: LatLng, when: tuple[str, str] | None = None) -> dict:
    """Fastest public-transport itinerary as {'minutes', 'steps', 'steps_en', 'transfers', 'lines', 'fare', 'legs',
    'method'} ('steps' in Chinese, 'steps_en' the same steps in English)."""
    d, t = when or next_weekday_830()
    data = _get("/api/public/routingsvc/route", {
        "start": f"{lat:.6f},{lng:.6f}", "end": f"{dest.lat:.6f},{dest.lng:.6f}", "routeType": "pt",
        "date": d, "time": t, "mode": "TRANSIT", "maxWalkDistance": 1000, "numItineraries": 3}, "route")
    its = (data.get("plan") or {}).get("itineraries") or []
    if not its:
        raise OneMapError("no itinerary")
    best = min(its, key=lambda i: i["duration"])
    steps, steps_en, lines, legs = [], [], [], []
    for leg in best["legs"]:
        mins = max(1, round(leg["duration"] / 60))
        if leg["mode"] == "WALK":
            steps.append(f"步行约 {mins} 分钟到{leg['to']['name'].title()}")
            steps_en.append(f"Walk about {mins} min to {leg['to']['name'].title()}")
        else:
            lines.append(leg.get("route") or leg["mode"])
            rail = leg["mode"] in ("SUBWAY", "RAIL", "TRAM")
            what = "地铁" if rail else "公交"
            steps.append(f"坐{what} {leg.get('route', '')} 到 {leg['to']['name'].title()}（约 {mins} 分钟）")
            steps_en.append(f"Take the {'MRT' if rail else 'bus'} {leg.get('route', '')} to "
                            f"{leg['to']['name'].title()} (about {mins} min)")
        legs.append({"mode": leg["mode"], "route": leg.get("route"), "minutes": mins,
                     "geometry": (leg.get("legGeometry") or {}).get("points")})
    segments = [{"line": l["route"] or l["mode"], "mode": l["mode"], "pts": decode_polyline(l["geometry"])} for l in legs]
    path = [p for seg in segments for p in seg["pts"]]
    return {"minutes": round(best["duration"] / 60), "steps": steps, "steps_en": steps_en,
            "transfers": best.get("transfers", 0),
            "lines": lines, "fare": best.get("fare"), "walk_min": round(best.get("walkTime", 0) / 60),
            "wait_min": round(best.get("waitingTime", 0) / 60), "method": "onemap", "path": path,
            "segments": segments}


def decode_polyline(s: str | None) -> list[list[float]]:
    """Google encoded-polyline decoding (OneMap legGeometry)."""
    if not s:
        return []
    pts, idx, lat, lng = [], 0, 0, 0
    while idx < len(s):
        for which in (0, 1):
            shift = result = 0
            while True:
                b = ord(s[idx]) - 63
                idx += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if which == 0:
                lat += delta
            else:
                lng += delta
        pts.append([lat / 1e5, lng / 1e5])
    return pts


def route_provider(lat: float, lng: float, anchor: Place) -> dict | None:
    """Adapter for geo.agent.compute_geo: real route or None (caller falls back to Dijkstra)."""
    try:
        return route_pt(lat, lng, anchor.latlng)
    except (OneMapError, httpx.HTTPError):
        return None
