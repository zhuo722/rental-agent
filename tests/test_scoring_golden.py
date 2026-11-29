"""The Python scorer must reproduce the old JS tool exactly on its 198 listings."""
import json
from datetime import date
from pathlib import Path

from rental_agent.orchestrator.scoring import Facts, ScoringContext, lin, js_round, score_listing

FIXTURE = Path(__file__).parent / "fixtures" / "js_map_listings.json"
JS_DATE = date(2026, 11, 23)        # the day the JS scores were taken (freshness counts from it)


def facts_from_js(x: dict) -> Facts:
    listed = x.get("listedFull") or (f"2026-{x['listed']}" if x.get("listed") else None)
    listed_on = date.fromisoformat(listed) if listed and len(listed) == 10 else None
    return Facts(
        commute_min=x["commute"], walk_mrt_min=x["nearMin"], built_year=x["built"] or None,
        rent=x["rent"] or None, pet_policy="allowed" if x["pet"] == 1 else "unknown",
        available_text=x["avail"] or None, size_sqft=x["sqft"] or None,
        area_core=bool(x["core"]), area_mode="penalize" if x["gey"] else None, listed_on=listed_on,
    )


def test_js_round_matches_javascript():
    assert js_round(2.5) == 3 and js_round(-2.5) == -2 and js_round(0.49) == 0
    assert lin(20, 20, 55) == 100 and lin(55, 20, 55) == 0 and lin(60, 20, 55) == 0


def test_all_198_scores_match_js():
    rows = json.loads(FIXTURE.read_text(encoding="utf-8"))
    ctx = ScoringContext(compat_js=True, snapshot_date=JS_DATE)
    mismatches = []
    for x in rows:
        got = score_listing(str(x["id"]), facts_from_js(x), ctx).total
        if got != x["score"]:
            mismatches.append((x["id"], x["name"], x["score"], got))
    assert len(rows) == 198
    assert mismatches == [], mismatches[:10]
