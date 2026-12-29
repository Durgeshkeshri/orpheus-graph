"""Closed sets of choices and small value objects used across the model.

Every closed set is an enum whose members compare equal to their lower-case
text, so ``"skip"`` in YAML and ``Prefilled.SKIP`` in Python are the same value.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class SlotType(StrEnum):
    BOOL = "bool"
    INT = "int"
    FLOAT = "float"
    STR = "str"
    ENUM = "enum"
    DATE = "date"
    TIME = "time"
    DURATION = "duration"
    PHONE = "phone"
    LIST = "list"
    JSON = "json"


class NodeKind(StrEnum):
    ASK = "ask"
    SAY = "say"
    DECIDE = "decide"
    TERMINAL = "terminal"
    RETURN = "return"
    ACTION = "action"  # reserved
    SUBFLOW = "subflow"  # reserved
    WAIT = "wait"  # reserved


RESERVED_KINDS = frozenset({NodeKind.ACTION, NodeKind.SUBFLOW, NodeKind.WAIT})


class Prefilled(StrEnum):
    SKIP = "skip"
    ASK = "ask"


class Correction(StrEnum):
    UPDATE = "update"
    IGNORE = "ignore"
    REWIND = "rewind"  # reserved


class SlotAcceptance(StrEnum):
    DECLARED = "declared"
    NODE_ONLY = "node_only"


class BatchMode(StrEnum):
    ATOMIC = "atomic"
    SEQUENTIAL = "sequential"


class Return(StrEnum):
    NONE = "none"
    CALLER = "caller"


class StepStatus(StrEnum):
    ADVANCED = "advanced"
    WAITING = "waiting"
    REJECTED = "rejected"
    STUCK = "stuck"
    TERMINAL = "terminal"


class Phase(StrEnum):
    ACTIVE = "active"
    ENDED = "ended"
    SUSPENDED = "suspended"  # reserved


class MigrationPolicy(StrEnum):
    PIN = "pin"
    REJECT = "reject"
    MIGRATE = "migrate"  # reserved


class Source(StrEnum):
    """Where a slot value came from."""

    MODEL = "model"
    HOOK = "hook"
    HOST = "host"
    DEFAULT = "default"


def as_tuple(values: Iterable[str] | None) -> tuple[str, ...]:
    """Normalise an optional iterable of strings to a tuple."""
    if values is None:
        return ()
    if isinstance(values, str):
        return (values,)
    return tuple(values)


class _Stay:
    """Sentinel for an interceptor target: re-render the current node, do not move."""

    _instance: _Stay | None = None

    def __new__(cls) -> _Stay:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "orp.STAY"

    def __copy__(self) -> _Stay:
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> _Stay:
        return self


STAY = _Stay()
STAY_TOKEN = "$stay"  # serialised form; node ids never start with "$"


# ---- policies -------------------------------------------------------------------


@dataclass(frozen=True)
class Goto:
    """Route to a node. Used as a retry-exhaustion policy and as an error policy."""

    node: str


@dataclass(frozen=True)
class Proceed:
    """Retry-exhaustion policy: take the node's ``otherwise`` target."""


@dataclass(frozen=True)
class Fail:
    """Retry-exhaustion policy: apply the graph's error policy."""


@dataclass(frozen=True)
class FailFast:
    """Error policy: raise a clear error and leave the session unchanged."""


@dataclass(frozen=True)
class SkipEdge:
    """Error policy: skip an edge whose condition fails; return STUCK for a stuck node."""


ErrorPolicy = FailFast | Goto | SkipEdge
RetryPolicy = Goto | Proceed | Fail


# ---- value objects ----------------------------------------------------------------


@dataclass(frozen=True)
class Scope:
    """Where an interceptor applies."""

    exclude_nodes: tuple[str, ...] = ()
    exclude_tags: tuple[str, ...] = ()
    require_slots: tuple[str, ...] = ()

    def __init__(
        self,
        exclude_nodes: Iterable[str] | None = None,
        exclude_tags: Iterable[str] | None = None,
        require_slots: Iterable[str] | None = None,
    ) -> None:
        object.__setattr__(self, "exclude_nodes", as_tuple(exclude_nodes))
        object.__setattr__(self, "exclude_tags", as_tuple(exclude_tags))
        object.__setattr__(self, "require_slots", as_tuple(require_slots))


@dataclass(frozen=True)
class Revisit:
    """What happens to slots when a node is entered again."""

    clear_slots: tuple[str, ...] = ()

    def __init__(self, clear_slots: Iterable[str] | None = None) -> None:
        object.__setattr__(self, "clear_slots", as_tuple(clear_slots))


class Signal:
    """A named request to the host, sent when a node is entered.

    ``slots`` names the slot values to carry; ``data`` is extra fixed payload.
    """

    __slots__ = ("data", "name", "slots")

    def __init__(self, name: str, slots: Iterable[str] | None = None, **data: Any) -> None:
        self.name = name
        self.slots = as_tuple(slots)
        self.data: Mapping[str, Any] = dict(data)

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, Signal)
            and (self.name, self.slots, self.data) == (other.name, other.slots, other.data)
        )

    def __hash__(self) -> int:
        return hash((self.name, self.slots))

    def __repr__(self) -> str:
        return f"Signal({self.name!r}, slots={list(self.slots)!r}, data={dict(self.data)!r})"


@dataclass(frozen=True)
class NoResponsePolicy:
    """Silence policy. Reserved: the field exists, the behaviour is built later."""

    after_s: float
    prompts: tuple[str, ...] = ()
    then: Goto | None = None


@dataclass(frozen=True)
class Frame:
    """One entry of the return stack: where to come back to after a digression."""

    node: str
    attempts: int = 0
    awaiting_speech: bool = False


HOOK_NAMES: tuple[str, ...] = (
    "on_session_start",
    "before_step",
    "on_external",
    "on_slot_filled",
    "on_slot_rejected",
    "on_retry",
    "on_retries_exhausted",
    "on_interceptor",
    "on_exit",
    "on_transition",
    "on_enter",
    "on_return",
    "on_stuck",
    "on_error",
    "on_terminal",
    "on_session_end",
    "after_step",
)

#: Hooks that observe only and may not write state.
OBSERVE_ONLY_HOOKS = frozenset({"before_step", "on_error", "on_session_end", "after_step"})


@dataclass(frozen=True)
class Hooks:
    """Registered hook names, by hook. Attach to a node or to the whole graph."""

    by_hook: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def __init__(self, **hooks: Iterable[str] | str | None) -> None:
        unknown = sorted(set(hooks) - set(HOOK_NAMES))
        if unknown:
            raise TypeError(f"unknown hook name(s): {', '.join(unknown)}")
        resolved = {name: as_tuple(value) for name, value in hooks.items() if value}
        object.__setattr__(self, "by_hook", resolved)

    def get(self, hook: str) -> tuple[str, ...]:
        return self.by_hook.get(hook, ())

    def __bool__(self) -> bool:
        return bool(self.by_hook)


NodeHooks = Hooks
