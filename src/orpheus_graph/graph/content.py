"""Content: what the model is given at a node, kept apart from the flow's logic.

A node's content is inline or in a :class:`ContentRegistry`, never both. The
registry also holds fragments (``{@name}``, reusable text) and directives (text attached to
every rendered node, optionally under a condition). Placeholders such as ``{name}`` are
filled later by resolvers; ``{{`` and ``}}`` write literal braces.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from orpheus_graph.graph.condition import Condition

_TOKEN = re.compile(r"\{\{|\}\}|\{@([A-Za-z_][A-Za-z0-9_]*)\}|\{([A-Za-z_][A-Za-z0-9_.]*)\}")


@dataclass(frozen=True)
class Content:
    """The separate fields the model is given at a node.

    ``speech`` is said, ``protocol`` is obeyed and never said. ``tool_rule`` is normally left
    out: the renderer writes it from the node's slot declarations.
    """

    speech: str | None = None
    protocol: str | None = None
    tool_rule: str | None = None
    retry_speech: str | None = None
    resume_speech: str | None = None

    def texts(self) -> list[str]:
        return [t for t in (self.speech, self.protocol, self.tool_rule, self.retry_speech,
                            self.resume_speech) if t]

    def is_empty(self) -> bool:
        return not self.texts()

    def map_text(self, function: Callable[[str], str]) -> Content:
        return Content(**{
            name: (function(value) if value else value)
            for name, value in self.__dict__.items()
        })


@dataclass(frozen=True)
class Directive:
    """Text attached to every rendered node, optionally only while ``when`` is true."""

    name: str
    text: str
    when: Condition | None = None


# ---- text helpers -------------------------------------------------------------------


def placeholders(text: str) -> set[str]:
    """Names of the ``{placeholders}`` in ``text`` (not fragments, not escaped braces)."""
    return {m.group(2) for m in _TOKEN.finditer(text) if m.group(2)}


def fragment_refs(text: str) -> set[str]:
    """Names of the ``{@fragments}`` used in ``text``."""
    return {m.group(1) for m in _TOKEN.finditer(text) if m.group(1)}


def expand_fragments(text: str, fragments: Mapping[str, str], _stack: tuple[str, ...] = ()) -> str:
    """Replace ``{@name}`` by the fragment's text, recursively.

    Raises ``KeyError`` for an unknown fragment and ``ValueError`` for a fragment cycle.
    Escaped braces are left as written.
    """

    def replace_one(match: re.Match[str]) -> str:
        name = match.group(1)
        if name is None:
            return match.group(0)
        if name in _stack:
            raise ValueError("fragment cycle: " + " -> ".join((*_stack, name)))
        if name not in fragments:
            raise KeyError(name)
        return expand_fragments(fragments[name], fragments, (*_stack, name))

    return _TOKEN.sub(replace_one, text)


def fill(text: str, lookup: Callable[[str], str]) -> str:
    """Fill ``{placeholders}`` through ``lookup`` and turn ``{{``/``}}`` into literal braces."""

    def replace_one(match: re.Match[str]) -> str:
        token = match.group(0)
        if token == "{{":
            return "{"
        if token == "}}":
            return "}"
        if match.group(2):
            return lookup(match.group(2))
        return token

    return _TOKEN.sub(replace_one, text)


class ContentRegistry:
    """Wording kept apart from the graph, keyed by node id."""

    def __init__(self) -> None:
        self.fragments: dict[str, str] = {}
        self.nodes: dict[str, Content] = {}
        self.directives: list[Directive] = []

    def fragment(self, name: str, text: str) -> ContentRegistry:
        if name in self.fragments:
            raise ValueError(f"fragment {name!r} is already defined")
        self.fragments[name] = text
        return self

    def node(
        self,
        node_id: str,
        speech: str | None = None,
        protocol: str | None = None,
        tool_rule: str | None = None,
        retry_speech: str | None = None,
        resume_speech: str | None = None,
    ) -> ContentRegistry:
        if node_id in self.nodes:
            raise ValueError(f"content for node {node_id!r} is already defined")
        self.nodes[node_id] = Content(speech, protocol, tool_rule, retry_speech, resume_speech)
        return self

    def directive(self, name: str, text: str, when: Condition | None = None) -> ContentRegistry:
        if any(d.name == name for d in self.directives):
            raise ValueError(f"directive {name!r} is already defined")
        self.directives.append(Directive(name, text, when))
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "fragments": dict(self.fragments),
            "nodes": {k: {n: v for n, v in c.__dict__.items() if v} for k, c in self.nodes.items()},
            "directives": [
                {"name": d.name, "text": d.text, **({"when": d.when.expr} if d.when else {})}
                for d in self.directives
            ],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ContentRegistry:
        registry = cls()
        for name, text in data.get("fragments", {}).items():
            registry.fragment(name, text)
        for node_id, fields in data.get("nodes", {}).items():
            registry.node(node_id, **fields)
        for item in data.get("directives", []):
            when = Condition(item["when"]) if "when" in item else None
            registry.directive(item["name"], item["text"], when)
        return registry


def with_expanded_fragments(content: Content, fragments: Mapping[str, str]) -> Content:
    """Expand fragments in every field; leave a field as written when expansion fails."""

    def safe(text: str) -> str:
        try:
            return expand_fragments(text, fragments)
        except (KeyError, ValueError):
            return text

    return replace(content).map_text(safe)
