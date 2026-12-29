"""``Dialogue``: one live conversation, without threading the session by hand.

The engine is a pure function, so every call takes the session and returns a new
one. That is right for stores and tests, but tiresome for a host that holds one call in memory.
A ``Dialogue`` keeps the latest session for you and names the common events::

    dialogue = Dialogue(graph, "call-1", context={"name": "Asha"})
    send_to_llm(dialogue.prompt)
    result = dialogue.fill(party_size=6)       # the model called the slot tool
    reply_to_tool_call(result.tool_response)

It adds no behavior: each method builds one event, calls ``Engine.step`` and keeps the result.
If a step raises, the dialogue is unchanged (steps are all-or-nothing).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from orpheus_graph.errors import SessionError
from orpheus_graph.graph.model import Graph
from orpheus_graph.host.clock import SystemClock
from orpheus_graph.protocols import Clock, Renderer, Resolver
from orpheus_graph.renderers.xml import XmlRenderer
from orpheus_graph.resolvers import ResolverRegistry
from orpheus_graph.runtime.engine import Engine
from orpheus_graph.runtime.events import (
    Aborted,
    Event,
    NoResponse,
    SlotBatch,
    SlotUpdate,
    SpeechCompleted,
    SpeechInterrupted,
    UserTurn,
)
from orpheus_graph.runtime.result import PromptPayload, StepResult
from orpheus_graph.runtime.session import Session
from orpheus_graph.types import StepStatus


class Dialogue:
    """A conversation that remembers its own session."""

    def __init__(
        self,
        graph: Graph,
        session_id: str,
        *,
        context: Mapping[str, Any] | None = None,
        slots: Mapping[str, Any] | None = None,
        renderer: Renderer | None = None,
        resolvers: Resolver | None = None,
        services: Mapping[str, Any] | None = None,
        clock: Clock | None = None,
        session: Session | None = None,
    ) -> None:
        """Start a conversation, or continue ``session`` when one is given.

        The defaults are ``XmlRenderer``, ``ResolverRegistry.infer(graph)`` and the system clock.
        """
        self.engine = Engine(
            graph,
            renderer=renderer or XmlRenderer(),
            resolvers=resolvers if resolvers is not None else ResolverRegistry.infer(graph),
            services=services,
            clock=clock or SystemClock(),
        )
        if session is None:
            self.result: StepResult = self.engine.start(session_id, context, slots)
        else:
            if session.id != session_id:
                raise SessionError(f"session {session.id!r} is not conversation {session_id!r}")
            status = StepStatus.TERMINAL if session.ended else StepStatus.WAITING
            self.result = StepResult(session, status, session.node, None, False, "")

    @classmethod
    def resume(cls, graph: Graph, session: Session, **kwargs: Any) -> Dialogue:
        """Continue a saved session. Send ``Resumed`` yourself if the model reconnected."""
        return cls(graph, session.id, session=session, **kwargs)

    # -- what is happening ----------------------------------------------------------------

    @property
    def session(self) -> Session:
        return self.result.session

    @property
    def node(self) -> str | None:
        return self.session.node

    @property
    def slots(self) -> dict[str, Any]:
        return dict(self.session.slots)

    @property
    def prompt(self) -> PromptPayload | None:
        """The latest prompt the model should see."""
        return self.result.prompt

    @property
    def ended(self) -> bool:
        return self.session.ended

    @property
    def outcome(self) -> str | None:
        return self.session.runtime.outcome

    @property
    def end_reason(self) -> str | None:
        return self.session.runtime.end_reason

    # -- what the host tells it -----------------------------------------------------------

    def send(self, event: Event) -> StepResult:
        """Apply any event."""
        self.result = self.engine.step(self.session, event)
        return self.result

    def fill(self, **values: Any) -> StepResult:
        """The model extracted values: ``dialogue.fill(party_size=6, date="2026-12-24")``."""
        if len(values) == 1:
            ((name, value),) = values.items()
            return self.send(SlotUpdate(name, value))
        return self.send(SlotBatch.of(values))

    def hear(self, text: str = "") -> StepResult:
        """The caller spoke but nothing was extracted."""
        return self.send(UserTurn(text))

    def spoke(self, node: str | None = None) -> StepResult:
        """The agent finished speaking (``node`` defaults to the current node)."""
        return self.send(SpeechCompleted(self._node(node)))

    def interrupted(self, node: str | None = None) -> StepResult:
        """The caller cut the agent off."""
        return self.send(SpeechInterrupted(self._node(node)))

    def silence(self, seconds: float = 0.0) -> StepResult:
        """The caller said nothing for ``seconds``."""
        return self.send(NoResponse(seconds))

    def abort(self, reason: str = "aborted") -> StepResult:
        """End the session now, for example when the caller hangs up."""
        return self.send(Aborted(reason))

    def _node(self, node: str | None) -> str:
        current = node or self.node
        if current is None:
            raise SessionError("this conversation has no current node")
        return current

