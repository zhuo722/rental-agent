"""Signing and verifying send-approval tokens.

What the user approves is the exact payload hash (recipient + body + attachments).
On approval the orchestrator signs   HMAC(secret, approval_id|item_id|sha|expires_at).
The outbox recomputes the hash and the signature before sending, so:
  * editing one character after approval -> hash differs -> blocked
  * changing the recipient                -> hash differs -> blocked
  * an LLM inventing a token              -> signature differs -> blocked (it never sees the secret)
  * replaying a used token / after expiry -> blocked
The secret lives in APPROVAL_SECRET or state/.approval_secret, never in prompts or traces.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime

from rental_agent.config import STATE_DIR, env


def get_secret() -> bytes:
    value = env("APPROVAL_SECRET")
    if value:
        return value.encode()
    path = STATE_DIR / ".approval_secret"
    if not path.exists():
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32))
        os.chmod(path, 0o600)
    return path.read_text().strip().encode()


def sign(approval_id: str, item_id: str, sha: str, expires_at: datetime, secret: bytes | None = None) -> str:
    msg = f"{approval_id}|{item_id}|{sha}|{expires_at.isoformat()}".encode()
    return hmac.new(secret or get_secret(), msg, hashlib.sha256).hexdigest()


def verify(token: str, approval_id: str, item_id: str, sha: str, expires_at: datetime,
           secret: bytes | None = None) -> bool:
    return hmac.compare_digest(token or "", sign(approval_id, item_id, sha, expires_at, secret))
