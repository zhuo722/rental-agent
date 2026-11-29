"""Approval 2 and the outbox: only the exact approved message can be sent, once."""
from datetime import timedelta

import pytest

from rental_agent.contracts import (ApprovalEvent, ApprovalItem, MessageDraft, Recipient, now,
                                    payload_sha256)
from rental_agent.orchestrator.approval import ApprovalError, ApprovalStore
from rental_agent.outreach import outbox

SECRET = b"test-secret"


def make_draft(body="Hi, is the unit still available?", to="+65 8000 0001"):
    rec = Recipient(display_name="Demo Agent", address=to)
    d = MessageDraft(listing_id="pg:1", recipient=rec, body=body)
    d.payload_sha256 = payload_sha256(rec, d.body, d.attachments)
    return d


@pytest.fixture
def setup(tmp_path):
    store = ApprovalStore(path=tmp_path / "approvals.jsonl", secret=SECRET)
    draft = make_draft()
    req = store.create("s1", "t1", "send_message",
                       [ApprovalItem(item_id=draft.draft_id, payload_sha256=draft.payload_sha256)])
    return store, draft, req, tmp_path / "outbox"


def approve(store, req, draft):
    return store.decide(ApprovalEvent(approval_id=req.approval_id, item_id=draft.draft_id, decision="approve"))


def test_approved_message_is_sent_once(setup):
    store, draft, req, box = setup
    ev = approve(store, req, draft)
    first = outbox.send(draft, req.approval_id, ev.token, store, outbox_dir=box)
    assert first["sent"] is True
    again = outbox.send(draft, req.approval_id, ev.token, store, outbox_dir=box)
    assert again == {"sent": False, "receipt_id": None, "error": "token already used"}
    assert store.status(req.approval_id, draft.draft_id) == "USED"


def test_not_approved_cannot_send(setup):
    store, draft, req, box = setup
    assert outbox.send(draft, req.approval_id, "made-up-token", store, outbox_dir=box)["sent"] is False


def test_edit_after_approval_is_blocked(setup):
    store, draft, req, box = setup
    ev = approve(store, req, draft)
    draft.body += " I will transfer the deposit now."
    res = outbox.send(draft, req.approval_id, ev.token, store, outbox_dir=box)
    assert res["sent"] is False and "hash mismatch" in res["error"]


def test_changed_recipient_is_blocked(setup):
    store, draft, req, box = setup
    ev = approve(store, req, draft)
    draft.recipient = Recipient(display_name="Someone else", address="+65 9000 0002")
    assert outbox.send(draft, req.approval_id, ev.token, store, outbox_dir=box)["sent"] is False


def test_forged_token_is_blocked(setup):
    store, draft, req, box = setup
    approve(store, req, draft)
    from rental_agent import approval_tokens
    forged = approval_tokens.sign(req.approval_id, draft.draft_id, draft.payload_sha256, req.expires_at,
                                  b"guessed-secret")
    assert outbox.send(draft, req.approval_id, forged, store, outbox_dir=box)["error"] == "invalid approval token"


def test_expired_approval_is_blocked(setup):
    store, draft, req, box = setup
    ev = approve(store, req, draft)
    later = req.expires_at + timedelta(minutes=1)
    assert outbox.send(draft, req.approval_id, ev.token, store, at=later, outbox_dir=box)["error"] == "approval expired"


def test_cannot_decide_twice_or_with_wrong_decision(setup):
    store, draft, req, box = setup
    with pytest.raises(ApprovalError):
        store.decide(ApprovalEvent(approval_id=req.approval_id, item_id=draft.draft_id, decision="keep"))
    approve(store, req, draft)
    with pytest.raises(ApprovalError):
        approve(store, req, draft)


def test_state_survives_reload(setup):
    store, draft, req, box = setup
    ev = approve(store, req, draft)
    outbox.send(draft, req.approval_id, ev.token, store, outbox_dir=box)
    reloaded = ApprovalStore(path=store.path, secret=SECRET)
    assert reloaded.status(req.approval_id, draft.draft_id) == "USED"
