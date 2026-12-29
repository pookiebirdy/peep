# python_clean_before.py — Python 3.11+, ZeroLemma Gate fixture. Baseline user session store before clean edit.

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SessionEntry:
    session_id: str
    user_id: str
    expires_at: float


class SessionStore:
    """In-memory session store with expiration validation."""

    def __init__(self, default_ttl_seconds: float = 3600.0) -> None:
        self._default_ttl = default_ttl_seconds
        self._sessions: dict[str, SessionEntry] = {}

    def create_session(self, session_id: str, user_id: str, ttl_seconds: float | None = None) -> SessionEntry:
        assert session_id, "session_id must not be empty"
        if not user_id:
            raise ValueError("user_id is required")
        ttl = self._default_ttl if ttl_seconds is None else ttl_seconds
        if ttl <= 0:
            raise ValueError("ttl_seconds must be positive")
        entry = SessionEntry(
            session_id=session_id.strip(),
            user_id=user_id.strip(),
            expires_at=time.monotonic() + ttl,
        )
        self._sessions[entry.session_id] = entry
        return entry

    def get_session(self, session_id: str) -> SessionEntry | None:
        if not session_id:
            return None
        entry = self._sessions.get(session_id)
        if entry is None:
            return None
        if entry.expires_at <= time.monotonic():
            del self._sessions[session_id]
            return None
        return entry

    def revoke_session(self, session_id: str) -> bool:
        if not session_id:
            return False
        return self._sessions.pop(session_id, None) is not None


def count_active_sessions(store: SessionStore, ids: list[str]) -> int:
    """Count how many supplied session IDs are currently active."""
    return sum(1 for sid in ids if store.get_session(sid) is not None)
