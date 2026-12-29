"""Conversion between graph objects and plain dictionaries (the JSON and YAML shape).

Every key has exactly the name of the Python argument. ``graph_from_dict`` builds a
graph through the same :class:`GraphBuilder` a Python author uses, so all front doors produce
an identical graph.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from orpheus_graph.errors import LoadError
from orpheus_graph.graph.builder import GraphBuilder
from orpheus_graph.graph.condition import Condition
from orpheus_graph.graph.content import Content, ContentRegistry
from orpheus_graph.graph.functions import FunctionRegistry
from orpheus_graph.graph.model import Graph
from orpheus_graph.graph.node import Edge, Interceptor, Node
from orpheus_graph.graph.slot import Slot
from orpheus_graph.types import (
    STAY,
    STAY_TOKEN,
    ErrorPolicy,
    Fail,
    FailFast,
    Goto,
    Hooks,
    NoResponsePolicy,
    Proceed,
    Revisit,
    Scope,
    Signal,
    SkipEdge,
)

# ---- policies -----------------------------------------------------------------------


def policy_to_dict(policy: Any) -> dict[str, Any]:
    if isinstance(policy, Goto):
        return {"goto": policy.node}
    if isinstance(policy, Proceed):
        return {"proceed": True}
    if isinstance(policy, Fail):
        return {"fail": True}
    if isinstance(policy, FailFast):
        return {"fail_fast": True}
    if isinstance(policy, SkipEdge):
        return {"skip_edge": True}
    raise LoadError(f"cannot write policy {policy!r}")


def policy_from_dict(data: Any) -> Goto | Proceed | Fail | FailFast | SkipEdge:
    if isinstance(data, Mapping) and len(data) == 1:
        (key, value), = data.items()
        if key == "goto":
            return Goto(str(value))
        if key == "proceed":
            return Proceed()
        if key == "fail":
            return Fail()
        if key == "fail_fast":
            return FailFast()
        if key == "skip_edge":
            return SkipEdge()
    raise LoadError(f"unknown policy {data!r}; use {{goto: node}}, {{proceed: true}}, "
                    "{fail: true}, {fail_fast: true} or {skip_edge: true}")


# ---- writing ------------------------------------------------------------------------


def _slot_to_dict(slot: Slot) -> dict[str, Any]:
    defaults = Slot(slot.name)
    out: dict[str, Any] = {"type": slot.type.value}
    for key in ("description", "choices", "min", "max", "normalizer", "validators",
                "rejection_message", "min_confidence", "sensitive", "sticky", "default",
                "inputs", "function"):
        value = getattr(slot, key)
        if value != getattr(defaults, key):
            out[key] = list(value) if isinstance(value, tuple) else value
    if slot.on_correction != defaults.on_correction:
        out["on_correction"] = slot.on_correction.value
    return out


def _hooks_to_dict(hooks: Hooks) -> dict[str, list[str]]:
    return {name: list(items) for name, items in hooks.by_hook.items()}


def _edge_to_dict(edge: Edge) -> dict[str, Any]:
    out: dict[str, Any] = {"to": edge.to}
    if edge.when.expr is not True:
        out["when"] = edge.when.expr
    if edge.priority:
        out["priority"] = edge.priority
    if edge.label:
        out["label"] = edge.label
    if edge.end_reason:
        out["end_reason"] = edge.end_reason
    if edge.direct_only:
        out["direct_only"] = True
    return out


def _node_to_dict(node: Node) -> dict[str, Any]:
    out: dict[str, Any] = {"kind": node.kind.value}
    if node.content and not node.content.is_empty():
        out["content"] = {k: v for k, v in node.content.__dict__.items() if v}
    if node.slots:
        out["slots"] = list(node.slots)
    if node.optional_slots:
        out["optional_slots"] = list(node.optional_slots)
    if node.when_prefilled.value != "skip":
        out["when_prefilled"] = node.when_prefilled.value
    if node.max_retries is not None:
        out["max_retries"] = node.max_retries
    if not isinstance(node.retries_exhausted, Fail):
        out["retries_exhausted"] = policy_to_dict(node.retries_exhausted)
    if node.wait_for_speech:
        out["wait_for_speech"] = True
    if node.no_response:
        out["no_response"] = {"after_s": node.no_response.after_s,
                              "prompts": list(node.no_response.prompts),
                              **({"then": policy_to_dict(node.no_response.then)}
                                 if node.no_response.then else {})}
    if node.must_complete_speech:
        out["must_complete_speech"] = True
    if node.on_revisit:
        out["on_revisit"] = {"clear_slots": list(node.on_revisit.clear_slots)}
    if node.edges:
        out["edges"] = [_edge_to_dict(e) for e in node.edges]
    if node.otherwise:
        out["otherwise"] = node.otherwise
    if node.end_reason:
        out["end_reason"] = node.end_reason
    if node.signals:
        out["signals"] = [{"name": s.name, "slots": list(s.slots), **dict(s.data)}
                          for s in node.signals]
    if node.hooks:
        out["hooks"] = _hooks_to_dict(node.hooks)
    if node.tags:
        out["tags"] = list(node.tags)
    if node.meta:
        out["meta"] = dict(node.meta)
    return out


def _interceptor_to_dict(item: Interceptor) -> dict[str, Any]:
    out: dict[str, Any] = {"id": item.id, "when": item.when.expr,
                           "to": STAY_TOKEN if item.stays else item.to}
    scope = {k: list(v) for k, v in item.scope.__dict__.items() if v}
    if scope:
        out["scope"] = scope
    if item.priority:
        out["priority"] = item.priority
    if item.once:
        out["once"] = True
    if item.return_to.value != "none":
        out["return_to"] = item.return_to.value
    if item.max_depth != 1:
        out["max_depth"] = item.max_depth
    if item.end_reason:
        out["end_reason"] = item.end_reason
    return out


def graph_to_dict(graph: Graph) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": graph.name,
        "version": graph.version,
        "entry": graph.entry,
        "slot_acceptance": graph.slot_acceptance.value,
        "batch_mode": graph.batch_mode.value,
        "error_policy": policy_to_dict(graph.error_policy),
        "max_hops": graph.max_hops,
        "max_path_length": graph.max_path_length,
        "max_slot_history": graph.max_slot_history,
        "slots": {name: _slot_to_dict(slot) for name, slot in graph.slots.items()},
        "nodes": {nid: _node_to_dict(node) for nid, node in graph.nodes.items()},
    }
    if graph.constants:
        out["constants"] = dict(graph.constants)
    if graph.interceptors:
        out["interceptors"] = [_interceptor_to_dict(i) for i in graph.interceptors]
    if graph.outcomes:
        out["outcomes"] = {"patterns": [list(p) for p in graph.outcomes.patterns],
                           "default": graph.outcomes.default}
    if graph.hooks:
        out["hooks"] = _hooks_to_dict(graph.hooks)
    if graph.sensitive_context:
        out["sensitive_context"] = list(graph.sensitive_context)
    if graph.registry_content:
        out["content"] = {nid: {k: v for k, v in c.__dict__.items() if v}
                          for nid, c in graph.registry_content.items()}
    if graph.fragments or graph.directives:
        out["fragments"] = dict(graph.fragments)
        out["directives"] = [
            {"name": d.name, "text": d.text, **({"when": d.when.expr} if d.when else {})}
            for d in graph.directives
        ]
    if graph.meta:
        out["meta"] = dict(graph.meta)
    return out


# ---- reading ------------------------------------------------------------------------

_NODE_KEYS = {
    "kind", "content", "speech", "protocol", "tool_rule", "retry_speech", "resume_speech",
    "slots", "optional_slots", "when_prefilled", "max_retries", "retries_exhausted",
    "wait_for_speech", "no_response", "must_complete_speech", "on_revisit", "edges",
    "otherwise", "end_reason", "signals", "hooks", "tags", "meta",
}
_GRAPH_KEYS = {
    "name", "version", "entry", "slot_acceptance", "batch_mode", "error_policy", "max_hops",
    "max_path_length", "max_slot_history", "slots", "nodes", "constants", "interceptors",
    "outcomes", "hooks", "sensitive_context", "fragments", "directives", "meta", "content",
}


def _unknown(where: str, keys: Any, allowed: set[str]) -> None:
    extra = sorted(set(keys) - allowed)
    if extra:
        raise LoadError(f"unknown key(s) in {where}: {', '.join(extra)}")


def _edge_from_dict(data: Mapping[str, Any], node: str) -> Edge:
    _unknown(f"an edge of node {node!r}", data, {"to", "when", "priority", "label",
                                                 "end_reason", "direct_only"})
    if "to" not in data:
        raise LoadError(f"an edge of node {node!r} has no 'to'", node=node)
    when = Condition(data["when"]) if "when" in data else Condition.always()
    return Edge(data["to"], when, data.get("priority", 0), data.get("label"),
                data.get("end_reason"), data.get("direct_only", False))


def _node_from_dict(node_id: str, data: Mapping[str, Any]) -> dict[str, Any]:
    _unknown(f"node {node_id!r}", data, _NODE_KEYS)
    fields = dict(data)
    content = dict(fields.pop("content", {}))
    for key in ("speech", "protocol", "tool_rule", "retry_speech", "resume_speech"):
        if key in fields:
            content[key] = fields.pop(key)
    out: dict[str, Any] = {"content": Content(**content) if content else None}
    out["edges"] = tuple(_edge_from_dict(e, node_id) for e in fields.pop("edges", []))
    if "retries_exhausted" in fields:
        out["retries_exhausted"] = policy_from_dict(fields.pop("retries_exhausted"))
    if "no_response" in fields:
        raw = dict(fields.pop("no_response"))
        then = policy_from_dict(raw["then"]) if "then" in raw else None
        out["no_response"] = NoResponsePolicy(raw["after_s"], tuple(raw.get("prompts", ())),
                                              then if isinstance(then, Goto) else None)
    if "on_revisit" in fields:
        out["on_revisit"] = Revisit(fields.pop("on_revisit").get("clear_slots"))
    if "signals" in fields:
        out["signals"] = tuple(
            Signal(s["name"], s.get("slots"), **{k: v for k, v in s.items()
                                                 if k not in ("name", "slots")})
            for s in fields.pop("signals")
        )
    if "hooks" in fields:
        out["hooks"] = Hooks(**fields.pop("hooks"))
    out.update(fields)
    return out


def _error_policy(data: Any) -> ErrorPolicy:
    if data is None:
        return FailFast()
    policy = policy_from_dict(data)
    if not isinstance(policy, FailFast | Goto | SkipEdge):
        raise LoadError(f"{data!r} is not an error policy; use fail_fast, goto or skip_edge")
    return policy


def graph_from_dict(data: Mapping[str, Any], functions: FunctionRegistry | None = None) -> Graph:
    """Build and freeze a graph from its dictionary form. Raises ``LoadError`` on bad shape."""
    builder = graph_builder_from_dict(data, functions)
    return builder.freeze()


def graph_builder_from_dict(
    data: Mapping[str, Any], functions: FunctionRegistry | None = None
) -> GraphBuilder:
    _unknown("the graph", data, _GRAPH_KEYS)
    for key in ("name", "version", "entry"):
        if key not in data:
            raise LoadError(f"the graph has no {key!r}")
    registry: ContentRegistry | None = None
    if "content" in data or "fragments" in data or "directives" in data:
        registry = ContentRegistry.from_dict({
            "fragments": data.get("fragments", {}),
            "nodes": data.get("content", {}),
            "directives": data.get("directives", []),
        })
    builder = GraphBuilder(
        data["name"], version=data["version"], entry=data["entry"], content=registry,
        functions=functions,
        slot_acceptance=data.get("slot_acceptance", "declared"),
        batch_mode=data.get("batch_mode", "atomic"),
        error_policy=_error_policy(data.get("error_policy")),
        max_hops=data.get("max_hops", 25),
        max_path_length=data.get("max_path_length", 500),
        max_slot_history=data.get("max_slot_history", 50),
        sensitive_context=data.get("sensitive_context", ()),
        meta=data.get("meta"),
    )
    if "hooks" in data:
        builder.hooks(**data["hooks"])
    for name, spec in data.get("slots", {}).items():
        spec = dict(spec)
        builder.slots(Slot(name, spec.pop("type", "str"), **spec))
    if data.get("constants"):
        builder.constants(**data["constants"])
    for node_id, spec in data.get("nodes", {}).items():
        fields = _node_from_dict(node_id, spec)
        builder.add_node(Node(id=node_id, **fields))
    for item in data.get("interceptors", []):
        item = dict(item)
        to = STAY if item["to"] == STAY_TOKEN else item["to"]
        scope = Scope(**item["scope"]) if "scope" in item else None
        builder.interceptor(item["id"], when=Condition(item["when"]), to=to, scope=scope,
                            priority=item.get("priority", 0), once=item.get("once", False),
                            return_to=item.get("return_to", "none"),
                            max_depth=item.get("max_depth", 1),
                            end_reason=item.get("end_reason"))
    if "outcomes" in data:
        raw = data["outcomes"]
        builder.outcomes(dict(map(tuple, raw["patterns"])), default=raw.get("default"))
    return builder

