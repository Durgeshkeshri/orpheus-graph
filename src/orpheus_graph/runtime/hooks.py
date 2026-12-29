"""Hooks: where user code runs.

A hook changes state only through its :class:`HookContext`. It cannot move the flow:
routing belongs to edges and interceptors, so the diagram always tells the truth.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from orpheus_graph.errors import HookError
from orpheus_graph.runtime.session import SessionView


class HookContext:
    """What a hook receives. Hook-specific values are attributes (``ctx.slot``, ``ctx.value``).

    Writes go through ``set_slot``, ``clear_slot``, ``scratch`` and ``emit``; each is recorded in
    the trace with the hook's name. Observe-only hooks cannot write.
    """

    def __init__(
        self,
        *,
        hook: str,
        function: str,
        session: SessionView,
        node: Any,
        graph: Any,
        services: Mapping[str, Any],
        scratch: dict[str, Any],
        args: Mapping[str, Any],
        write: Callable[[str, str, Any, float | None], None] | None,
        emit: Callable[[str, Mapping[str, Any]], None] | None,
    ) -> None:
        self.hook = hook
        self.function = function
        self.session = session
        self.node = node
        self.graph = graph
        self.services = services
        self._scratch = scratch
        self._args = dict(args)
        self._write = write
        self._emit = emit

    def __getattr__(self, name: str) -> Any:
        args = self.__dict__.get("_args", {})
        if name in args:
            return args[name]
        raise AttributeError(f"hook {self.hook!r} has no attribute {name!r}; "
                             f"it provides: {', '.join(sorted(args)) or 'nothing'}")

    @property
    def scratch(self) -> dict[str, Any]:
        """Notes owned by user hooks, saved with the session. Observe-only hooks get a copy."""
        return self._scratch

    @property
    def args(self) -> Mapping[str, Any]:
        return MappingProxyType(self._args)

    def _need_write(self) -> Callable[[str, str, Any, float | None], None]:
        if self._write is None:
            raise HookError(f"{self.hook} hooks only observe; they may not write state",
                            hook=self.function)
        return self._write

    def set_slot(self, name: str, value: Any, confidence: float | None = None) -> None:
        self._need_write()(self.function, name, value, confidence)

    def clear_slot(self, name: str) -> None:
        self._need_write()(self.function, name, None, None)

    def emit(self, name: str, payload: Mapping[str, Any] | None = None) -> None:
        if self._emit is None:
            raise HookError(f"{self.hook} hooks only observe; they may not emit actions",
                            hook=self.function)
        self._emit(name, dict(payload or {}))
