"""An in-memory session store.

Sessions are stored in their dictionary form, so what you load is always an
independent copy. Optimistic concurrency: a save whose ``expected_seq`` is not the stored
``step_seq`` is refused, so a lost race is detected rather than overwritten.
"""

from __future__ import annotations

import threading
from typing import Any

from orpheus_graph.errors import ConcurrencyError
from orpheus_graph.protocols import Clock
from orpheus_graph.runtime.session import Session


class MemoryStore:
    """Keeps sessions in a dictionary. Safe to share between threads.

    ``retention_s`` (with a ``clock``) drops sessions not updated for that long, which is how
    personal data is kept for a limited time.
    """

    def __init__(self, retention_s: float | None = None, clock: Clock | None = None) -> None:
        if retention_s is not None and clock is None:
            raise ValueError("retention_s needs a clock to measure age against")
        self._data: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._retention_s = retention_s
        self._clock = clock

    def _expired(self, data: dict[str, Any]) -> bool:
        if self._retention_s is None or self._clock is None:
            return False
        updated = data["runtime"].get("updated_at")
        return updated is not None and self._clock.now() - updated > self._retention_s

    def load(self, session_id: str) -> Session | None:
        with self._lock:
            data = self._data.get(session_id)
            if data is not None and self._expired(data):
                del self._data[session_id]
                return None
        return Session.from_dict(data) if data is not None else None

    def save(self, session: Session, expected_seq: int | None = None) -> None:
        with self._lock:
            if expected_seq is not None:
                stored = self._data.get(session.id)
                actual = stored["runtime"]["step_seq"] if stored is not None else 0
                if actual != expected_seq:
                    raise ConcurrencyError(
                        f"session {session.id!r} is at step {actual}, but the save expected "
                        f"step {expected_seq}; another step ran in between")
            self._data[session.id] = session.to_dict()

    def delete(self, session_id: str) -> None:
        with self._lock:
            self._data.pop(session_id, None)

    def purge(self) -> int:
        """Drop every expired session; returns how many were dropped."""
        with self._lock:
            gone = [key for key, data in self._data.items() if self._expired(data)]
            for key in gone:
                del self._data[key]
            return len(gone)

    def __len__(self) -> int:
        return len(self._data)
