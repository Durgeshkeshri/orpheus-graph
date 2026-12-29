"""Scenario coverage: which nodes, edges and interceptors no scenario exercises."""

from __future__ import annotations

from dataclasses import dataclass, field

from orpheus_graph.graph.model import Graph
from orpheus_graph.testing.simulator import Run


@dataclass
class CoverageReport:
    nodes_missed: list[str]
    edges_missed: list[str]
    interceptors_missed: list[str]
    nodes_total: int
    edges_total: int
    interceptors_total: int

    @property
    def ratio(self) -> float:
        total = self.nodes_total + self.edges_total + self.interceptors_total
        missed = len(self.nodes_missed) + len(self.edges_missed) + len(self.interceptors_missed)
        return 1.0 if total == 0 else (total - missed) / total

    def ok(self, threshold: float = 1.0) -> bool:
        """Whether coverage is at least ``threshold`` (0 to 1). Use it to gate CI."""
        return self.ratio >= threshold

    def __str__(self) -> str:
        lines = [f"coverage {self.ratio:.0%}"]
        for title, items in (("nodes", self.nodes_missed), ("edges", self.edges_missed),
                             ("interceptors", self.interceptors_missed)):
            if items:
                lines.append(f"  {title} no scenario reaches: {', '.join(items)}")
        return "\n".join(lines)


@dataclass
class Coverage:
    """Collects runs, then reports what they did not reach."""

    graph: Graph
    _nodes: set[str] = field(default_factory=set)
    _edges: set[str] = field(default_factory=set)
    _interceptors: set[str] = field(default_factory=set)

    def add(self, run: Run) -> None:
        for result in run.results:
            self._nodes.update(node for node, _ in result.session.runtime.path)
            for move in result.trace.transitions:
                self._edges.add(move)
        self._interceptors.update(run.session.runtime.interceptors_fired)

    def report(self) -> CoverageReport:
        graph = self.graph
        edges = {f"{n.id}→{e.to}" for n in graph.nodes.values() for e in n.edges}
        edges |= {f"{n.id}→{n.otherwise}" for n in graph.nodes.values() if n.otherwise}
        ids = {i.id for i in graph.interceptors}
        return CoverageReport(
            nodes_missed=sorted(set(graph.nodes) - self._nodes),
            edges_missed=sorted(edges - self._edges),
            interceptors_missed=sorted(ids - self._interceptors),
            nodes_total=len(graph.nodes), edges_total=len(edges), interceptors_total=len(ids),
        )
