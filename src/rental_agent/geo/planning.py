"""Singapore's planning areas (URA Master Plan 2019) as a grid of land cells.

The polygons (data/geo/planning_areas.json, from scripts/fetch_planning_areas.py) are cut into a
hexagonal grid of cells about 240 m apart; each cell knows its planning area. Used to place listings
in areas (stratified sampling of the snapshot, per-area rent labels) and to draw the island as dots.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache

from rental_agent.config import GEO_DIR

STEP_M = 240
LAT0, LAT1, LNG0, LNG1 = 1.15, 1.48, 103.59, 104.10
DLAT = STEP_M / 111_320 * 0.866                     # hexagonal rows
DLNG = STEP_M / 111_320 / math.cos(math.radians(1.35))


@lru_cache(maxsize=1)
def areas() -> list[dict]:
    p = GEO_DIR / "planning_areas.json"
    return json.loads(p.read_text(encoding="utf-8"))["items"] if p.exists() else []


@lru_cache(maxsize=1)
def grid() -> tuple[list[list[int]], dict[tuple[int, int], int]]:
    """(rows as [r, c0, c1, c0, c1, ...], cell -> planning-area index). Even-odd rule per area."""
    items = areas()
    edges = []                                       # per area: (lat_min, lat_max, [(la1, ln1, la2, ln2), ...])
    for a in items:
        es = []
        for ring in a["rings"]:
            for (la1, ln1), (la2, ln2) in zip(ring, ring[1:] + ring[:1]):
                if la1 != la2:
                    es.append((la1, ln1, la2, ln2))
        lats = [p[0] for ring in a["rings"] for p in ring]
        edges.append((min(lats), max(lats), es))
    rows, cell_area = [], {}
    for r in range(int((LAT1 - LAT0) / DLAT) + 1):
        lat = LAT0 + r * DLAT
        off = 0.5 if r % 2 else 0.0
        cols: dict[int, int] = {}
        for ai, (lo, hi, es) in enumerate(edges):
            if not lo <= lat <= hi:
                continue
            xs = sorted(ln1 + (lat - la1) * (ln2 - ln1) / (la2 - la1) for la1, ln1, la2, ln2 in es
                        if (la1 > lat) != (la2 > lat))
            for k in range(0, len(xs) - 1, 2):
                for c in range(math.ceil((xs[k] - LNG0) / DLNG - off), math.floor((xs[k + 1] - LNG0) / DLNG - off) + 1):
                    cols[c] = ai
        if not cols:
            continue
        run, cs = [r], sorted(cols)
        start = prev = cs[0]
        for c in cs[1:] + [None]:
            if c is not None and c == prev + 1:
                prev = c
                continue
            run += [start, prev]
            if c is not None:
                start = prev = c
        rows.append(run)
        for c, ai in cols.items():
            cell_area[(r, c)] = ai
    return rows, cell_area


def area_of(lat: float, lng: float) -> int | None:
    """Planning-area index of a point (nearest land cell within one step), or None at sea."""
    _, cell_area = grid()
    r0 = round((lat - LAT0) / DLAT)
    for r in (r0, r0 - 1, r0 + 1):
        c0 = round((lng - LNG0) / DLNG - (0.5 if r % 2 else 0.0))
        for c in (c0, c0 - 1, c0 + 1):
            if (r, c) in cell_area:
                return cell_area[(r, c)]
    return None
