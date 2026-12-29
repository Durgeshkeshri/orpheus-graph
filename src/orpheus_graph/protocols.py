"""Extension contracts: six small interfaces. Together they are the customisation story.

Interfaces only (plus the plain data they exchange). The engine calls the
``Renderer`` and the ``Resolver``; the host (or the ``Runner``) calls the rest.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from orpheus_graph.types import NodeKind

if TYPE_CHECKING:
    from orpheus_graph.graph.model import Graph
    from orpheus_graph.runtime.actions import Action
    from orpheus_graph.runtime.result import PromptPayload
    from orpheus_graph.runtime.session import Session, SessionView
    from orpheus_graph.runtime.trace import Trace


@dataclass(frozen=True)
class SlotSpec:
    """A slot as the model needs to know it at one node."""

    name: str
    type: str
    description: str
    choices: tuple[str, ...]
    required: bool
    filled: bool
    sensitive: bool = False


@dataclass(frozen=True)
class ResolvedNode:
    """A node ready to render: fragments expanded, placeholders filled, directives chosen."""

    id: str
    kind: NodeKind
    speech: str | None
    protocol: str | None
    tool_rule: str | None
    slots: tuple[SlotSpec, ...]
    directives: tuple[str, ...]
    is_retry: bool = False
    is_resume: bool = False


@runtime_checkable
class Renderer(Protocol):
    """Turns nodes into what the model sees. Must be pure."""

    def system_preamble(self, graph: Graph) -> str:
        """Teach the model the protocol. Matches the renderer's own format."""
        ...

    def render(
        self, nodes: Sequence[ResolvedNode], session: SessionView, graph: Graph
    ) -> PromptPayload:
        """One entry per node passed through in the step, ending with the current node."""
        ...

    def render_resume(
        self, node: ResolvedNode, known: Mapping[str, Any], session: SessionView, graph: Graph
    ) -> PromptPayload:
        """What the model needs after a reconnect: what is known, and the current node."""
        ...


@runtime_checkable
class Resolver(Protocol):
    """Fills ``{placeholders}`` in content. Must be pure."""

    def resolve(self, key: str, session: SessionView) -> str: ...

    def keys(self) -> set[str]: ...


@runtime_checkable
class SessionStore(Protocol):
    def load(self, session_id: str) -> Session | None: ...

    def save(self, session: Session, expected_seq: int | None = None) -> None:
        """Save. Raises ``ConcurrencyError`` when the stored ``step_seq`` is not expected."""
        ...

    def delete(self, session_id: str) -> None: ...


@runtime_checkable
class ActionHandler(Protocol):
    def handle(self, action: Action, session: Session) -> None: ...


@runtime_checkable
class Telemetry(Protocol):
    def on_trace(self, trace: Trace, elapsed_us: float) -> None: ...


@runtime_checkable
class Clock(Protocol):
    def now(self) -> float: ...
