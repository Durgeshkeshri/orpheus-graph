"""The graph builder.

A :class:`GraphBuilder` is mutable; ``freeze()`` validates it and returns an
immutable :class:`Graph`. The builder is the one way to make a graph: Python, YAML and JSON
authors all go through it, so all three produce the identical object.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Iterable, Mapping
from dataclasses import fields
from typing import TYPE_CHECKING, Any, TypeVar

from orpheus_graph.errors import (
    GraphBuildError,
    GraphValidationError,
    ReservedFeatureError,
)
from orpheus_graph.graph.condition import Condition
from orpheus_graph.graph.content import Content, ContentRegistry
from orpheus_graph.graph.functions import FunctionRegistry
from orpheus_graph.graph.model import Graph
from orpheus_graph.graph.node import Edge, Interceptor, Node
from orpheus_graph.graph.outcome import OutcomeMap
from orpheus_graph.graph.slot import Slot
from orpheus_graph.types import (
    STAY,
    BatchMode,
    ErrorPolicy,
    FailFast,
    Hooks,
    NodeKind,
    Return,
    Scope,
    SlotAcceptance,
    _Stay,
    as_tuple,
)

F = TypeVar("F", bound=Callable[..., Any])

if TYPE_CHECKING:
    from orpheus_graph.validation.report import Report

_SLOT_TYPES: dict[Any, str] = {
    int: "int", float: "float", str: "str", bool: "bool", datetime.date: "date",
    datetime.time: "time", datetime.timedelta: "duration", list: "list", dict: "json",
}

_NODE_FIELDS = {f.name for f in fields(Node)} - {"id", "kind", "content", "edges"}
_CONTENT_FIELDS = ("speech", "protocol", "tool_rule", "retry_speech", "resume_speech")


class _Draft:
    """A node under construction."""

    def __init__(self, node_id: str, kind: NodeKind, options: dict[str, Any]) -> None:
        self.id = node_id
        self.kind = kind
        self.options = options
        self.edges: list[Edge] = []

    def to_node(self) -> Node:
        return Node(id=self.id, kind=self.kind, edges=tuple(self.edges), **self.options)


class NodeHandle:
    """Returned by the node methods of the builder, so edges can be chained on."""

    def __init__(self, draft: _Draft) -> None:
        self._draft = draft

    def go(
        self,
        to: str,
        when: Condition | None = None,
        *,
        priority: int = 0,
        label: str | None = None,
        end_reason: str | None = None,
        direct_only: bool = False,
    ) -> NodeHandle:
        """Add an edge. With no ``when`` it is always true."""
        edge = Edge(to, when if when is not None else Condition.always(), priority, label,
                    end_reason, direct_only)
        self._draft.edges.append(edge)
        return self

    def otherwise(self, to: str) -> NodeHandle:
        """Set the default target for when no edge matches."""
        self._draft.options["otherwise"] = to
        return self


class GraphBuilder:
    """Assemble a graph, then ``freeze()`` it."""

    def __init__(
        self,
        name: str,
        *,
        version: str = "0.1.0",
        entry: str,
        content: ContentRegistry | None = None,
        functions: FunctionRegistry | None = None,
        slot_acceptance: SlotAcceptance | str = SlotAcceptance.DECLARED,
        batch_mode: BatchMode | str = BatchMode.ATOMIC,
        error_policy: ErrorPolicy | None = None,
        max_hops: int = 25,
        max_path_length: int = 500,
        max_slot_history: int = 50,
        sensitive_context: Iterable[str] | None = None,
        meta: Mapping[str, Any] | None = None,
    ) -> None:
        self.name = name
        self.version = version
        self.entry = entry
        self.content = content if content is not None else ContentRegistry()
        self.functions = functions if functions is not None else FunctionRegistry()
        self.slot_acceptance = SlotAcceptance(slot_acceptance)
        self.batch_mode = BatchMode(batch_mode)
        self.error_policy: ErrorPolicy = error_policy if error_policy is not None else FailFast()
        self.max_hops = max_hops
        self.max_path_length = max_path_length
        self.max_slot_history = max_slot_history
        self.sensitive_context = as_tuple(sensitive_context)
        self.meta: dict[str, Any] = dict(meta or {})
        self._slots: dict[str, Slot] = {}
        self._drafts: dict[str, _Draft] = {}
        self._interceptors: list[Interceptor] = []
        self._constants: dict[str, Any] = {}
        self._outcomes: OutcomeMap | None = None
        self._hooks = Hooks()

    # -- declarations ---------------------------------------------------------------------

    def slots(self, *slots: Slot) -> GraphBuilder:
        for slot in slots:
            if slot.name in self._slots:
                raise GraphBuildError(f"slot {slot.name!r} is declared twice", slot=slot.name)
            self._slots[slot.name] = slot
        return self

    def slot(self, name: str, kind: Any = str, /, **options: Any) -> GraphBuilder:
        """Declare one slot from a Python type, a list of choices, or a type name.

        ::

            builder.slot("party_size", int, min=1, max=40)
            builder.slot("severity", ["low", "medium", "high"])    # an enum
            builder.slot("date", datetime.date)
        """
        if isinstance(kind, list | tuple):
            return self.slots(Slot.enum(name, kind, **options))
        key = kind if isinstance(kind, str) else _SLOT_TYPES.get(kind)
        make = getattr(Slot, key, None) if key and key != "enum" else None
        if make is None:
            raise GraphBuildError(
                f"slot {name!r}: {kind!r} is not a slot type; use int, float, str, bool, "
                "datetime.date, a list of choices, or a type name such as 'phone'", slot=name)
        return self.slots(make(name, **options))

    def constants(self, **values: Any) -> GraphBuilder:
        for key, value in values.items():
            if key in self._constants:
                raise GraphBuildError(f"constant {key!r} is declared twice")
            self._constants[key] = value
        return self

    def hooks(self, **hooks: Iterable[str] | str | None) -> GraphBuilder:
        """Attach hooks to the whole graph, by registered name."""
        merged = {name: list(self._hooks.get(name)) for name in self._hooks.by_hook}
        for name, value in Hooks(**hooks).by_hook.items():
            merged.setdefault(name, []).extend(value)
        self._hooks = Hooks(**merged)
        return self

    def on(self, hook: str) -> Callable[[F], F]:
        """Register a function as a graph-level hook, named after the function.

        ::

            @builder.on("on_retry")
            def note_retry(ctx):
                ctx.scratch["retries"] = ctx.attempt
        """

        def register(function: F) -> F:
            name = function.__name__
            self.functions.hook(name)(function)
            self.hooks(**{hook: name})
            return function

        return register

    def outcomes(self, mapping: Mapping[str, str], default: str | None = None) -> GraphBuilder:
        self._outcomes = OutcomeMap.from_mapping(mapping, default)
        return self

    # -- nodes ----------------------------------------------------------------------------

    def _node(
        self,
        kind: NodeKind,
        node_id: str,
        speech: str | None,
        content: Content | None,
        text_fields: dict[str, str | None],
        options: dict[str, Any],
    ) -> NodeHandle:
        if node_id in self._drafts:
            raise GraphBuildError(f"node {node_id!r} is declared twice", node=node_id)
        unknown = sorted(set(options) - _NODE_FIELDS)
        if unknown:
            raise TypeError(f"{kind.value}() got unexpected option(s): {', '.join(unknown)}")
        texts = {k: v for k, v in {"speech": speech, **text_fields}.items() if v is not None}
        if content is not None and texts:
            raise GraphBuildError("give content=... or the speech/protocol fields, not both",
                                  node=node_id)
        built = content if content is not None else (Content(**texts) if texts else None)
        if isinstance(options.get("hooks"), Mapping):
            options["hooks"] = Hooks(**options["hooks"])
        draft = _Draft(node_id, kind, {"content": built, **options})
        self._drafts[node_id] = draft
        return NodeHandle(draft)

    def ask(
        self,
        node_id: str,
        speech: str | None = None,
        *,
        slots: Iterable[str] | str = (),
        slot: str | None = None,
        protocol: str | None = None,
        tool_rule: str | None = None,
        retry_speech: str | None = None,
        resume_speech: str | None = None,
        content: Content | None = None,
        **options: Any,
    ) -> NodeHandle:
        """Ask something and collect slots. Waits until all of ``slots`` are filled.

        ``slot="party_size"`` is shorthand for ``slots=["party_size"]``.
        """
        if slot is not None:
            slots = (*as_tuple(slots), slot)
        return self._node(NodeKind.ASK, node_id, speech, content,
                          {"protocol": protocol, "tool_rule": tool_rule,
                           "retry_speech": retry_speech, "resume_speech": resume_speech},
                          {"slots": as_tuple(slots), **options})

    def say(
        self,
        node_id: str,
        speech: str | None = None,
        *,
        protocol: str | None = None,
        resume_speech: str | None = None,
        content: Content | None = None,
        **options: Any,
    ) -> NodeHandle:
        """Say something, then move on (or wait for ``SpeechCompleted``)."""
        return self._node(NodeKind.SAY, node_id, speech, content,
                          {"protocol": protocol, "resume_speech": resume_speech}, options)

    def decide(self, node_id: str, **options: Any) -> NodeHandle:
        """Pure routing. Says nothing."""
        return self._node(NodeKind.DECIDE, node_id, None, None, {}, options)

    def terminal(self, node_id: str, **options: Any) -> NodeHandle:
        """End the session."""
        return self._node(NodeKind.TERMINAL, node_id, None, None, {}, options)

    def return_(self, node_id: str, **options: Any) -> NodeHandle:
        """Go back to where an interceptor interrupted."""
        return self._node(NodeKind.RETURN, node_id, None, None, {}, options)

    def wait(self, node_id: str, **options: Any) -> NodeHandle:
        raise ReservedFeatureError("wait nodes are reserved and not built in 0.1; "
                                   "send the result as a SlotUpdate with source='host' instead",
                                   node=node_id)

    def subflow(self, node_id: str, **options: Any) -> NodeHandle:
        raise ReservedFeatureError("sub-flows are reserved and not built in 0.1", node=node_id)

    def add_node(self, node: Node) -> NodeHandle:
        """Add a finished :class:`Node`, for loaders and generated graphs."""
        if node.id in self._drafts:
            raise GraphBuildError(f"node {node.id!r} is declared twice", node=node.id)
        options = {f.name: getattr(node, f.name) for f in fields(Node)
                   if f.name not in ("id", "kind", "edges")}
        draft = _Draft(node.id, node.kind, options)
        draft.edges.extend(node.edges)
        self._drafts[node.id] = draft
        return NodeHandle(draft)

    def interceptor(
        self,
        interceptor_id: str,
        *,
        when: Condition,
        to: str | _Stay,
        scope: Scope | None = None,
        priority: int = 0,
        once: bool = False,
        return_to: Return | str = Return.NONE,
        max_depth: int = 1,
        end_reason: str | None = None,
    ) -> GraphBuilder:
        if any(i.id == interceptor_id for i in self._interceptors):
            raise GraphBuildError(f"interceptor {interceptor_id!r} is declared twice")
        self._interceptors.append(
            Interceptor(interceptor_id, when, STAY if to is STAY else to,
                        scope or Scope(), priority, once, Return(return_to), max_depth,
                        end_reason))
        return self

    # -- results --------------------------------------------------------------------------

    def build(self) -> Graph:
        """Make a graph without validating it. Use ``freeze()`` unless you are validating."""
        return Graph(
            name=self.name,
            version=self.version,
            entry=self.entry,
            nodes={nid: d.to_node() for nid, d in self._drafts.items()},
            slots=self._slots,
            interceptors=tuple(self._interceptors),
            constants=self._constants,
            outcomes=self._outcomes,
            registry_content=self.content.nodes,
            fragments=self.content.fragments,
            directives=tuple(self.content.directives),
            hooks=self._hooks,
            slot_acceptance=self.slot_acceptance,
            batch_mode=self.batch_mode,
            error_policy=self.error_policy,
            max_hops=self.max_hops,
            max_path_length=self.max_path_length,
            max_slot_history=self.max_slot_history,
            sensitive_context=self.sensitive_context,
            meta=self.meta,
            functions=self.functions.copy(),
        )

    def validate(self, resolvers: Any = None) -> Report:
        return self.build().validate(resolvers=resolvers)

    def freeze(self, resolvers: Any = None) -> Graph:
        """Validate, then return the immutable graph. Refuses a graph that has errors."""
        graph = self.build()
        report = graph.validate(resolvers=resolvers)
        if report.errors:
            raise GraphValidationError(report.summary(), report)
        return graph
