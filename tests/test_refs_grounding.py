"""Listing refs from the intent model are only acted on when the message itself points to them.

Regression: for "contact the ones I kept" the model sometimes returned every listing on screen as a ref,
which marked all of them as kept (approval 1) and drafted a message to each."""
import pytest

from rental_agent.orchestrator.chat import mentioned_numbers
from test_i18n_en import FULL_EN, agent, listings, offline  # noqa: F401  (pytest fixtures)


@pytest.mark.parametrize("msg, expected", [
    ("keep 1 and 3", {1, 3}),
    ("给前三套的中介发消息约周末看房", {1, 2, 3}),
    ("第二套太旧了", {2}),
    ("contact the first two", {1, 2}),
    ("message #4", {4}),
    ("2-4 都联系一下", {2, 3, 4}),
    ("contact the ones I kept", set()),
    ("联系保留的房源", set()),
])
def test_mentioned_numbers(msg, expected):
    assert mentioned_numbers(msg) == expected


def kept_two(a):
    a.handle(FULL_EN)
    recs = a.session.result.recommendations
    a.apply_shortlist([{"listing_id": recs[0].listing_id, "decision": "keep", "channel": "ui"},
                       {"listing_id": recs[1].listing_id, "decision": "exclude", "reason_code": "too_far",
                        "channel": "ui"},
                       {"listing_id": recs[2].listing_id, "decision": "keep", "channel": "ui"}])
    return recs


def test_ungrounded_refs_do_not_mark_listings_kept(offline, listings):  # noqa: F811
    a = agent(offline, listings, name="ground1")
    recs = kept_two(a)
    every_name = [a._name(r.listing_id) for r in recs]           # what the model wrongly returned
    r = a.on_contact(every_name, "contact the ones I kept")
    assert r.kind == "drafts" and len(r.data["drafts"]) == 2
    assert set(a.session.kept) == {recs[0].listing_id, recs[2].listing_id}


def test_grounded_refs_still_work(offline, listings):  # noqa: F811
    a = agent(offline, listings, name="ground2")
    recs = kept_two(a)
    r = a.on_contact(["#4"], "also contact number 4")
    assert [d["listing_id"] for d in r.data["drafts"]] == [recs[3].listing_id]
    assert recs[3].listing_id in a.session.kept
    name = a._name(recs[4].listing_id)
    a.send_approval, a.pending = None, None
    r = a.on_contact([name], f"contact {name} too")
    assert [d["listing_id"] for d in r.data["drafts"]] == [recs[4].listing_id]
