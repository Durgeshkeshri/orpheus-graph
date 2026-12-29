"""Actions: what the engine asks the host to do, returned as data in order.

The engine carries out none of them.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from orpheus_graph.runtime.result import PromptPayload


class Action:
    """Base class of every action."""


@dataclass(frozen=True)
class Speak(Action):
    """Inject the rendered prompt."""

    prompt: PromptPayload


@dataclass(frozen=True)
class Emit(Action):
    """A user-defined signal, such as "transfer to a colleague"."""

    name: str
    payload: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SetTimer(Action):
    id: str
    delay_s: float


@dataclass(frozen=True)
class ClearTimer(Action):
    id: str


@dataclass(frozen=True)
class Persist(Action):
    """A good moment to save the session."""


@dataclass(frozen=True)
class End(Action):
    """End the session (hang up). Always last."""

    outcome: str | None
    reason: str | None
