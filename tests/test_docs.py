"""The README example must run as written, and its claims must hold."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def _python_blocks(path: Path) -> list[str]:
    return re.findall(r"```python\n(.*?)```", path.read_text(), re.DOTALL)


def test_readme_first_example_runs_and_its_comments_are_true() -> None:
    block = _python_blocks(ROOT / "README.md")[0]
    scope: dict[str, Any] = {}
    exec(compile(block, "README.md", "exec"), scope)  # noqa: S102 - our own documentation
    result = scope["result"]
    assert scope["call"].node == "confirmed"
    assert result.prompt is not None
    assert result.trace.why() == "edge ask_size→confirmed: party_size(6) <= max_party(8)"
