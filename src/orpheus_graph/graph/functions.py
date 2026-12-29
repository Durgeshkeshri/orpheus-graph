"""The function registry: graphs refer to code only by name.

Nothing is registered globally. A :class:`FunctionRegistry` is created by the user
and given to the builder, loader or engine, so two graphs in one process never interfere.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from orpheus_graph.errors import FunctionNotFoundError
from orpheus_graph.graph.slot import BUILTIN_NORMALIZERS

F = TypeVar("F", bound=Callable[..., Any])

KINDS = ("normalizer", "validator", "hook", "condition", "resolver")


class FunctionRegistry:
    """Named normalisers, validators, hooks and conditions.

    It starts with the built-in normalisers (``to_int``, ``to_bool`` ...). Register your own
    with the decorators::

        functions = FunctionRegistry()

        @functions.validator("future_date")
        def future_date(value, ctx): ...
    """

    def __init__(self) -> None:
        self._items: dict[str, dict[str, Callable[..., Any]]] = {kind: {} for kind in KINDS}
        self._items["normalizer"].update(BUILTIN_NORMALIZERS)

    def copy(self) -> FunctionRegistry:
        """An independent registry holding the same functions."""
        other = FunctionRegistry.__new__(FunctionRegistry)
        other._items = {kind: dict(items) for kind, items in self._items.items()}
        return other

    # -- registration -----------------------------------------------------------------

    def register(self, kind: str, name: str, function: F) -> F:
        if kind not in self._items:
            raise ValueError(f"unknown function kind {kind!r}; expected one of {KINDS}")
        if name in self._items[kind] and self._items[kind][name] is not function:
            raise ValueError(f"a {kind} named {name!r} is already registered")
        self._items[kind][name] = function
        return function

    def _decorator(self, kind: str, name: str) -> Callable[[F], F]:
        def wrap(function: F) -> F:
            return self.register(kind, name, function)

        return wrap

    def normalizer(self, name: str) -> Callable[[F], F]:
        """Register ``raw -> value``. Raise ``ValueError`` with a sentence if unreadable."""
        return self._decorator("normalizer", name)

    def validator(self, name: str) -> Callable[[F], F]:
        """Register ``(value, ctx) -> error sentence or None``."""
        return self._decorator("validator", name)

    def hook(self, name: str) -> Callable[[F], F]:
        """Register ``(ctx) -> None``. Hooks change state only through their context."""
        return self._decorator("hook", name)

    def condition(self, name: str) -> Callable[[F], F]:
        """Register ``(view) -> bool``. Must be a pure function of the read-only view."""
        return self._decorator("condition", name)

    def resolver(self, name: str) -> Callable[[F], F]:
        return self._decorator("resolver", name)

    # -- lookup -------------------------------------------------------------------------

    def has(self, kind: str, name: str) -> bool:
        return name in self._items.get(kind, {})

    def get(self, kind: str, name: str) -> Callable[..., Any]:
        try:
            return self._items[kind][name]
        except KeyError:
            raise FunctionNotFoundError(kind, name) from None

    def names(self, kind: str) -> list[str]:
        return sorted(self._items[kind])

    def merged(self, other: FunctionRegistry) -> FunctionRegistry:
        """A new registry holding both; ``other`` wins on a clash."""
        combined = FunctionRegistry()
        for kind in KINDS:
            combined._items[kind].update(self._items[kind])
            combined._items[kind].update(other._items[kind])
        return combined
