"""The session: all state of one conversation, as a value.

``Engine.step`` never modifies the session it is given; it returns a new one. A
session round-trips through ``to_dict`` and ``from_dict`` without loss, because a field lost on
restore changes behaviour after a reconnect.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from orpheus_graph.errors import SessionError
from orpheus_graph.types import Frame, Phase, Source

SCHEMA_VERSION = 1
RECENT_EVENTS = 64


@dataclass(frozen=True)
class SlotRecord:
    """One write to a slot, kept for audits, corrections and the ``direct_only`` rule."""

    value: Any
    confidence: float | None
    source: Source
    node: str | None
    asked: bool
    step: int
    at: float | None

    def to_dict(self) -> dict[str, Any]:
        return {"value": self.value, "confidence": self.confidence, "source": self.source.value,
                "node": self.node, "asked": self.asked, "step": self.step, "at": self.at}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SlotRecord:
        return cls(data["value"], data.get("confidence"), Source(data["source"]), data.get("node"),
                   bool(data["asked"]), data["step"], data.get("at"))


@dataclass
class Runtime:
    """Everything the engine needs to continue. Written only by the engine."""

    phase: Phase = Phase.ACTIVE
    current_node: str | None = None
    previous_node: str | None = None
    path: list[tuple[str, int]] = field(default_factory=list)
    visits: dict[str, int] = field(default_factory=dict)
    attempts: int = 0
    node_entered_at: float | None = None
    awaiting_speech: bool = False
    interceptors_fired: dict[str, int] = field(default_factory=dict)
    return_stack: list[Frame] = field(default_factory=list)
    step_seq: int = 0
    recent_events: list[dict[str, Any]] = field(default_factory=list)
    resume_count: int = 0
    end_reason: str | None = None
    end_reason_pos: int | None = None   # index in ``path`` of the node left when the reason was set
    outcome: str | None = None
    started_at: float | None = None
    updated_at: float | None = None

    def copy(self) -> Runtime:
        return Runtime(
            self.phase, self.current_node, self.previous_node, list(self.path),
            dict(self.visits), self.attempts, self.node_entered_at, self.awaiting_speech,
            dict(self.interceptors_fired), list(self.return_stack), self.step_seq,
            [dict(e) for e in self.recent_events], self.resume_count, self.end_reason,
            self.end_reason_pos, self.outcome, self.started_at, self.updated_at,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase.value,
            "current_node": self.current_node,
            "previous_node": self.previous_node,
            "path": [list(entry) for entry in self.path],
            "visits": dict(self.visits),
            "attempts": self.attempts,
            "node_entered_at": self.node_entered_at,
            "awaiting_speech": self.awaiting_speech,
            "interceptors_fired": dict(self.interceptors_fired),
            "return_stack": [
                {"node": f.node, "attempts": f.attempts, "awaiting_speech": f.awaiting_speech}
                for f in self.return_stack
            ],
            "step_seq": self.step_seq,
            "recent_events": [dict(e) for e in self.recent_events],
            "resume_count": self.resume_count,
            "end_reason": self.end_reason,
            "end_reason_pos": self.end_reason_pos,
            "outcome": self.outcome,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Runtime:
        return cls(
            Phase(data["phase"]), data.get("current_node"), data.get("previous_node"),
            [(str(n), int(s)) for n, s in data.get("path", [])], dict(data.get("visits", {})),
            data.get("attempts", 0), data.get("node_entered_at"),
            bool(data.get("awaiting_speech", False)), dict(data.get("interceptors_fired", {})),
            [Frame(f["node"], f.get("attempts", 0), bool(f.get("awaiting_speech", False)))
             for f in data.get("return_stack", [])],
            data.get("step_seq", 0), [dict(e) for e in data.get("recent_events", [])],
            data.get("resume_count", 0), data.get("end_reason"), data.get("end_reason_pos"),
            data.get("outcome"),
            data.get("started_at"), data.get("updated_at"),
        )


@dataclass
class Session:
    """One conversation's state. Treat it as a value: ``step`` returns a new one."""

    id: str
    graph_name: str
    graph_version: str
    schema_version: int = SCHEMA_VERSION
    locale: str | None = None
    context: dict[str, Any] = field(default_factory=dict)
    slots: dict[str, Any] = field(default_factory=dict)
    history: dict[str, list[SlotRecord]] = field(default_factory=dict)
    runtime: Runtime = field(default_factory=Runtime)
    scratch: dict[str, Any] = field(default_factory=dict)

    def copy(self) -> Session:
        return Session(
            self.id, self.graph_name, self.graph_version, self.schema_version, self.locale,
            copy.deepcopy(self.context), copy.deepcopy(self.slots),
            {name: list(records) for name, records in self.history.items()},
            self.runtime.copy(), copy.deepcopy(self.scratch),
        )

    @property
    def node(self) -> str | None:
        return self.runtime.current_node

    @property
    def ended(self) -> bool:
        return self.runtime.phase is Phase.ENDED

    def view(self, services: Mapping[str, Any] | None = None) -> SessionView:
        return SessionView(self, services or {})

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "graph_name": self.graph_name,
            "graph_version": self.graph_version,
            "schema_version": self.schema_version,
            "locale": self.locale,
            "context": copy.deepcopy(self.context),
            "slots": copy.deepcopy(self.slots),
            "history": {n: [r.to_dict() for r in recs] for n, recs in self.history.items()},
            "runtime": self.runtime.to_dict(),
            "scratch": copy.deepcopy(self.scratch),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Session:
        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            raise SessionError(f"cannot read a session with schema_version {version!r}; "
                               f"this library reads {SCHEMA_VERSION}")
        return cls(
            data["id"], data["graph_name"], data["graph_version"], version, data.get("locale"),
            copy.deepcopy(dict(data.get("context", {}))),
            copy.deepcopy(dict(data.get("slots", {}))),
            {n: [SlotRecord.from_dict(r) for r in recs]
             for n, recs in data.get("history", {}).items()},
            Runtime.from_dict(data["runtime"]), copy.deepcopy(dict(data.get("scratch", {}))),
        )


class SessionView:
    """A read-only window onto a session, given to resolvers and opaque conditions."""

    __slots__ = ("_services", "_session")

    def __init__(self, session: Session, services: Mapping[str, Any]) -> None:
        self._session = session
        self._services = services

    @property
    def id(self) -> str:
        return self._session.id

    @property
    def slots(self) -> Mapping[str, Any]:
        return MappingProxyType(self._session.slots)

    @property
    def context(self) -> Mapping[str, Any]:
        return MappingProxyType(self._session.context)

    @property
    def services(self) -> Mapping[str, Any]:
        return self._services

    @property
    def locale(self) -> str | None:
        return self._session.locale

    @property
    def node(self) -> str | None:
        return self._session.runtime.current_node

    @property
    def previous_node(self) -> str | None:
        return self._session.runtime.previous_node

    @property
    def attempts(self) -> int:
        return self._session.runtime.attempts

    def visits(self, node: str) -> int:
        return self._session.runtime.visits.get(node, 0)

    def slot(self, name: str) -> Any:
        return self._session.slots.get(name)
