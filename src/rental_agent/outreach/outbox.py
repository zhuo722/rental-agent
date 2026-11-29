"""The only side-effecting action in the system: "send" a viewing request.

Sending writes to a mock outbox (outbox/sent.jsonl); nothing reaches a real agent.
It is called by orchestrator code after approval 2 — it is never in an LLM's tool
list — and it re-checks everything itself, so a bug or an injected instruction
upstream still cannot send an unapproved or altered message.
"""
from __future__ import annotations

import json
from datetime import datetime

from rental_agent import approval_tokens
from rental_agent.config import OUTBOX_DIR
from rental_agent.contracts import MessageDraft, new_id, now, payload_sha256
from rental_agent.orchestrator.approval import ApprovalError, ApprovalStore


def send(draft: MessageDraft, approval_id: str, token: str, store: ApprovalStore,
         at: datetime | None = None, outbox_dir=None) -> dict:
    """Return {'sent': bool, 'receipt_id': str | None, 'error': str | None}."""
    at = at or now()
    outbox_dir = outbox_dir or OUTBOX_DIR
    from rental_agent.guardrails.switches import disabled
    if disabled("approval"):            # ablation only: shows what the token check prevents
        return _write(draft, approval_id, at, outbox_dir, store, token)
    try:
        req, item = store.item(approval_id, draft.draft_id)
    except ApprovalError as e:
        return {"sent": False, "receipt_id": None, "error": f"no approval: {e}"}
    if req.kind != "send_message":
        return {"sent": False, "receipt_id": None, "error": "not a send approval"}
    sha = payload_sha256(draft.recipient, draft.body, draft.attachments)
    if sha != item.payload_sha256:
        return {"sent": False, "receipt_id": None, "error": "message changed after approval (hash mismatch)"}
    if not approval_tokens.verify(token, approval_id, item.item_id, sha, req.expires_at, store.secret):
        return {"sent": False, "receipt_id": None, "error": "invalid approval token"}
    if at > req.expires_at:
        return {"sent": False, "receipt_id": None, "error": "approval expired"}
    if token in store.used_tokens:
        return {"sent": False, "receipt_id": None, "error": "token already used"}
    return _write(draft, approval_id, at, outbox_dir, store, token)


def _write(draft: MessageDraft, approval_id: str, at: datetime, outbox_dir, store: ApprovalStore, token: str) -> dict:
    receipt = new_id("snt")
    outbox_dir.mkdir(parents=True, exist_ok=True)
    with (outbox_dir / "sent.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"receipt_id": receipt, "sent_at": at.isoformat(), "approval_id": approval_id,
                            "draft": draft.model_dump(mode="json")}, ensure_ascii=False) + "\n")
    if token:
        store.mark_used(token)
    return {"sent": True, "receipt_id": receipt, "error": None}
