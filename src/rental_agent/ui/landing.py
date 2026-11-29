"""Data for the product landing page: every listing as a dot on the map, plus one demo search.

The landing animation is built from real numbers, not decoration: the snapshot's coordinates
and rents, a demo request run through the same pipeline the agent uses (so each particle drops
out of the funnel at the step that actually removed that listing), the top ten with their
commute routes, the #1 listing's evidence, and the headline evaluation results.

No LLM and no OneMap calls: the search runs with `use_llm=False`, so it is fast and offline.
The payload is cached on disk per snapshot version and language: payload("zh") (default) or
payload("en") — same keys, with funnel labels and evidence texts in that language.
"""
from __future__ import annotations

import hashlib
import json
import statistics
from collections import Counter

from rental_agent.config import ROOT, SNAPSHOT_DATE, SNAPSHOT_PATH, STATE_DIR
from rental_agent.i18n import is_en, norm
from rental_agent.observability import trace
from rental_agent.ui import landmap

VERSION = 8                                   # bump when the payload shape changes
TYPE_CODE = {"hdb": 0, "condo": 1, "apartment": 1, "landed": 2}
EVIDENCE_SKIP = {"route", "open_question", "missing_info", "quality_score", "area_flag", "nearest_mrt"}
_memo: dict[str, tuple[str, dict]] = {}       # lang -> (cache key, payload)


def _key(lang: str = "zh") -> str:
    """Changes with the snapshot, the payload version, the language and the evaluation reports."""
    st = SNAPSHOT_PATH.stat()
    reports = ROOT / "evals" / "reports"
    evals = [str(f.stat().st_mtime_ns) for f in sorted(reports.glob("*.json"))] if reports.exists() else []
    return hashlib.sha1(f"{VERSION}:{lang}:{st.st_mtime_ns}:{st.st_size}:{','.join(evals)}".encode()).hexdigest()[:12]


def _evals() -> dict:
    folder = ROOT / "evals" / "reports"

    def load(name):
        p = folder / f"{name}.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    out: dict = {}
    if red := load("redteam"):
        out["asr"], out["fpr"], out["attacks"] = red["full"]["asr"], red["full"]["fpr"], red["full"]["attacks"]
    if tasks := load("tasks"):
        out["tasks"] = [sum(1 for t in tasks if t["passed"]), len(tasks)]
    if learn := load("learn"):
        res = learn["results"]
        out["learn_wins"] = [sum(1 for u in res if res[u]["learner"]["round2"]["ndcg10"] >
                                 max(res[u]["none"]["round2"]["ndcg10"], res[u]["threshold"]["round2"]["ndcg10"])),
                             len(res)]
    if comp := load("components"):
        if comp.get("commute", {}).get("n"):
            out["commute_mae"] = comp["commute"]["mae_min"]
        if "rag" in comp:
            out["rag"] = comp["rag"]["key_fact_accuracy"]
    return out


def _whole(L) -> bool:
    """Counts as a whole unit for the per-area median: not marked as a room, and not room-priced."""
    return (L.rent_sgd or 0) >= 1700 and not any(f.startswith("room_type:") and f != "room_type:entire_unit"
                                                  for f in L.features)


