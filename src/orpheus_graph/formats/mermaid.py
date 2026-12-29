"""Export a graph as a Mermaid flowchart.

Interceptors are drawn as a separate dashed layer so they do not tangle the flow.
"""

from __future__ import annotations

from orpheus_graph.graph.condition import render
from orpheus_graph.graph.model import Graph
from orpheus_graph.types import NodeKind


def _text(value: str) -> str:
    return value.replace('"', "'").replace("\n", " ")


def _shape(node_id: str, kind: NodeKind, detail: str) -> str:
    label = _text(f"{node_id}<br/>{detail}" if detail else node_id)
    return {
        NodeKind.ASK: f'    {node_id}["{label}"]',
        NodeKind.SAY: f'    {node_id}(["{label}"])',
        NodeKind.DECIDE: f'    {node_id}{{"{label}"}}',
        NodeKind.TERMINAL: f'    {node_id}((("{label}")))',
        NodeKind.RETURN: f'    {node_id}>"{label}"]',
    }.get(kind, f'    {node_id}["{label}"]')


def to_mermaid(graph: Graph, direction: str = "TD") -> str:
    """The graph as Mermaid text. Edges carry their condition in plain words."""
    lines = [f"flowchart {direction}"]
    for node in graph.nodes.values():
        detail = ""
        if node.slots:
            detail = "ask: " + ", ".join(node.slots)
        lines.append(_shape(node.id, node.kind, detail))
    for node in graph.nodes.values():
        for edge in node.ordered_edges:
            words = edge.label or ("" if edge.when.expr is True else render(edge.when.expr))
            if edge.direct_only:
                words = (words + " [direct]").strip()
            arrow = f'-->|"{_text(words)}"|' if words else "-->"
            lines.append(f"    {node.id} {arrow} {edge.to}")
        if node.otherwise:
            lines.append(f'    {node.id} -->|"otherwise"| {node.otherwise}')
    if graph.interceptors:
        lines.append("    classDef rule stroke-dasharray: 5 5")
        for item in graph.interceptors:
            rule = f"rule_{item.id}"
            label = _text(f"{item.id}: {render(item.when.expr)}")
            lines.append(f'    {rule}{{{{"{label}"}}}}:::rule')
            if item.stays:
                lines.append(f'    {rule} -.->|"stay"| {rule}')
            else:
                lines.append(f"    {rule} -.-> {item.to}")
    return "\n".join(lines) + "\n"
