"""Singapore as a dot matrix for the landing page: land cells as row runs (a few kilobytes; the
browser turns them back into points) and per-planning-area labels with the median whole-unit rent."""
from __future__ import annotations

import statistics

from rental_agent.geo.planning import DLAT, DLNG, LAT0, LNG0, area_of, areas, grid


def payload(points: list[tuple[float, float, int, bool]]) -> dict:
    """Land cells plus per-area label data. points: (lat, lng, rent, whole_unit)."""
    items = areas()
    if not items:
        return {}
    rows, cell_area = grid()
    sums: dict[int, list] = {}
    for ai in cell_area.values():
        sums.setdefault(ai, [0, 0.0, 0.0])
    for (r, c), ai in cell_area.items():
        s = sums[ai]
        s[0] += 1
        s[1] += LAT0 + r * DLAT
        s[2] += LNG0 + (c + (0.5 if r % 2 else 0.0)) * DLNG
    rents: dict[int, list[int]] = {}
    counts: dict[int, int] = {}
    for lat, lng, rent, whole in points:
        ai = area_of(lat, lng)
        if ai is None:
            continue
        counts[ai] = counts.get(ai, 0) + 1
        if whole and rent:
            rents.setdefault(ai, []).append(rent)
    out_areas = []
    for ai, (n, sl, sg) in sums.items():
        rs = rents.get(ai, [])
        out_areas.append({"name": items[ai]["name"], "lat": round(sl / n, 5), "lng": round(sg / n, 5),
                          "cells": n, "listings": counts.get(ai, 0),
                          "median": int(statistics.median(rs)) if len(rs) >= 15 else None})
    out_areas.sort(key=lambda a: -a["listings"])
    return {"land": {"lat0": LAT0, "lng0": LNG0, "dlat": round(DLAT, 7), "dlng": round(DLNG, 7), "rows": rows},
            "areas": out_areas}
