"""The trace: one record of every decision in a step, and why.

The trace holds no wall-clock measurement, so two runs of the same events produce
identical traces. Sensitive values are redacted before the trace is built.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

REDACTED = "***"


@dataclass
class Trace:
    session_id: str = ""
    step_seq: int = 0
    at: float | None = None
    event: Any = None
    slot_writes: list[tuple[str, Any, str, str]] = field(default_factory=list)
    evaluated: list[tuple[str, bool | None, str]] = field(default_factory=list)
    transitions: list[str] = field(default_factory=list)
    hooks: list[str] = field(default_factory=list)
    actions: list[Any] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    status: str = ""

    def why(self) -> str:
        """The decisive evaluation as one sentence."""
        for what, result, explanation in self.evaluated:
            if result is True:
                return f"{what.replace(':', ' ', 1)}: {explanation}"
        if self.transitions:
            return f"transition {self.transitions[-1]}"
        return f"no transition ({self.status})"

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "step_seq": self.step_seq,
            "at": self.at,
            "event": _describe(self.event),
            "slot_writes": [list(w) for w in self.slot_writes],
            "evaluated": [list(e) for e in self.evaluated],
            "transitions": list(self.transitions),
            "hooks": list(self.hooks),
            "actions": [_describe(a) for a in self.actions],
            "errors": list(self.errors),
            "status": self.status,
        }


def _describe(item: Any) -> Any:
    if item is None:
        return None
    if hasattr(item, "__dataclass_fields__"):
        return {"type": type(item).__name__,
                **{k: _describe(getattr(item, k)) for k in item.__dataclass_fields__}}
    if isinstance(item, dict):
        return {k: _describe(v) for k, v in item.items()}
    if isinstance(item, list | tuple):
        return [_describe(v) for v in item]
    if isinstance(item, str | int | float | bool):
        return item
    return str(item)
