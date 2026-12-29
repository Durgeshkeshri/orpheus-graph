"""The engine: a pure decision function.

``Engine.step(session, event, now)`` returns a :class:`StepResult` holding the new
session. It performs no I/O, never modifies the session it is given, and is all-or-nothing: a
step that raises produces nothing. The step implementation is in ``_step.py``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from orpheus_graph.errors import GraphMismatchError, GraphValidationError, SessionError
from orpheus_graph.graph.condition import references
from orpheus_graph.graph.model import Graph
from orpheus_graph.graph.node import Interceptor
from orpheus_graph.protocols import Clock, Renderer, Resolver
from orpheus_graph.runtime._step import _Step
from orpheus_graph.runtime.events import Event
from orpheus_graph.runtime.result import StepResult
from orpheus_graph.runtime.session import Runtime, Session
from orpheus_graph.runtime.trace import Trace
from orpheus_graph.types import StepStatus


class Engine:
    """Steps sessions through one frozen graph.

    Build it once per graph and share it. ``renderer`` turns nodes into prompts; ``resolvers``
    fill ``{placeholders}``; ``services`` are shared objects hooks and opaque conditions can use;
    ``clock`` lets callers omit ``now``.
    """

    def __init__(
        self,
        graph: Graph,
        *,
        renderer: Renderer,
        resolvers: Resolver | None = None,
        services: Mapping[str, Any] | None = None,
        clock: Clock | None = None,
    ) -> None:
        known = resolvers.keys() if resolvers is not None else set()
        report = graph.validate(resolvers=known)
        if report.errors:
            raise GraphValidationError(report.summary(), report)
        self.graph = graph
        self.renderer = renderer
        self.resolvers = resolvers
        self.services: Mapping[str, Any] = dict(services or {})
        self.clock = clock
        self.interceptors: tuple[Interceptor, ...] = graph.ordered_interceptors()
        self.triggers: dict[str, frozenset[str]] = {
            item.id: frozenset(references(item.when.expr).slots)
            | frozenset(item.scope.require_slots)
            for item in self.interceptors
        }

    # -- public API -----------------------------------------------------------------------

    def start(
        self,
        session_id: str,
        context: Mapping[str, Any] | None = None,
        slots: Mapping[str, Any] | None = None,
        now: float | None = None,
    ) -> StepResult:
        """Create a session and enter the entry node. This is the session's first step."""
        moment = self._now(now)
        session = Session(
            session_id, self.graph.name, self.graph.version, context=dict(context or {}),
            runtime=Runtime(started_at=moment, updated_at=moment),
        )
        return _Step(self, session, None, moment).run_start(dict(slots or {}))

    def step(self, session: Session, event: Event, now: float | None = None) -> StepResult:
        """Apply one event. The given session is never modified."""
        if not isinstance(event, Event):
            raise SessionError(f"step() needs an Event, not {type(event).__name__}")
        moment = self._now(now)
        graph = self.graph
        if (session.graph_name, session.graph_version) != graph.key:
            raise GraphMismatchError(
                f"session {session.id!r} belongs to graph {session.graph_name!r} "
                f"{session.graph_version!r}, but this engine runs {graph.name!r} {graph.version!r}"
            )
        recorded = self._recorded(session, event)
        if recorded is not None:
            return recorded
        if session.ended:
            return self._already_ended(session)
        return _Step(self, session.copy(), event, moment).run()

    def system_preamble(self) -> str:
        """The part of the system prompt that teaches the model the protocol."""
        return self.renderer.system_preamble(self.graph)

    # -- helpers --------------------------------------------------------------------------

    def _now(self, now: float | None) -> float:
        if now is not None:
            return now
        if self.clock is None:
            raise SessionError("pass now=... or give the engine a clock")
        return self.clock.now()

    def _recorded(self, session: Session, event: Event) -> StepResult | None:
        """Return the recorded response for a previously seen event ID."""
        event_id = event.event_id
        if not event_id:
            return None
        for entry in session.runtime.recent_events:
            if entry["id"] == event_id:
                probe = _Step(self, session.copy(), event, session.runtime.updated_at or 0.0)
                prompt = probe.render_current()
                return StepResult(
                    session=session, status=StepStatus(entry["status"]), node=session.node,
                    prompt=prompt, inject=False, tool_response=entry["tool_response"], actions=(),
                    outcome=session.runtime.outcome, end_reason=session.runtime.end_reason,
                    step_seq=session.runtime.step_seq, trace=Trace(
                        session_id=session.id, step_seq=session.runtime.step_seq,
                        event=event, status="duplicate"),
                    duplicate=True,
                )
        return None

    def _already_ended(self, session: Session) -> StepResult:
        """Return a terminal result for an ended session."""
        runtime = session.runtime
        return StepResult(
            session=session, status=StepStatus.TERMINAL, node=runtime.current_node, prompt=None,
            inject=False, tool_response="the session has already ended", actions=(),
            outcome=runtime.outcome, end_reason=runtime.end_reason, step_seq=runtime.step_seq,
            trace=Trace(session_id=session.id, step_seq=runtime.step_seq, status="terminal"),
        )
