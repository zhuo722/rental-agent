"""Approval state machine for the two human checkpoints.

Approval 1 ("shortlist"): the user keeps / excludes / skips each recommended listing.
Approval 2 ("send_message"): the user approves / edits / rejects each outgoing message.

    PENDING -approve-> APPROVED -sent-> USED
    PENDING -reject->  REJECTED
    PENDING -edit->    SUPERSEDED   (the edited draft gets a new hash and a new approval)
    PENDING -24h->     EXPIRED
Every request and decision is appended to state/approvals.jsonl (audit trail).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rental_agent import approval_tokens
from rental_agent.config import STATE_DIR
from rental_agent.contracts import ApprovalEvent, ApprovalItem, ApprovalRequest, now

ALLOWED = {"shortlist": {"keep", "exclude", "skip"}, "send_message": {"approve", "reject", "edit"}}


class ApprovalError(ValueError):
    pass


class ApprovalStore:
    def __init__(self, path: Path | None = None, secret: bytes | None = None):
        self.path = path or STATE_DIR / "approvals.jsonl"
        self.secret = secret
        self.requests: dict[str, ApprovalRequest] = {}
        self.events: dict[tuple[str, str], ApprovalEvent] = {}     # latest decision per item
        self.used_tokens: set[str] = set()
        self._load()

    # ------------------------------------------------------------ persistence
    def _load(self) -> None:
        if not self.path.exists():
            return
        for line in self.path.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            if rec["type"] == "request":
                r = ApprovalRequest.model_validate(rec["data"])
                self.requests[r.approval_id] = r
            elif rec["type"] == "event":
                e = ApprovalEvent.model_validate(rec["data"])
                self.events[(e.approval_id, e.item_id)] = e
            elif rec["type"] == "used":
                self.used_tokens.add(rec["data"]["token"])

    def _append(self, kind: str, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": kind, "data": data}, ensure_ascii=False, default=str) + "\n")

    # ------------------------------------------------------------ API
    def create(self, session_id: str, trace_id: str, kind: str, items: list[ApprovalItem],
               ttl: timedelta = timedelta(hours=24)) -> ApprovalRequest:
        if kind == "send_message" and any(not it.payload_sha256 for it in items):
            raise ApprovalError("send_message items must carry payload_sha256")
        req = ApprovalRequest(session_id=session_id, trace_id=trace_id, kind=kind, items=items,
                              expires_at=now() + ttl)
        self.requests[req.approval_id] = req
        self._append("request", req.model_dump(mode="json"))
        return req

    def item(self, approval_id: str, item_id: str) -> tuple[ApprovalRequest, ApprovalItem]:
        req = self.requests.get(approval_id)
        if not req:
            raise ApprovalError(f"unknown approval {approval_id}")
        for it in req.items:
            if it.item_id == item_id:
                return req, it
        raise ApprovalError(f"{item_id} is not part of {approval_id}")

    def status(self, approval_id: str, item_id: str, at: datetime | None = None) -> str:
        req, _ = self.item(approval_id, item_id)
        ev = self.events.get((approval_id, item_id))
        if ev is None:
            return "EXPIRED" if (at or now()) > req.expires_at else "PENDING"
        if ev.decision == "approve":
            return "USED" if ev.token in self.used_tokens else "APPROVED"
        return {"reject": "REJECTED", "edit": "SUPERSEDED"}.get(ev.decision, ev.decision.upper())

    def decide(self, event: ApprovalEvent, at: datetime | None = None) -> ApprovalEvent:
        req, it = self.item(event.approval_id, event.item_id)
        if event.decision not in ALLOWED[req.kind]:
            raise ApprovalError(f"'{event.decision}' is not a valid decision for {req.kind}")
        if (at or now()) > req.expires_at:
            raise ApprovalError("approval expired")
        if self.status(event.approval_id, event.item_id, at) != "PENDING" and req.kind == "send_message":
            raise ApprovalError("this message was already decided; create a new approval")
        if req.kind == "send_message" and event.decision == "approve":
            event.token = approval_tokens.sign(req.approval_id, it.item_id, it.payload_sha256, req.expires_at,
                                               self.secret)
        self.events[(event.approval_id, event.item_id)] = event
        self._append("event", event.model_dump(mode="json"))
        return event

    def mark_used(self, token: str) -> None:
        self.used_tokens.add(token)
        self._append("used", {"token": token, "at": now().isoformat()})

    def pending(self, session_id: str) -> list[ApprovalRequest]:
        return [r for r in self.requests.values() if r.session_id == session_id and
                any(self.status(r.approval_id, it.item_id) == "PENDING" for it in r.items)]
