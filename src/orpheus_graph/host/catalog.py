"""A catalog of graphs by name and version.

Several graphs, and several versions of one graph, can live in one process. The host (or the
``Runner``) uses the catalog to find the version a stored session is pinned to.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

from orpheus_graph.errors import SessionError
from orpheus_graph.graph.model import Graph


def _version_key(version: str) -> tuple[tuple[int, str], ...]:
    return tuple((int(p), "") if p.isdigit() else (-1, p) for p in re.split(r"[.\-+]", version))


class GraphCatalog:
    """A plain mapping from ``(name, version)`` to a frozen graph."""

    def __init__(self, graphs: Iterable[Graph] = ()) -> None:
        self._graphs: dict[tuple[str, str], Graph] = {}
        for graph in graphs:
            self.add(graph)

    def add(self, graph: Graph) -> None:
        if graph.key in self._graphs and self._graphs[graph.key] != graph:
            raise ValueError(f"a different graph {graph.name!r} {graph.version!r} is already added")
        self._graphs[graph.key] = graph

    def versions(self, name: str) -> list[str]:
        return sorted((v for n, v in self._graphs if n == name), key=_version_key)

    def get(self, name: str, version: str | None = None) -> Graph:
        """The graph ``name`` at ``version``, or its newest version when none is given."""
        if version is None:
            known = self.versions(name)
            if not known:
                raise SessionError(f"no graph named {name!r} is in the catalog")
            version = known[-1]
        try:
            return self._graphs[(name, version)]
        except KeyError:
            raise SessionError(
                f"graph {name!r} version {version!r} is not in the catalog "
                f"(it has: {', '.join(self.versions(name)) or 'nothing'})") from None

    def latest(self, name: str) -> Graph:
        return self.get(name)

    def __iter__(self) -> Iterator[Graph]:
        return iter(self._graphs.values())

    def __len__(self) -> int:
        return len(self._graphs)
