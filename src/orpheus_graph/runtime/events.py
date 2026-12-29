"""Events: what the host tells the engine.

Independent of transport. Each is a past-tense fact. Every event may carry an
``event_id``; a repeated id is not processed twice (model retries and redelivery are harmless).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from orpheus_graph.types import Source


class Event:
    """Base class of every event."""

    event_id: str | None = None


@dataclass(frozen=True)
class SlotUpdate(Event):
    """One value was extracted from what the caller said."""

    name: str
    value: Any
    confidence: float | None = None
    source: Source = Source.MODEL
    event_id: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class SlotBatch(Event):
    """Several values from one model turn."""

    updates: tuple[SlotUpdate, ...]
    event_id: str | None = field(default=None, kw_only=True)

    def __init__(self, updates: Iterable[SlotUpdate], *, event_id: str | None = None) -> None:
        object.__setattr__(self, "updates", tuple(updates))
        object.__setattr__(self, "event_id", event_id)

    @classmethod
    def of(cls, values: Mapping[str, Any], *, source: Source = Source.MODEL,
           event_id: str | None = None) -> SlotBatch:
        return cls([SlotUpdate(k, v, source=source) for k, v in values.items()], event_id=event_id)


@dataclass(frozen=True)
class UserTurn(Event):
    """The caller spoke but nothing was extracted."""

    text: str = ""
    event_id: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class SpeechCompleted(Event):
    """The agent finished speaking a node."""

    node: str
    event_id: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class SpeechInterrupted(Event):
    """The agent was cut off while speaking a node."""

    node: str
    event_id: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class NoResponse(Event):
    """The caller was silent for ``elapsed_s`` seconds."""

    elapsed_s: float = 0.0
    event_id: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class TimerFired(Event):
    """A timer the engine asked for has fired. Reserved."""

    id: str
    event_id: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class ExternalEvent(Event):
    """A webhook, CRM result, keypad input or a human's decision."""

    name: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    event_id: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class Resumed(Event):
    """The connection was re-established."""

    event_id: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class Aborted(Event):
    """The caller hung up or the host is stopping."""

    reason: str = "aborted"
    event_id: str | None = field(default=None, kw_only=True)


# ---- plain-dictionary form, for event logs and scenario files -----------------------------

_BY_NAME: dict[str, type[Event]] = {
    cls.__name__: cls
    for cls in (SlotUpdate, SlotBatch, UserTurn, SpeechCompleted, SpeechInterrupted, NoResponse,
                TimerFired, ExternalEvent, Resumed, Aborted)
}


def event_to_dict(event: Event) -> dict[str, Any]:
    """An event as plain data: ``{"type": "SlotUpdate", "name": ..., ...}``."""
    out: dict[str, Any] = {"type": type(event).__name__}
    if isinstance(event, SlotBatch):
        out["updates"] = [event_to_dict(u) for u in event.updates]
        out["event_id"] = event.event_id
    else:
        for name in event.__dataclass_fields__:  # type: ignore[attr-defined]
            value = getattr(event, name)
            if isinstance(value, Source):
                value = value.value
            elif isinstance(value, Mapping):
                value = dict(value)
            out[name] = value
    if out.get("event_id") is None:
        out.pop("event_id", None)
    if out.get("source") == Source.MODEL.value:
        out.pop("source", None)
    if "confidence" in out and out["confidence"] is None:
        del out["confidence"]
    return out


def event_from_dict(data: Mapping[str, Any]) -> Event:
    """The inverse of :func:`event_to_dict`. Raises ``ValueError`` for an unknown type."""
    fields = dict(data)
    kind = fields.pop("type", None)
    if kind not in _BY_NAME:
        raise ValueError(f"unknown event type {kind!r}; expected one of {sorted(_BY_NAME)}")
    if kind == "SlotBatch":
        updates = [event_from_dict(u) for u in fields.pop("updates", [])]
        return SlotBatch([u for u in updates if isinstance(u, SlotUpdate)],
                         event_id=fields.pop("event_id", None))
    if "source" in fields:
        fields["source"] = Source(fields["source"])
    return _BY_NAME[kind](**fields)