def build(lang: str = "zh") -> dict:
    from rental_agent import personas
    from rental_agent.geo.transit import load_graph
    from rental_agent.orchestrator.session import Session

    en = is_en(lang)
    req = personas.p1_raffles_place()
    with trace.session("landing"), trace.turn():
        s = Session(session_id="landing", use_llm=False)
        res = s.search(req, top_n=10, lang=norm(lang))
    listings = s.listings
    ids = [i for i, L in listings.items() if L.latlng is not None]
    index = {i: k for k, i in enumerate(ids)}
    points = [[round(L.latlng.lat, 5), round(L.latlng.lng, 5), L.rent_sgd or 0, TYPE_CODE.get(L.property_type, 3)]
              for L in (listings[i] for i in ids)]

    steps = [f for f in res.funnel if f.key != "coords"]     # listings without coordinates are not drawn at all
    drop = [len(steps)] * len(ids)                            # len(steps) = passed every step
    for k, f in enumerate(steps):
        for i in f.removed_ids:
            if i in index:
                drop[index[i]] = k

    top = []
    for r in res.recommendations:
        L = listings[r.listing_id]
        route = s.ev.value(r.listing_id, "route") or {}
        top.append({"i": index[r.listing_id], "name": L.building or L.title, "rent": L.rent_sgd,
                    "score": r.score.total, "commute": s.ev.value(r.listing_id, "commute_min"),
                    "path": [[round(a, 5), round(b, 5)] for a, b in route.get("path", [])]})

    evidence, showcase = [], None
    if res.recommendations:
        # The evidence chapter shows the top-ten listing with the richest real evidence: quotes from
        # the original post count most, then the number of different source kinds. "Not mentioned"
        # items (status unknown) are left out — they are questions, not evidence.
        def usable(lid):
            return [e for e in s.ev.by_listing.get(lid, {}).values()
                    if e.field not in EVIDENCE_SKIP and e.display and e.status != "unknown"]

        def quotes(lid):
            return sum(1 for e in usable(lid) if e.source.kind == "listing_text" and e.source.quote)

        def richness(lid):
            return 3 * quotes(lid) + len({e.source.kind for e in usable(lid)})
        best = max(res.recommendations, key=lambda r: (richness(r.listing_id), -r.rank))
        best_id, rank = best.listing_id, best.rank
        if not quotes(best_id):
            # None of the top ten quotes its own post (some sources carry no text): show a listing that
            # passed every rule and does, labelled as such rather than with a rank.
            from rental_agent.orchestrator import prefilter
            passing, _, _ = prefilter.run(s.listings, s.ev, req)
            sane = lambda i: listings[i].size_sqft is None or 250 <= listings[i].size_sqft <= 4000   # noqa: E731
            api = lambda i: any(e.source.kind == "api" for e in usable(i))                            # noqa: E731
            quoted = [i for i in passing if i in index and quotes(i) and sane(i)]
            if quoted:
                best_id = max(quoted, key=lambda i: (api(i), richness(i), -(s.ev.value(i, "commute_min") or 99), i))
                rank = None
        L = listings[best_id]
        showcase = {"i": index[best_id], "name": L.building or L.title, "rent": L.rent_sgd, "rank": rank}
        ev = sorted(usable(best_id), key=lambda e: (e.source.kind != "listing_text", not e.source.quote))
        seen_kinds: Counter = Counter()
        for e in ev:
            if seen_kinds[e.source.kind] >= 2:
                continue
            seen_kinds[e.source.kind] += 1
            evidence.append({"field": e.field, "kind": e.source.kind,
                             "display": ((e.display_en or e.display) if en else e.display)[:60],
                             "quote": (e.source.quote or "")[:90]})

    rents = [L.rent_sgd for L in (listings[i] for i in ids) if L.rent_sgd]
    g = load_graph()
    lines: dict[str, list] = {}
    for _, st in sorted(g.st.items(), key=lambda kv: (kv[1].line, kv[1].number)):
        lines.setdefault(st.line, []).append([round(st.lat, 5), round(st.lng, 5)])

    return {
        "snapshot_date": str(SNAPSHOT_DATE), "total": len(listings), "with_coords": len(ids),
        "sources": dict(Counter(L.source for L in listings.values())),
        "points": points, "funnel": [{"stage": f.stage, "label": f.text("en" if en else "zh"), "key": f.key,
                                      "arg": f.arg, "before": f.before, "after": f.after} for f in steps],
        "rent_q": [int(statistics.quantiles(rents, n=20)[k]) for k in (0, 9, 18)] if len(rents) > 20 else None,
        **landmap.payload([(L.latlng.lat, L.latlng.lng, L.rent_sgd or 0, _whole(L)) for L in (listings[i] for i in ids)]),
        "drop": drop, "candidates": res.candidates, "top": top,
        # door-to-door minutes from every listing to the demo office (-1 = none); the commute chapter colours by it
        "commute": [int(c) if isinstance(c := s.ev.value(i, "commute_min"), (int, float)) and c < 99 else -1 for i in ids],
        "anchor": {"name": req.anchor.name, "lat": req.anchor.latlng.lat, "lng": req.anchor.latlng.lng},
        "evidence": evidence[:6], "showcase": showcase, "lines": lines, "evals": _evals(),
    }


def payload(lang: str | None = None) -> dict:
    """Landing data in 'zh' (default) or 'en'; unknown values mean zh."""
    lang = norm(lang)
    key = _key(lang)
    hit = _memo.get(lang)
    if hit and hit[0] == key:
        return hit[1]
    path = STATE_DIR / f"landing-{key}.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = build(lang)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    _memo[lang] = (key, data)
    return data
