"""Dijkstra commute estimate vs a JavaScript reference implementation (one fixed CBD destination).

The graph is a superset of the reference implementation's ride options, so it may only be
faster, never slower. On its 198 listings 194 match exactly; the other 4 use
routes the reference never considered (exit at Prince Edward Road CC32 on the
completed Circle Line loop; Downtown Line -> East-West Line at Bugis).
"""
import json
from pathlib import Path

from rental_agent.geo.transit import js_round, load_graph, walk_min

FIXTURE = Path(__file__).parent / "fixtures" / "js_map_listings.json"
OFFICE = (1.2768, 103.84562)


def rows():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_never_slower_and_mostly_identical():
    g = load_graph()
    exact = 0
    for x in rows():
        r = g.route(x["lat"], x["lng"], *OFFICE, "destination")
        assert r is not None, x["name"]
        assert r.minutes <= x["commute"], (x["name"], r.minutes, x["commute"], r.steps)
        exact += r.minutes == x["commute"]
    assert exact >= 190


def test_nearest_station_walk_matches_js():
    g = load_graph()
    for x in rows():
        _, d = g.nearest(x["lat"], x["lng"])
        assert walk_min(js_round(d)) == x["nearMin"], x["name"]


def test_any_destination_works():
    g = load_graph()
    one_north = (1.2995, 103.7874)          # Fusionopolis, one-north
    changi_bp = (1.3343, 103.9633)          # Changi Business Park
    home = (1.31811, 103.89306)             # next to Paya Lebar MRT
    for dest in (one_north, changi_bp):
        r = g.route(*home, *dest, "公司")
        assert r is not None and 10 < r.minutes < 80, r and r.steps


def test_walk_only_when_destination_is_close():
    g = load_graph()
    r = g.route(1.2790, 103.8440, *OFFICE, "destination")   # ~300 m away
    assert r.method == "walk" and r.minutes <= 6
