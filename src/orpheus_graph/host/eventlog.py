"""The event log: the raw input of a session, for exact replay.

Written by the host, never by the engine. It holds whatever the caller said, so keep it under
the same access and retention rules as the sessions themselves. A trace is the redacted record
of decisions; the event log is the unredacted record of inputs.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from orpheus_graph.errors import LoadError
from orpheus_graph.runtime.events import Event, event_to_dict
from orpheus_graph.runtime.result import StepResult


class EventLog:
    """An append-only JSON Lines file: one ``start`` entry, then one entry per step."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _append(self, entry: Mapping[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, default=str) + "\n")

    @staticmethod
    def _summary(result: StepResult) -> dict[str, Any]:
        trace = result.trace
        return {
            "status": result.status.value,
            "node": result.node,
            "slot_writes": [list(w) for w in trace.slot_writes],
            "transitions": list(trace.transitions),
        }

    def record_start(
        self, result: StepResult, *, graph: tuple[str, str], context: Mapping[str, Any],
        slots: Mapping[str, Any], now: float,
    ) -> None:
        self._append({"kind": "start", "session_id": result.session.id, "graph": list(graph),
                      "context": dict(context), "slots": dict(slots), "now": now,
                      "result": self._summary(result)})

    def record_step(self, event: Event, now: float, result: StepResult) -> None:
        self._append({"kind": "event", "now": now, "event": event_to_dict(event),
                      "result": self._summary(result)})

    def entries(self) -> Iterator[dict[str, Any]]:
        if not self.path.exists():
            raise LoadError(f"event log {str(self.path)!r} does not exist")
        with self.path.open(encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    yield json.loads(line)
                except ValueError as exc:
                    raise LoadError(f"{self.path}:{number} is not valid JSON: {exc}") from exc
