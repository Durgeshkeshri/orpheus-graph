"""End reasons and outcomes.

A reason says *why* a session ended, in the flow author's words. The outcome map
turns it into what that means to the business. The vocabulary belongs to the user.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass


def _pattern_regex(pattern: str) -> re.Pattern[str]:
    return re.compile(".*".join(re.escape(part) for part in pattern.split("*")))


@dataclass(frozen=True)
class OutcomeMap:
    """Glob patterns (``*`` only) to outcomes, tried in declaration order; first match wins."""

    patterns: tuple[tuple[str, str], ...] = ()
    default: str | None = None

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, str], default: str | None = None) -> OutcomeMap:
        return cls(tuple(mapping.items()), default)

    def matches(self, reason: str) -> bool:
        return any(_pattern_regex(p).fullmatch(reason) for p, _ in self.patterns)

    def resolve(self, reason: str | None) -> str | None:
        """The outcome for ``reason``; the default when nothing matches; None without a map."""
        if reason is not None:
            for pattern, outcome in self.patterns:
                if _pattern_regex(pattern).fullmatch(reason):
                    return outcome
        return self.default

    def to_dict(self) -> dict[str, object]:
        return {"patterns": [list(item) for item in self.patterns], "default": self.default}
