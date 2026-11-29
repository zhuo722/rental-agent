"""PII redaction and the trace logger."""
import json

from rental_agent.guardrails.pii import agent_name_variants, contains_pii, redact
from rental_agent.observability import trace


def test_redacts_singapore_pii_but_keeps_listing_facts():
    text = ("Call Kelly kokPropnex at 9123 4567 / +65 81234567 or 9852.3304, R045288F, a@b.com, "
            "card 4111 1111 1111 1111, wx: abc_12345. $2,600/mo, 1,001 sqft, postal 328704, ID 21000001")
    r = redact(text, names=agent_name_variants("Kelly Kok Seow Cheng PROPNEX"))
    assert contains_pii(r.text) == []
    for keep in ("$2,600/mo", "1,001 sqft", "328704", "21000001"):
        assert keep in r.text
    assert set(r.kinds) == {"AGENT", "CARD", "CEA_NO", "EMAIL", "PHONE", "WECHAT"}


def test_obfuscated_phone_and_contact_names():
    r = redact("Call/text Sharon Loh 985233O4 or 9•0•0•4•0•9•4•4 for viewing. Contact Us today!")
    assert "985233O4" not in r.text and "9•0•0•4" not in r.text
    assert "Sharon Loh" not in r.text and "Contact Us" in r.text


def test_name_does_not_match_inside_words():
    r = redact("Sheltered walkway to Sengkang MRT", names=["Ng Kang"])
    assert r.text == "Sheltered walkway to Sengkang MRT"


def test_trace_spans_nest_and_hide_pii(tmp_path):
    trace.TRACE_DIR_OVERRIDE = tmp_path
    try:
        with trace.session("s-test"), trace.turn("t-1"):
            with trace.span("orchestrator", "step", "outer") as outer:
                with trace.span("listing_agent", "llm_call", "review") as inner:
                    inner.set(model="m", tokens_in=10, tokens_out=5, input="call 9123 4567")
                outer.set(output="done")
        events = trace.load("s-test")
        assert [e.name for e in events] == ["review", "outer"]
        review, outer_ev = events
        assert review.parent_span_id == outer_ev.span_id and review.trace_id == "t-1"
        assert "9123" not in json.dumps([e.model_dump(mode="json") for e in events])
        assert review.tokens_in == 10
    finally:
        trace.TRACE_DIR_OVERRIDE = None


def test_worker_thread_spans_keep_session_and_parent(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    trace.TRACE_DIR_OVERRIDE = tmp_path
    try:
        with trace.session("s_pool"), trace.turn("t_pool"):
            with trace.span("orchestrator", "step", "explain") as parent:
                def work(i):
                    with trace.span("llm", "llm_call", f"explain:{i}"):
                        return i
                with ThreadPoolExecutor(max_workers=3) as pool:
                    assert list(pool.map(trace.bind(work), range(6))) == list(range(6))
        events = trace.load("s_pool")
        calls = [e for e in events if e.kind == "llm_call"]
        assert len(calls) == 6
        assert all(e.trace_id == "t_pool" and e.parent_span_id == parent.span_id for e in calls)
        assert not (tmp_path / "no-session.jsonl").exists()
    finally:
        trace.TRACE_DIR_OVERRIDE = None
