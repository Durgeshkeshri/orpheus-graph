"""The data the graph viewer draws: a plain, JSON-ready description of a frozen graph."""

from __future__ import annotations

from typing import Any

from orpheus_graph.graph.condition import render
from orpheus_graph.graph.model import Graph
from orpheus_graph.types import _Stay


def _words(expr: Any) -> str:
    return "" if expr is True else render(expr)


def graph_view(graph: Graph) -> dict[str, Any]:
    """Everything the page needs: nodes, edges, global rules, slots, outcomes and findings."""
    nodes, edges = [], []
    for node in graph.nodes.values():
        content = graph.content_for(node)
        nodes.append({
            "id": node.id,
            "kind": node.kind.value,
            "speech": content.speech if content else None,
            "retry_speech": content.retry_speech if content else None,
            "slots": list(node.slots),
            "optional_slots": list(node.optional_slots),
            "max_retries": node.max_retries,
            "retries_exhausted": str(node.retries_exhausted),
            "on_exhausted": {"action": type(node.retries_exhausted).__name__.lower(),
                             "node": getattr(node.retries_exhausted, "node", None)},
            "waits_for_speech": node.wait_for_speech,
            "tags": list(node.tags),
            "signals": [signal.name for signal in node.signals],
            "end_reason": node.end_reason,
            "hooks": {name: list(fns) for name, fns in node.hooks.by_hook.items()},
        })
        for edge in node.ordered_edges:
            edges.append({
                "from": node.id, "to": edge.to, "when": _words(edge.when.expr),
                "label": edge.label, "end_reason": edge.end_reason,
                "direct_only": edge.direct_only, "otherwise": False,
            })
        goto = getattr(node.retries_exhausted, "node", None)
        if goto:
            edges.append({"from": node.id, "to": goto, "when": "", "label": "retries used up",
                          "end_reason": None, "direct_only": False, "otherwise": False,
                          "after_retries": True})
        if node.otherwise:
            edges.append({"from": node.id, "to": node.otherwise, "when": "", "label": None,
                          "end_reason": None, "direct_only": False, "otherwise": True})
    rules = [{
        "id": rule.id, "when": _words(rule.when.expr),
        "to": None if isinstance(rule.to, _Stay) else rule.to,
        "stays": isinstance(rule.to, _Stay), "resume": rule.return_to.value == "caller",
        "end_reason": rule.end_reason, "priority": rule.priority,
        "skips_tags": list(rule.scope.exclude_tags), "needs": list(rule.scope.require_slots),
    } for rule in graph.ordered_interceptors()]
    report = graph.validate()
    return {
        "name": graph.name, "version": graph.version, "entry": graph.entry,
        "nodes": nodes, "edges": edges, "rules": rules,
        "slots": [{"name": s.name, "type": s.type.value, "detail": s.describe(),
                   "sensitive": s.sensitive} for s in graph.slots.values()],
        "constants": dict(graph.constants),
        "outcomes": [list(p) for p in graph.outcomes.patterns] if graph.outcomes else [],
        "default_outcome": graph.outcomes.default if graph.outcomes else None,
        "findings": [{"severity": f.severity.value, "code": f.code, "location": f.location,
                      "message": f.message} for f in report],
    }
