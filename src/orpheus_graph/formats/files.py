"""Reading and writing graphs as JSON and YAML files.

JSON is the machine format and needs nothing. YAML needs the ``yaml`` extra
(``pip install orpheus-graph[yaml]``) and is always read with the safe loader, so a file can
never run code. A file names functions only by registered name.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from orpheus_graph.errors import LoadError
from orpheus_graph.graph.builder import GraphBuilder
from orpheus_graph.graph.codec import graph_builder_from_dict, graph_from_dict
from orpheus_graph.graph.content import ContentRegistry
from orpheus_graph.graph.functions import FunctionRegistry
from orpheus_graph.graph.model import Graph

_YAML_SUFFIXES = {".yaml", ".yml"}


def _yaml() -> Any:
    try:
        import yaml
    except ImportError:
        raise LoadError("reading or writing YAML needs PyYAML: pip install orpheus-graph[yaml]") \
            from None
    return yaml


def read_data(path: str | Path) -> Any:
    """Read a JSON or YAML file into plain data."""
    file = Path(path)
    try:
        text = file.read_text(encoding="utf-8")
    except OSError as exc:
        raise LoadError(f"cannot read {str(file)!r}: {exc.strerror or exc}") from exc
    try:
        if file.suffix.lower() in _YAML_SUFFIXES:
            return _yaml().safe_load(text)
        return json.loads(text)
    except LoadError:
        raise
    except Exception as exc:
        raise LoadError(f"{str(file)!r} is not valid {file.suffix.lstrip('.') or 'JSON'}: {exc}") \
            from exc


def _as_mapping(data: Any, path: str | Path) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise LoadError(f"{str(path)!r} must hold one mapping at the top level")
    return data


def load_builder(
    path: str | Path,
    functions: FunctionRegistry | None = None,
    content: str | Path | None = None,
) -> GraphBuilder:
    """Read a graph file into a builder, so more can be added before ``freeze()``."""
    data = dict(_as_mapping(read_data(path), path))
    if content is not None:
        extra = _as_mapping(read_data(content), content)
        if "content" in data or "fragments" in data or "directives" in data:
            raise LoadError("content is both in the graph file and in a separate content file")
        registry = ContentRegistry.from_dict(extra)
        data["content"] = {k: {n: v for n, v in c.__dict__.items() if v}
                           for k, c in registry.nodes.items()}
        data["fragments"] = dict(registry.fragments)
        data["directives"] = ContentRegistry.to_dict(registry)["directives"]
    return graph_builder_from_dict(data, functions)


def load(
    path: str | Path,
    functions: FunctionRegistry | None = None,
    content: str | Path | None = None,
) -> Graph:
    """Read, validate and freeze a graph from a ``.json``, ``.yaml`` or ``.yml`` file.

    ``content`` is an optional separate file of wording (node content, fragments, directives).
    """
    return load_builder(path, functions, content).freeze()


def loads(text: str, functions: FunctionRegistry | None = None) -> Graph:
    """Read a graph from a JSON string."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise LoadError(f"not valid JSON: {exc}") from exc
    return graph_from_dict(_as_mapping(data, "<string>"), functions)


def dumps(graph: Graph, indent: int | None = 2) -> str:
    """The graph as JSON text (the contract between the library, the CLI and the UI)."""
    return json.dumps(graph.to_dict(), indent=indent, ensure_ascii=False)


def dump(graph: Graph, path: str | Path) -> None:
    """Write a graph to a ``.json``, ``.yaml`` or ``.yml`` file."""
    file = Path(path)
    if file.suffix.lower() in _YAML_SUFFIXES:
        text = _yaml().safe_dump(graph.to_dict(), sort_keys=False, allow_unicode=True)
    else:
        text = dumps(graph) + "\n"
    file.write_text(text, encoding="utf-8")
