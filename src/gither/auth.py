"""Short-lived Pulse-key challenge sessions for the Gither web console."""
from __future__ import annotations

import secrets
import time
from dataclasses import dataclass

from .receipts import verify_record


@dataclass(frozen=True)
class Session:
    """An authenticated console session for one Pulse public key, valid until ``expires_at``."""
    token: str
    actor_pub: str
    expires_at: int


class ChallengeAuth:
    """In-memory challenge authority; private keys always remain client-side."""

    def __init__(self, *, ttl_seconds: int = 300) -> None:
        self.ttl_seconds = ttl_seconds
        self._challenges: dict[str, dict] = {}
        self._sessions: dict[str, Session] = {}

    def issue(self, actor_pub: str, *, now: int | None = None) -> dict:
        """Create a single-use signing challenge for ``actor_pub`` that expires after ``ttl_seconds``."""
        current = int(time.time()) if now is None else now
        nonce = secrets.token_urlsafe(24)
        record = {
            "kind": "gither.auth-challenge.v1", "actor": actor_pub, "nonce": nonce,
            "issued_at": current, "expires_at": current + self.ttl_seconds,
        }
        self._challenges[nonce] = record
        return record

    def verify(self, *, actor_pub: str, nonce: str, signature: str, now: int | None = None) -> Session | None:
        """Consume a challenge; open a session only if ``signature`` is the actor's valid signature over it."""
        current = int(time.time()) if now is None else now
        record = self._challenges.pop(nonce, None)
        if record is None or record["actor"] != actor_pub or current >= record["expires_at"]:
            return None
        if not verify_record(actor_pub, record, signature):
            return None
        session = Session(secrets.token_urlsafe(32), actor_pub, current + self.ttl_seconds)
        self._sessions[session.token] = session
        return session

    def actor(self, token: str | None, *, now: int | None = None) -> str | None:
        """Return the public key behind an unexpired session token, or None."""
        current = int(time.time()) if now is None else now
        session = self._sessions.get(token or "")
        if session is None or current >= session.expires_at:
            return None
        return session.actor_pub
