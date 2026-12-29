"""Resolvers: personalisation. ``{name}`` in content is looked up here.

This module implements the ``Resolver`` contract. The engine has no built-in
placeholders: everything a prompt can say comes from a registry the user fills.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from orpheus_graph.errors import PlaceholderError
from orpheus_graph.graph.content import placeholders
from orpheus_graph.graph.model import Graph
from orpheus_graph.runtime.session import SessionView


class ResolverRegistry:
    """Maps placeholder names to values.

    ::

        resolvers = ResolverRegistry()
        resolvers.context("name")                          # {name} from session.context
        resolvers.slot("date")                             # {date} from a slot
        resolvers.function("menu_note", build_menu_note)   # {menu_note} from a function
        resolvers.table("hours", lookup, key="branch")     # {hours.open}, {hours.close}
    """

    def __init__(self) -> None:
        self._sources: dict[str, Callable[[str, SessionView], Any]] = {}

    @classmethod
    def infer(cls, graph: Graph) -> ResolverRegistry:
        """The obvious registry for ``graph``: ``{x}`` is slot ``x`` if there is one, else
        context key ``x``. Still strict: a missing value raises when the prompt is built.

        ``{hours.open}``-style placeholders (tables) and functions need an explicit registry.
        """
        texts = [text for content in graph.contents.values() for text in content.texts()]
        texts.extend(directive.text for directive in graph.directives)
        registry = cls()
        for key in sorted({key.split(".")[0] for text in texts for key in placeholders(text)}):
            registry.slot(key) if key in graph.slots else registry.context(key)
        return registry

    def _add(self, name: str, source: Callable[[str, SessionView], Any]) -> ResolverRegistry:
        if name in self._sources:
            raise ValueError(f"a resolver named {name!r} is already registered")
        self._sources[name] = source
        return self

    def context(self, name: str, key: str | None = None) -> ResolverRegistry:
        """``{name}`` is ``session.context[key]`` (``key`` defaults to ``name``)."""
        lookup = key or name

        def read(_: str, view: SessionView) -> Any:
            if lookup not in view.context:
                raise PlaceholderError(f"{{{name}}} needs context key {lookup!r}, which the "
                                       "host did not supply")
            return view.context[lookup]

        return self._add(name, read)

    def slot(self, name: str, slot: str | None = None) -> ResolverRegistry:
        """``{name}`` is the current value of a slot."""
        lookup = slot or name

        def read(_: str, view: SessionView) -> Any:
            value = view.slot(lookup)
            if value is None:
                raise PlaceholderError(f"{{{name}}} needs slot {lookup!r}, which is empty",
                                       slot=lookup)
            return value

        return self._add(name, read)

    def function(self, name: str, function: Callable[[SessionView], Any]) -> ResolverRegistry:
        """``{name}`` is ``function(view)``."""
        return self._add(name, lambda _key, view: function(view))

    def table(
        self,
        name: str,
        lookup: Mapping[Any, Mapping[str, Any]] | Callable[[Any], Mapping[str, Any]],
        *,
        key: str,
    ) -> ResolverRegistry:
        """``{name.field}`` is ``lookup[context[key]][field]``."""

        def read(placeholder: str, view: SessionView) -> Any:
            _, _, field = placeholder.partition(".")
            if not field:
                raise PlaceholderError(f"{{{placeholder}}} must name a field, e.g. {{{name}.x}}")
            if key not in view.context:
                raise PlaceholderError(f"{{{placeholder}}} needs context key {key!r}")
            row = lookup(view.context[key]) if callable(lookup) else lookup.get(view.context[key])
            if row is None or field not in row:
                raise PlaceholderError(f"{{{placeholder}}} has no value for "
                                       f"{key}={view.context[key]!r}")
            return row[field]

        return self._add(name, read)

    def keys(self) -> set[str]:
        return set(self._sources)

    def resolve(self, key: str, session: SessionView) -> str:
        source = self._sources.get(key) or self._sources.get(key.split(".")[0])
        if source is None:
            raise PlaceholderError(f"no resolver for placeholder {{{key}}}")
        return str(source(key, session))
