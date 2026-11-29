"""'I want to live in X' is where the home must be, not the work place (offline: no LLM, no OneMap).

The conversation that prompted this: "我要住在圣淘沙岛上，预算不限" was read as "works on Sentosa", so the
results were near Sentosa but not on it; "？你在干啥" got the generic help text; and "这些根本没在圣淘沙岛上"
was treated as preference feedback.
"""
import pytest

from rental_agent.contracts import LatLng, Place
from rental_agent.data.snapshot import load_snapshot
from rental_agent.geo import planning
from rental_agent.geo.areas import inside
from rental_agent.observability import trace
from rental_agent.orchestrator import approval, nlu, session as session_mod
from rental_agent.orchestrator.chat import ChatAgent
from rental_agent.outreach import outbox

PLACES = {"raffles place": (1.28393, 103.85143), "sentosa": (1.2494, 103.8303)}


@pytest.fixture(scope="module")
def listings():
    return load_snapshot()


@pytest.fixture
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_MODE", "replay")
    monkeypatch.setenv("LLM_CACHE", "off")
    monkeypatch.setenv("ONEMAP_FAIL", "1")
    monkeypatch.setenv("APPROVAL_SECRET", "test-secret")
    monkeypatch.setattr(session_mod, "_onemap_provider", lambda: None)
    monkeypatch.setattr(trace, "TRACE_DIR_OVERRIDE", tmp_path / "traces")
    monkeypatch.setattr(approval, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(outbox, "OUTBOX_DIR", tmp_path / "outbox")

    def geocode(self, q):
        ll = PLACES.get(q.strip().lower())
        return [Place(name=q.strip().title(), latlng=LatLng(lat=ll[0], lng=ll[1]))] if ll else []
    monkeypatch.setattr(ChatAgent, "_geocode", geocode)
    return tmp_path


def agent(tmp, listings, lang="zh", name="t"):
    return ChatAgent(session_id=f"live-{name}", use_llm=False, listings=listings, profile_path=tmp / f"{name}.json",
                     lang=lang)


def on_sentosa(L) -> bool:
    k = planning.area_of(L.latlng.lat, L.latlng.lng)
    return k is not None and planning.areas()[k]["name"] == "Southern Islands"


def test_live_in_sentosa_is_an_area_not_the_work_place(offline, listings):
    a = agent(offline, listings, name="sentosa")
    r = a.handle("我要住在圣淘沙岛上，预算不限")
    assert r.kind == "clarify"
    assert a.req.anchor is None                                   # not "works on Sentosa"
    (rule,) = [x for x in a.req.areas if x.mode == "only"]
    assert rule.planning_area == "Southern Islands" and "areas" in a.req.hard
    assert a.req.budget_unlimited and a.req.budget_max is None and "budget_max" not in a.req.missing_required()
    assert "anchor" in {q["field"] for q in r.data["clarify"]["questions"]}

    r = a.handle("我在 Raffles Place 上班，要整套，1 月初入住")
    assert r.kind == "results", r.text
    keys = [f.key for f in a.session.result.funnel]
    assert "area_only" in keys and "budget" not in keys
    recs = a.session.result.recommendations
    assert recs and all(on_sentosa(a.session.listings[x.listing_id]) for x in recs)
    # Sentosa has no MRT: listings more than 3 km from a station stay, with a caveat, instead of being dropped
    far = [x for x in recs if a.session.ev.value(x.listing_id, "commute_min") == 99]
    assert all("commute:no_mrt" in x.flags for x in far)
    expected = sum(1 for L in listings if L.latlng and on_sentosa(L) and (L.rent_sgd or 0) >= 1700
                   and not any(f.startswith("room_type:") and f != "room_type:entire_unit" for f in L.features))
    assert a.session.result.candidates == expected


def test_question_mark_explains_the_current_search(offline, listings):
    a = agent(offline, listings, name="explain")
    a.handle("我要住在圣淘沙岛上，预算不限")
    a.handle("我在 Raffles Place 上班，要整套，1 月初入住")
    r = a.handle("？ 你在干啥")
    assert r.kind == "info"
    assert "房子只在" in r.text and "预算不设上限" in r.text and "Raffles Place" in r.text
    assert "哪里理解错了" in r.text
    e = agent(offline, listings, lang="en", name="explain-en")
    e.handle("I want to live in Sentosa, money is no object")
    e.handle("I work at Raffles Place, whole unit, move in late January")
    r = e.handle("??? what are you doing")
    assert r.kind == "info" and "homes only in Sentosa" in r.text and "no budget cap" in r.text


def test_area_complaint_is_a_correction(offline, listings):
    assert nlu.keyword_intent("这些根本没在圣淘沙岛上", {"has_results": True}).intents == ["refine"]
    assert nlu.keyword_extract("我不在乎预算").live_areas.value == ""          # "不在乎" is not a place
    # The old misreading: the work place was set to Sentosa. The correction moves Sentosa to "live in"
    # and asks where the user works instead of keeping a fake commute target.
    a = agent(offline, listings, name="fix")
    a.handle("我在 Sentosa 上班，找整套，最多 8000，1 月初入住")
    assert a.req.anchor is not None and a.session.result is not None
    r = a.handle("这些根本没在圣淘沙岛上")
    assert r.kind == "clarify" and a.req.anchor is None
    assert any(x.mode == "only" and x.planning_area == "Southern Islands" for x in a.req.areas)
    assert not r.data.get("learned")                              # no "set 街区 as a red line?" question


def test_area_rules_from_planning_areas(offline):
    from rental_agent.geo.areas import resolve_area
    bedok = resolve_area("Bedok", lambda q: [], "exclude")
    assert bedok.planning_area == "Bedok" and inside(bedok, 1.3236, 103.9273) and not inside(bedok, 1.3521, 103.8198)
    assert resolve_area("Nowhere Town", lambda q: [], "only") is None
