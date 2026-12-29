"""Architecture gates: layering, purity of the model and runtime, and no domain words."""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "orpheus_graph"
STDLIB = set(sys.stdlib_module_names)
IMPURE = {"time", "random", "threading", "asyncio", "socket", "subprocess", "sqlite3",
          "urllib", "http", "os", "pathlib", "shutil", "secrets", "logging"}
DOMAIN_WORDS = re.compile(r"\b(booking|guest|reservation|refund)s?\b", re.IGNORECASE)


def _imports(path: Path) -> set[str]:
    """Top-level modules imported at run time (``TYPE_CHECKING`` blocks are skipped)."""
    tree = ast.parse(path.read_text())
    found: set[str] = set()

    def visit(nodes: list[ast.stmt]) -> None:
        for node in nodes:
            if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
                visit(node.orelse)
                continue
            if isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                found.add(node.module)
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.stmt):
                    visit([child])

    visit(tree.body)
    return found


# The model: standard library only. The runtime may also use the protocols.
MODEL = ("errors.py", "types.py", "graph", "validation")
RUNTIME = ("runtime",)


def _files(*parts: str) -> list[Path]:
    found: list[Path] = []
    for part in parts:
        target = SRC / part
        found += sorted(target.rglob("*.py")) if target.is_dir() else [target]
    return found


def _own(modules: set[str]) -> set[str]:
    """The ``orpheus_graph`` sub-package each import points at."""
    out = set()
    for name in modules:
        parts = name.split(".")
        if parts[0] == "orpheus_graph":
            out.add(parts[1] if len(parts) > 1 else "")
    return out


def test_the_model_depends_on_nothing_but_the_standard_library_and_itself() -> None:
    own = {"errors", "types", "graph", "validation"}
    for path in _files(*MODEL):
        for name in _imports(path):
            top = name.split(".")[0]
            assert top in STDLIB or (top == "orpheus_graph" and _own({name}) <= own), (
                f"{path.name} imports {name}")


def test_runtime_depends_only_on_the_model_and_the_protocols() -> None:
    allowed = {"errors", "types", "graph", "validation", "protocols", "runtime"}
    for path in _files(*RUNTIME):
        for name in _imports(path):
            top = name.split(".")[0]
            assert top in STDLIB or (
                top == "orpheus_graph" and _own({name}) <= allowed
            ), f"{path.name} imports {name}"


def test_model_and_runtime_are_pure() -> None:
    for path in _files(*MODEL, *RUNTIME):
        bad = {n for n in _imports(path) if n.split(".")[0] in IMPURE}
        assert not bad, f"{path.name} imports {sorted(bad)}"


def test_nothing_in_src_imports_examples() -> None:
    for path in SRC.rglob("*.py"):
        assert not any(n.split(".")[0] == "examples" for n in _imports(path)), path.name


def test_source_has_no_domain_words() -> None:
    hits = [f"{p.relative_to(SRC)}:{i}" for p in SRC.rglob("*.py")
            for i, line in enumerate(p.read_text().splitlines(), 1) if DOMAIN_WORDS.search(line)]
    assert not hits, hits


def test_model_and_runtime_never_read_the_clock() -> None:
    clock_call = re.compile(r"\b(datetime|date|time)\.(now|today|utcnow)\(")
    for path in _files(*MODEL, *RUNTIME):
        assert not clock_call.search(path.read_text()), path.name
