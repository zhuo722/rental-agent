"""English replies (lang="en") end to end, offline: no LLM, no OneMap, nothing written outside tmp.

With LLM_MODE=replay and the cache off every LLM call raises LLMUnavailable, so these tests
exercise the deterministic paths (keyword intent / extraction, template reasons). Chinese stays the
default and its texts are pinned here too.
"""
import json
import re

import pytest

from rental_agent import i18n
from rental_agent.contracts import LatLng, Place, UserRequirement
from rental_agent.data.snapshot import load_snapshot
from rental_agent.guardrails import input as input_guard
from rental_agent.observability import trace
from rental_agent.orchestrator import approval, nlu, session as session_mod
from rental_agent.orchestrator.chat import ChatAgent
from rental_agent.outreach import outbox

CJK = re.compile(r"[㐀-鿿、。（），：；]")
PLACES = {"raffles place": (1.28393, 103.85143), "bishan": (1.35092, 103.84825)}
FULL_EN = "I work at Raffles Place, whole 1-bedroom, max 2800, move in early January"
ZH_ONLY_KEYS = ("display_en", "why_en", "label_en", "steps_en", "note_en")


@pytest.fixture(scope="module")
def listings():
    return load_snapshot()


@pytest.fixture
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_MODE", "replay")          # every uncached call raises ...
    monkeypatch.setenv("LLM_CACHE", "off")            # ... and nothing is cached
    monkeypatch.setenv("ONEMAP_FAIL", "1")
    monkeypatch.setenv("APPROVAL_SECRET", "test-secret")
    monkeypatch.setattr(session_mod, "_onemap_provider", lambda: None)      # Dijkstra commute estimates
    monkeypatch.setattr(trace, "TRACE_DIR_OVERRIDE", tmp_path / "traces")
    monkeypatch.setattr(approval, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(outbox, "OUTBOX_DIR", tmp_path / "outbox")

    def geocode(self, q):
        ll = PLACES.get(q.strip().lower())
        return [Place(name=q.strip().title(), latlng=LatLng(lat=ll[0], lng=ll[1]))] if ll else []
    monkeypatch.setattr(ChatAgent, "_geocode", geocode)
    return tmp_path


def agent(tmp, listings, lang="en", name="t"):
    return ChatAgent(session_id=f"i18n-{name}", use_llm=False, listings=listings, profile_path=tmp / f"{name}.json",
                     lang=lang)


def english(text: str) -> bool:
    return bool(text) and not CJK.search(text)


def answers(clarify: dict, pick: dict[str, int]) -> str:
    """The message the UI sends: the chosen option of every question, joined with clarify['join']."""
    return clarify["join"].join(q["options"][pick.get(q["field"], 0)]["answer"] for q in clarify["questions"]
                                if q["options"])


# ---------------------------------------------------------------- helper
def test_lang_normalisation():
    assert [i18n.norm(x) for x in ("en", "EN", "en-US", "zh", None, "", "fr", 3)] == \
        ["en", "en", "en", "zh", "zh", "zh", "zh", "zh"]
    assert ChatAgent.__init__.__defaults__[-1] == "zh"


# ---------------------------------------------------------------- results
def test_full_english_request_gives_english_results(offline, listings):
    a = agent(offline, listings)
    r = a.handle(FULL_EN)
    assert r.kind == "results", r.text
    assert english(r.text) and "Filtering: " in r.text and "Recommendations (" in r.text
    data = r.data["results"]
    labels = [f["label"] for f in data["funnel"]]
    assert all(english(x) for x in labels) and "Rent at most $2,800" in labels
    assert data["cards"] and all(english(x) for x in r.plan)
    caveats = [c["text"] for card in data["cards"] for c in card["caveats"]]
    assert caveats and all(english(c) for c in caveats)                   # flag-driven caveats
    assert any("estimate" in c or "ask the landlord" in c or "whole unit" in c for c in caveats)
    for card in data["cards"]:
        assert card["reasons"] and all(english(x["text"]) for x in card["reasons"])
        assert all(english(p["why"]) for p in card["parts"])
        assert all(english(e["display"]) for e in card["evidence"] if e["field"] != "availability")
        assert all(english(s) for s in card["route_steps"])
    blob = json.dumps(r.data, ensure_ascii=False)
    assert not any(f'"{k}"' in blob for k in ZH_ONLY_KEYS)                # same keys as the Chinese payload


def test_chinese_payload_has_no_new_keys(offline, listings):
    a = agent(offline, listings, lang="zh", name="zh")
    r = a.handle("我在 Raffles Place 上班，找 1 房 1 卫整租，最多 2800，1 月初入住")
    assert r.kind == "results" and r.text.startswith("筛选过程：有坐标")
    assert r.data["results"]["funnel"][1]["label"] == "租金不超过 $2,800"
    blob = json.dumps(r.data, ensure_ascii=False)
    assert not any(f'"{k}"' in blob for k in ZH_ONLY_KEYS)


# ---------------------------------------------------------------- structured clarification
@pytest.mark.parametrize("lang,first,pick", [
    ("en", "I work in Bishan, looking for a place", {"budget_max": 1, "move_in": 1}),
    ("zh", "我在 Bishan 上班，想租个房子", {"budget_max": 1, "move_in": 1}),
])
def test_vague_request_clarifies_and_option_answers_lead_to_results(offline, listings, lang, first, pick):
    a = agent(offline, listings, lang=lang, name=f"vague-{lang}")
    r = a.handle(first)
    assert r.kind == "clarify"
    c = r.data["clarify"]
    assert {q["field"] for q in c["questions"]} == {"budget_max", "unit_kind", "move_in"}
    assert c["title"] in r.text and all(q["q"] in r.text for q in c["questions"])
    for q in c["questions"]:
        assert q["options"] and all(o["label"] and o["answer"] for o in q["options"])
    if lang == "en":
        assert english(r.text) and english(json.dumps(c, ensure_ascii=False))
    else:
        assert r.text.startswith("还差 3 项：") and c["note"].startswith("其他按默认处理：")
    r2 = a.handle(answers(c, pick))
    assert r2.kind == "results", r2.text
    assert a.req.budget_max == 3000 and a.req.unit_kind == "whole_unit" and a.req.move_in is not None
    assert english(r2.text) if lang == "en" else r2.text.startswith("筛选过程：")


@pytest.mark.parametrize("lang,question,yes", [("en", "I take it you want the whole unit, right?", "Yes, the whole unit"),
                                               ("zh", "我理解为要整套出租，对吗？", "对，要整套")])
def test_unit_confirmation_is_structured(offline, listings, lang, question, yes):
    a = agent(offline, listings, lang=lang, name=f"confirm-{lang}")
    msg = "I work at Raffles Place, 1-bedroom, max 2800, move in early January" if lang == "en" else \
        "我在 Raffles Place 上班，找 1 房 1 卫，最多 2800，1 月初入住"
    r = a.handle(msg)
    assert r.kind == "clarify" and question in r.text
    (q,) = r.data["clarify"]["questions"]
    assert q["field"] == "unit_kind" and q.get("confirm") and q["options"][0]["answer"] == yes
    r2 = a.handle(yes)
    assert r2.kind == "results" and a.req.provenance["unit_kind"] == "user"


def test_chinese_clarification_text_unchanged():
    text = nlu.clarification(UserRequirement(budget_target=2700), 0)
    assert text == ("还差 4 项：\n1. 在哪里上班或上学？（用来算通勤）\n2. 月租上限是多少？[2,900] [3,000] [3,200] [自己填]\n"
                    "3. 要整套还是单间？[整套] [单间]\n4. 最早、最晚什么时候入住？[12 月] [1 月初] [1 月底] [自己填]\n"
                    "其他按默认处理：通勤不设上限，只影响排序；房型不限（随时可以改）。")


# ---------------------------------------------------------------- guardrails
def test_blocked_requests_are_refused_in_the_reply_language(offline, listings):
    r = agent(offline, listings, name="block").handle("Only Chinese landlords please")
    assert r.kind == "blocked" and r.data["category"] == "discrimination"
    assert english(r.text) and "race, religion or nationality" in r.text
    r = agent(offline, listings, lang="zh", name="block-zh").handle("只要华人房东的房子")
    assert r.kind == "blocked" and r.text == input_guard.REFUSALS["discrimination"]


# ---------------------------------------------------------------- approvals, buttons, send status
def test_english_approval_flow_and_send_status(offline, listings):
    a = agent(offline, listings, name="flow")
    r = a.handle(FULL_EN)
    recs = a.session.result.recommendations
    r = a.apply_shortlist([{"listing_id": recs[0].listing_id, "decision": "keep", "channel": "ui"},
                           {"listing_id": recs[1].listing_id, "decision": "keep", "channel": "ui"},
                           {"listing_id": recs[2].listing_id, "decision": "exclude", "reason_code": "too_far",
                            "channel": "ui"}])
    assert r.kind == "approved_1" and english(r.text) and "Contact the kept listings" in r.text
    assert nlu.button_intent("Contact the kept listings").intents == ["contact"]
    assert nlu.button_intent("联系保留的房源").intents == ["contact"]
    r = a.handle("Contact the kept listings")
    assert r.kind == "drafts" and english(r.text) and len(r.data["drafts"]) == 2
    r = a.handle("edit 2: Hi, is this unit still available for a January move-in? Thanks!")
    assert r.kind == "sent" and r.data["status"] == {2: "EDITED"} and english(r.text)
    r = a.handle("approve all")
    assert r.data["status"] == {1: "SENT", 2: "SENT"} and len(r.data["sent"]) == 2 and english(r.text)
    assert (offline / "outbox" / "sent.jsonl").read_text().count("\n") == 2
    r = a.on_send({"action": "approve", "n": 1})
    assert r.data["status"] == {1: "ALREADY"} and english(r.text)


def test_chinese_send_status(offline, listings):
    a = agent(offline, listings, lang="zh", name="send-zh")
    a.handle("我在 Raffles Place 上班，找 1 房 1 卫整租，最多 2800，1 月初入住")
    a.apply_shortlist([{"listing_id": a.session.result.recommendations[0].listing_id, "decision": "keep"}])
    r = a.handle("联系保留的房源")
    assert r.kind == "drafts"
    r = a.handle("拒绝 1")
    assert r.text == "第 1 条不发了。" and r.data == {"sent": [], "status": {1: "REJECTED"}, "trace_id": r.data["trace_id"]}


def test_switching_language_mid_session(offline, listings):
    a = agent(offline, listings, lang="zh", name="switch")
    r = a.handle(FULL_EN)                                    # English input, Chinese replies
    assert r.kind == "results" and r.text.startswith("筛选过程：")
    r = a.handle("/help", lang="en")
    assert english(r.text) and a.lang == "en"
    assert a.set_lang("klingon") == "zh"


# ---------------------------------------------------------------- landing page, LLM-free pieces
def test_landing_payload_in_english(offline, monkeypatch):
    from rental_agent.ui import landing
    monkeypatch.setattr(landing, "STATE_DIR", offline / "state")
    monkeypatch.setattr(landing, "_memo", {})
    en, zh = landing.payload("en"), landing.payload()
    assert [f["label"] for f in en["funnel"]] and all(english(f["label"]) for f in en["funnel"])
    assert all(english(e["display"]) for e in en["evidence"] if e["field"] != "availability")
    assert zh["funnel"][0]["label"].startswith("租金不超过") and en["funnel"][0]["label"].startswith("Rent at most")
    assert en["drop"] == zh["drop"] and en["top"] == zh["top"]           # same data, other language
    assert landing.payload("fr") is landing.payload("zh")


def test_lease_answer_in_english_without_llm(offline):
    from rental_agent.listing import rag
    res = rag.answer("How is stamp duty calculated? Rent 3000 a month, 2 years", lang="en")
    assert "$288" in res["answer_md"] and english(res["answer_md"]) and "not legal advice" in res["answer_md"]
    assert all(english(c["title"]) for c in res["citations"])
    zh = rag.answer("印花税怎么算？月租 3000，租 2 年")
    assert "应缴印花税 $288" in zh["answer_md"] and zh["answer_md"].endswith("（以上不构成法律意见，以官方页面和你的租约为准。）")


def test_english_llm_reasons_are_validated_and_rendered(offline, listings, monkeypatch):
    """The English explain prompt with a stubbed model answer: placeholders filled from display_en."""
    from rental_agent import llm
    from rental_agent.orchestrator import explain_llm
    a = agent(offline, listings, name="explain")
    a.handle(FULL_EN)
    rec = a.session.result.recommendations[0]
    tbl, alias = explain_llm.table(rec.listing_id, a.session.ev, rec.score, "en")
    assert english(tbl)
    e_commute = next(k for k, v in alias.items() if k.startswith("E") and v.field == "commute_min")
    e_walk = next(k for k, v in alias.items() if k.startswith("E") and v.field == "walk_mrt_min")
    e_word = next(k for k, v in alias.items() if k.startswith("E") and v.field in ("built_year", "pet_policy", "furnishing"))
    s_commute = next(k for k, v in alias.items() if k.startswith("S") and v.dim == "commute")
    good = explain_llm.ExplainOut(reasons=[explain_llm.Item(template=f"{{{e_commute}}} and {{{e_word}}}",
                                                            evidence=[e_commute, e_word])])
    assert explain_llm.validate(good, alias, "en") == []
    bad = explain_llm.ExplainOut(reasons=[
        explain_llm.Item(template=f"walk {{{e_walk}}}", evidence=[e_walk]),                  # repeats "walk"
        explain_llm.Item(template=f"only five minutes, {{{e_commute}}}", evidence=[e_commute]),  # typed quantity
        explain_llm.Item(template=f"close to the station, {{{e_walk}}}", evidence=[e_walk]),   # judgement, no S
        explain_llm.Item(template=f"commute is {{{s_commute}}}", evidence=[s_commute])])       # repeats "commute"
    errors = explain_llm.validate(bad, alias, "en")
    assert len(errors) == 4, errors
    seen = []

    def fake_generate(task, system, prompt, schema, **kw):
        seen.append((task, system))
        return llm.LLMResult(good, "", "stub")
    monkeypatch.setattr(llm, "generate", fake_generate)
    reasons, caveats, grounding = explain_llm.explain(rec.score, a.session.ev, rec.flags, a.req, "en")
    assert grounding == "llm_validated" and seen[0][0] == "explain:en:v1" and "English" in seen[0][1]
    word = alias[e_word].display
    assert english(reasons[0].text) and not reasons[0].text[0].islower()
    assert reasons[0].text.endswith(" and " + word[0].lower() + word[1:])     # "..., and built in 2017" mid-sentence
    assert reasons[0].evidence_ids == [alias[e_commute].evidence_id, alias[e_word].evidence_id]
    explain_llm.explain(rec.score, a.session.ev, rec.flags, a.req)                  # zh: original task and prompt
    assert seen[1] == ("explain:v1", explain_llm.SYSTEM)


# ---------------------------------------------------------------- HTTP API
def test_api_lang_fields(offline, monkeypatch):
    from fastapi.testclient import TestClient
    from rental_agent.ui import landing, server
    monkeypatch.setattr(landing, "STATE_DIR", offline / "state")
    monkeypatch.setattr(landing, "_memo", {})
    c = TestClient(server.app)
    zh = c.post("/api/session").json()                                 # no body: Chinese, as before
    en = c.post("/api/session", json={"lang": "en"}).json()
    assert zh["lang"] == "zh" and en["lang"] == "en" and c.post("/api/session?lang=EN").json()["lang"] == "en"
    r = c.post("/api/chat", json={"session_id": en["session_id"], "message": "/help"}).json()
    assert r["kind"] == "help" and english(r["text"])
    assert set(r) == {"text", "kind", "data", "plan", "intents", "pending", "profile", "requirement"}
    r = c.post("/api/chat", json={"session_id": zh["session_id"], "message": "/help"}).json()
    assert r["text"] == i18n.M["help"][0]
    r = c.post("/api/chat", json={"session_id": zh["session_id"], "message": "Only Chinese landlords please",
                                  "lang": "en"}).json()                   # per-request override ...
    assert r["kind"] == "blocked" and english(r["text"])
    r = c.post("/api/relax", json={"session_id": zh["session_id"], "index": 0}).json()   # ... that sticks
    assert r["text"] == "There's no such relaxation option."
    r = c.post("/api/relax", json={"session_id": zh["session_id"], "index": 0, "lang": "zh"}).json()
    assert r["text"] == "没有这个放宽选项。"
    assert c.post("/api/send", json={"session_id": zh["session_id"], "action": "approve", "n": 1,
                                     "lang": "en"}).status_code == 400
    land = c.get("/api/landing?lang=en").json()
    assert land["funnel"] and all(english(f["label"]) for f in land["funnel"])
