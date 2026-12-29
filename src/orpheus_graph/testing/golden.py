"""Golden traces: save a run's path; fail when it changes unexpectedly."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from orpheus_graph.testing.simulator import Run


def summarize(run: Run) -> dict[str, Any]:
    """What a golden file records: the decisions, never the caller's words."""
    return {
        "path": run.path,
        "outcome": run.outcome,
        "end_reason": run.end_reason,
        "statuses": [r.status.value for r in run.results],
        "transitions": [t for r in run.results for t in r.trace.transitions],
    }


def check_golden(run: Run, path: str | Path, update: bool | None = None) -> None:
    """Compare a run with the file at ``path``; write it when missing or when updating.

    Updating happens when ``update`` is true or the environment variable
    ``ORPHEUS_UPDATE_GOLDEN`` is ``1``. Raises ``AssertionError`` with a readable difference.
    """
    file = Path(path)
    actual = summarize(run)
    if update is None:
        update = os.environ.get("ORPHEUS_UPDATE_GOLDEN") == "1"
    if update or not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(actual, indent=2) + "\n", encoding="utf-8")
        return
    expected = json.loads(file.read_text(encoding="utf-8"))
    if expected != actual:
        diffs = [f"  {key}: expected {expected.get(key)!r}, got {actual.get(key)!r}"
                 for key in sorted(set(expected) | set(actual))
                 if expected.get(key) != actual.get(key)]
        raise AssertionError(f"golden trace {file.name} changed:\n" + "\n".join(diffs)
                             + "\nRun with ORPHEUS_UPDATE_GOLDEN=1 to accept the change.")
