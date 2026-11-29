"""Save Singapore's planning-area polygons (URA Master Plan 2019, via OneMap) for the landing map.

    PYTHONPATH=src .venv/bin/python scripts/fetch_planning_areas.py

Writes data/geo/planning_areas.json: one entry per planning area with its rings simplified to about
20 m (Douglas-Peucker), coordinates as [lat, lng]. The landing page uses it to draw the island as a
dot matrix and to name areas; nothing in the agent's reasoning depends on it.
Needs the OneMap account in .env (the same one the commute agent uses).
"""
from __future__ import annotations

import json
import math

import httpx

from rental_agent.config import GEO_DIR
from rental_agent.geo import onemap

TOLERANCE = 0.0002          # degrees, about 22 m


def _perp(p, a, b) -> float:
    (y, x), (y1, x1), (y2, x2) = p, a, b
    dx, dy = x2 - x1, y2 - y1
    if dx == dy == 0:
        return math.hypot(x - x1, y - y1)
    return abs(dy * x - dx * y + x2 * y1 - y2 * x1) / math.hypot(dx, dy)


def simplify(pts: list, tol: float = TOLERANCE) -> list:
    """Douglas-Peucker, iterative (rings can have thousands of points)."""
    if len(pts) < 4:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        best, k = 0.0, -1
        for m in range(i + 1, j):
            d = _perp(pts[m], pts[i], pts[j])
            if d > best:
                best, k = d, m
        if best > tol and k > 0:
            keep[k] = True
            stack += [(i, k), (k, j)]
    return [p for p, f in zip(pts, keep) if f]


def main() -> None:
    r = httpx.get(f"{onemap.BASE}/api/public/popapi/getAllPlanningarea", params={"year": "2019"},
                  headers={"Authorization": onemap.token()}, timeout=90)
    r.raise_for_status()
    items, n_in, n_out = [], 0, 0
    for row in r.json()["SearchResults"]:
        geo = json.loads(row["geojson"])
        polys = geo["coordinates"] if geo["type"] == "MultiPolygon" else [geo["coordinates"]]
        rings = []
        for poly in polys:
            for ring in poly:
                pts = [[round(lat, 5), round(lng, 5)] for lng, lat in ring]
                n_in += len(pts)
                s = simplify(pts)
                if len(s) >= 4:
                    rings.append(s)
                    n_out += len(s)
        items.append({"name": row["pln_area_n"].title(), "rings": rings})
    out = {"source": "OneMap getAllPlanningarea, URA Master Plan 2019; simplified to ~20 m",
           "items": sorted(items, key=lambda x: x["name"])}
    path = GEO_DIR / "planning_areas.json"
    path.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"{len(items)} planning areas, {n_in} -> {n_out} points, {path.stat().st_size // 1024} KB -> {path}")


if __name__ == "__main__":
    main()
