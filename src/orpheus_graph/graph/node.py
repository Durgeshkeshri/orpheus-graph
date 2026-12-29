"""Nodes, edges and interceptors: the structure of a graph.

These are plain frozen values. They hold names, never code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from orpheus_graph.graph.condition import Condition
from orpheus_graph.graph.content import Content
from orpheus_graph.types import (
    STAY,
    Fail,
    Hooks,
    NodeKind,
    NoResponsePolicy,
    Prefilled,
    RetryPolicy,
    Return,
    Revisit,
    Scope,
    Signal,
    _Stay,
    as_tuple,
)


@dataclass(frozen=True)
class Edge:
    """A possible move from a node. The first edge whose condition is true fires."""

    to: str
    when: Condition = field(default_factory=Condition.always)
    priority: int = 0
    label: str | None = None
    end_reason: str | None = None
    direct_only: bool = False


@dataclass(frozen=True)
class Node:
    """One step of the conversation. The engine reads ``kind``; it never infers from ``id``."""

    id: str
    kind: NodeKind
    content: Content | None = None
    slots: tuple[str, ...] = ()
    optional_slots: tuple[str, ...] = ()
    when_prefilled: Prefilled = Prefilled.SKIP
    max_retries: int | None = None
    retries_exhausted: RetryPolicy = field(default_factory=Fail)
    wait_for_speech: bool = False
    no_response: NoResponsePolicy | None = None
    must_complete_speech: bool = False
    on_revisit: Revisit | None = None
    edges: tuple[Edge, ...] = ()
    otherwise: str | None = None
    end_reason: str | None = None
    signals: tuple[Signal, ...] = ()
    hooks: Hooks = field(default_factory=Hooks)
    tags: tuple[str, ...] = ()
    meta: dict[str, Any] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        for name in ("slots", "optional_slots", "tags"):
            object.__setattr__(self, name, as_tuple(getattr(self, name)))
        object.__setattr__(self, "kind", NodeKind(self.kind))
        object.__setattr__(self, "when_prefilled", Prefilled(self.when_prefilled))
        object.__setattr__(self, "edges", tuple(self.edges))
        object.__setattr__(self, "signals", tuple(self.signals))

    @cached_property
    def ordered_edges(self) -> tuple[Edge, ...]:
        """Edges in evaluation order: lower priority first, ties by declaration order."""
        return tuple(sorted(self.edges, key=lambda edge: edge.priority))

    def accepts(self) -> tuple[str, ...]:
        return self.slots + self.optional_slots


@dataclass(frozen=True)
class Interceptor:
    """A rule that applies across the whole graph, evaluated before a node's own edges."""

    id: str
    when: Condition
    to: str | _Stay
    scope: Scope = field(default_factory=Scope)
    priority: int = 0
    once: bool = False
    return_to: Return = Return.NONE
    max_depth: int = 1
    end_reason: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "return_to", Return(self.return_to))

    @property
    def stays(self) -> bool:
        return self.to is STAY

    def in_scope(self, node: Node) -> bool:
        if node.id in self.scope.exclude_nodes:
            return False
        return not any(tag in self.scope.exclude_tags for tag in node.tags)

