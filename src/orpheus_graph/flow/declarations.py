"""The pieces you write inside a ``class MyFlow(Flow)`` body.

Each is an ordinary Python object. The ``Flow`` metaclass gives it the attribute name it
is assigned to, so there are no string ids to repeat or misspell, and slots and constants can be
used straight in conditions: ``party_size > max_party``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, TypeVar

from orpheus_graph.graph.condition import Condition, ConstantRef, SlotRef
from orpheus_graph.types import STAY, Return, _Stay

F = TypeVar("F", bound=Callable[..., Any])

# ---- slots and constants: usable directly in conditions ------------------------------------


class _Named:
    """Mixin: the name arrives when the object is assigned inside a class body."""

    __slots__ = ()

    def _bind(self, name: str) -> None:
        raise NotImplementedError


class SlotDeclaration(SlotRef, _Named):
    """A slot. ``party_size = Int(min=1, max=40)`` declares it and is also its condition operand."""

    __slots__ = ("kind", "options", "args")
    _kind = ""

    def __init__(self, *args: Any, **options: Any) -> None:
        super().__init__("")
        self.kind = self._kind
        self.args = args
        self.options = options

    def _bind(self, name: str) -> None:
        if not self.key:                      # first name wins: ``entry = x`` is an alias
            self.key = name

    def __hash__(self) -> int:
        return id(self)


def _slot_kind(kind: str) -> type[SlotDeclaration]:
    return type(kind.capitalize(), (SlotDeclaration,), {"__slots__": (), "_kind": kind,
                                                        "__doc__": f"A ``{kind}`` slot."})


Bool = _slot_kind("bool")
Int = _slot_kind("int")
Float = _slot_kind("float")
Str = _slot_kind("str")
Date = _slot_kind("date")
Time = _slot_kind("time")
Duration = _slot_kind("duration")
Phone = _slot_kind("phone")


class Choice(SlotDeclaration):
    """A slot that is one of a fixed list: ``severity = Choice(["low", "high"])``."""

    __slots__ = ()
    _kind = "enum"


class Constant(ConstantRef, _Named):
    """A named value shared by conditions: ``max_party = Constant(8)``."""

    __slots__ = ("value",)

    def __init__(self, value: Any) -> None:
        super().__init__("")
        self.value = value

    def _bind(self, name: str) -> None:
        if not self.key:
            self.key = name

    def __hash__(self) -> int:
        return id(self)


# ---- steps ---------------------------------------------------------------------------------

class Step(_Named):
    """One node of the flow. Wire it with ``go``/``>>`` after all steps are declared."""

    kind = ""

    def __init__(self, text: str | None = None, **options: Any) -> None:
        self.id = ""
        self.text = text
        self.options = options
        self.routes: list[tuple[Step | str, Condition | None, dict[str, Any]]] = []
        self.fallback: Step | str | None = None

    def _bind(self, name: str) -> None:
        if not self.id:
            self.id = name

    def go(
        self,
        target: Step | str,
        when: Condition | None = None,
        *,
        priority: int = 0,
        label: str | None = None,
        end_reason: str | None = None,
        direct_only: bool = False,
    ) -> Step:
        """Add an edge to ``target``, taken when ``when`` is true (always, if omitted)."""
        self.routes.append((target, when, {"priority": priority, "label": label,
                                           "end_reason": end_reason, "direct_only": direct_only}))
        return self

    def otherwise(self, target: Step | str) -> Step:
        """Where to go when no edge matches."""
        self.fallback = target
        return self

    def __rshift__(self, target: Step) -> Step:
        """``a >> b`` is ``a.go(b)``, and returns ``b`` so ``a >> b >> c`` reads as a path."""
        self.go(target)
        return target

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.id or '(unnamed)'}>"


def _names(items: Iterable[SlotDeclaration | str]) -> tuple[str, ...]:
    return tuple(item.key if isinstance(item, SlotDeclaration) else item for item in items)


class Ask(Step):
    """Ask something and wait until its slot(s) are filled.

    ``retries`` is how many times to re-ask; ``retry_text`` is what to say then; ``exhausted``
    is what to do when they run out (``orp.Goto(...)``, ``orp.Proceed()`` or ``orp.Fail()``).
    """

    kind = "ask"

    def __init__(
        self,
        text: str | None = None,
        *,
        slot: SlotDeclaration | str | None = None,
        slots: Iterable[SlotDeclaration | str] = (),
        optional: Iterable[SlotDeclaration | str] = (),
        retries: int | None = None,
        retry_text: str | None = None,
        exhausted: Any = None,
        **options: Any,
    ) -> None:
        super().__init__(text, **options)
        self.slot_items = ([slot] if slot is not None else []) + list(slots)
        self.optional_items = list(optional)
        self.retries = retries
        self.retry_text = retry_text
        self.exhausted = exhausted

    def builder_options(self) -> dict[str, Any]:
        out: dict[str, Any] = {"slots": _names(self.slot_items)}
        if self.optional_items:
            out["optional_slots"] = _names(self.optional_items)
        if self.retries is not None:
            out["max_retries"] = self.retries
        if self.retry_text is not None:
            out["retry_speech"] = self.retry_text
        if self.exhausted is not None:
            out["retries_exhausted"] = self.exhausted
        return out


class Say(Step):
    """Say something, then move on. With ``wait=True`` the words must be heard first."""

    kind = "say"

    def __init__(self, text: str, *, wait: bool = False, **options: Any) -> None:
        super().__init__(text, **options)
        self.wait = wait

    def builder_options(self) -> dict[str, Any]:
        return {"wait_for_speech": self.wait} if self.wait else {}


class Decide(Step):
    """Select the next node using conditional edges."""

    kind = "decide"

    def __init__(self, **options: Any) -> None:
        super().__init__(None, **options)

    def builder_options(self) -> dict[str, Any]:
        return {}


class Finish(Step):
    """End the call. ``reason`` becomes the end reason if none was set earlier."""

    kind = "terminal"

    def __init__(self, reason: str | None = None, **options: Any) -> None:
        super().__init__(None, **options)
        self.reason = reason

    def builder_options(self) -> dict[str, Any]:
        return {"end_reason": self.reason} if self.reason else {}


class GoBack(Step):
    """Return to where an interruption left off."""

    kind = "return"

    def __init__(self, **options: Any) -> None:
        super().__init__(None, **options)

    def builder_options(self) -> dict[str, Any]:
        return {}


# ---- global rules and hooks -----------------------------------------------------------------


class Interrupt(_Named):
    """A rule that can fire at any step, once a slot it reads has been written.

    ``to`` is a step, or ``orp.STAY`` to handle it in place. ``resume=True`` comes back to the
    interrupted step afterwards. ``needs`` lists slots that must already be filled.
    """

    def __init__(
        self,
        when: Condition,
        to: Step | str | _Stay,
        *,
        resume: bool = False,
        needs: Iterable[SlotDeclaration | str] = (),
        skip_tags: Iterable[str] = (),
        skip_steps: Iterable[Step | str] = (),
        priority: int = 0,
        once: bool = False,
        depth: int = 1,
        end_reason: str | None = None,
    ) -> None:
        self.id = ""
        self.when = when
        self.to = to
        self.return_to = Return.CALLER if resume else Return.NONE
        self.needs = tuple(needs)
        self.skip_tags = tuple(skip_tags)
        self.skip_steps = tuple(skip_steps)
        self.priority = priority
        self.once = once
        self.depth = depth
        self.end_reason = end_reason

    def _bind(self, name: str) -> None:
        if not self.id:
            self.id = name


def hook(name: str) -> Callable[[F], F]:
    """Mark a function in a flow body as a graph-level hook: ``@hook("on_retry")``.

    The function receives a ``HookContext`` and is registered under its own name. Put
    ``@staticmethod`` under it (as the examples do) so linters accept ``ctx`` as the argument.
    """

    def mark(function: F) -> F:
        function.__orpheus_hook__ = name  # type: ignore[attr-defined]
        return function

    return mark


__all__ = [
    "Ask", "Bool", "Choice", "Constant", "Date", "Decide", "Duration", "Finish", "Float", "GoBack",
    "Int", "Interrupt", "Phone", "STAY", "Say", "SlotDeclaration", "Step", "Str", "Time", "hook",
]
