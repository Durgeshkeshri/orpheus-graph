"""The frozen graph.

A :class:`Graph` is produced by ``GraphBuilder.freeze()`` and never changes. One
frozen graph is shared by every concurrent session.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from orpheus_graph.graph.content import Content, Directive, with_expanded_fragments
from orpheus_graph.graph.functions import FunctionRegistry
from orpheus_graph.graph.node import Interceptor, Node
from orpheus_graph.graph.outcome import OutcomeMap
from orpheus_graph.graph.slot import Slot
from orpheus_graph.types import (
    BatchMode,
    ErrorPolicy,
    FailFast,
    Hooks,
    SlotAcceptance,
)

if TYPE_CHECKING:
    from orpheus_graph.validation.report import Report


@dataclass(frozen=True)
class Graph:
    """An immutable conversation graph."""

    name: str
    version: str
    entry: str
    nodes: Mapping[str, Node]
    slots: Mapping[str, Slot]
    interceptors: tuple[Interceptor, ...] = ()
    constants: Mapping[str, Any] = field(default_factory=dict)
    outcomes: OutcomeMap | None = None
    registry_content: Mapping[str, Content] = field(default_factory=dict)
    fragments: Mapping[str, str] = field(default_factory=dict)
    directives: tuple[Directive, ...] = ()
    hooks: Hooks = field(default_factory=Hooks)
    slot_acceptance: SlotAcceptance = SlotAcceptance.DECLARED
    batch_mode: BatchMode = BatchMode.ATOMIC
    error_policy: ErrorPolicy = field(default_factory=FailFast)
    max_hops: int = 25
    max_path_length: int = 500
    max_slot_history: int = 50
    sensitive_context: tuple[str, ...] = ()
    meta: Mapping[str, Any] = field(default_factory=dict, compare=False)
    functions: FunctionRegistry = field(default_factory=FunctionRegistry, compare=False, repr=False)
    contents: Mapping[str, Content] = field(
        init=False, default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        for name in ("nodes", "slots", "constants", "registry_content", "fragments", "meta"):
            object.__setattr__(self, name, MappingProxyType(dict(getattr(self, name))))
        object.__setattr__(self, "interceptors", tuple(self.interceptors))
        object.__setattr__(self, "directives", tuple(self.directives))
        effective: dict[str, Content] = {}
        for node_id, node in self.nodes.items():
            content = node.content or self.registry_content.get(node_id)
            if content is not None:
                effective[node_id] = with_expanded_fragments(content, self.fragments)
        object.__setattr__(self, "contents", MappingProxyType(effective))

    # -- lookups ---------------------------------------------------------------------

    def node(self, node_id: str) -> Node:
        return self.nodes[node_id]

    def content_for(self, node: Node | str) -> Content | None:
        """The node's content, inline or from the registry, fragments already expanded."""
        node_id = node if isinstance(node, str) else node.id
        return self.contents.get(node_id)

    def is_sensitive(self, slot_name: str) -> bool:
        slot = self.slots.get(slot_name)
        return bool(slot and slot.sensitive)

    @property
    def key(self) -> tuple[str, str]:
        return (self.name, self.version)

    def ordered_interceptors(self) -> tuple[Interceptor, ...]:
        return tuple(sorted(self.interceptors, key=lambda item: item.priority))

    # -- tools -----------------------------------------------------------------------

    def validate(self, resolvers: Any = None) -> Report:
        """Check the graph and return a structured report. Never raises for findings."""
        from orpheus_graph.validation.checks import validate_graph

        return validate_graph(self, resolvers=resolvers)

    def to_dict(self) -> dict[str, Any]:
        from orpheus_graph.graph.codec import graph_to_dict

        return graph_to_dict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], functions: FunctionRegistry | None = None) -> Graph:
        from orpheus_graph.graph.codec import graph_from_dict

        return graph_from_dict(data, functions=functions)
