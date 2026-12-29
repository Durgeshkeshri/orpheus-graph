"""Results returned by the engine.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from orpheus_graph.runtime.session import Session
from orpheus_graph.runtime.trace import Trace
from orpheus_graph.types import StepStatus

if TYPE_CHECKING:
    from orpheus_graph.runtime.actions import Action


@dataclass(frozen=True)
class PromptPayload:
    """A rendered prompt. ``str(payload)`` is the text to give the model."""

    text: str
    segments: tuple[str, ...] = ()
    node: str | None = None
    size_estimate: int = 0

    def __str__(self) -> str:
        return self.text


@dataclass(frozen=True)
class StepResult:
    """The outcome of one ``Engine.step`` or ``Engine.start`` call."""

    session: Session
    status: StepStatus
    node: str | None
    prompt: PromptPayload | None
    inject: bool
    tool_response: str
    actions: Sequence[Action] = ()
    outcome: str | None = None
    end_reason: str | None = None
    step_seq: int = 0
    trace: Trace = field(default_factory=lambda: Trace())
    duplicate: bool = False
