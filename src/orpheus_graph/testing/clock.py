"""A clock that only moves when told to, for repeatable tests."""

from __future__ import annotations


class FrozenClock:
    """Returns the same time until you ``advance`` it."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self._now = start

    def now(self) -> float:
        return self._now

    def advance(self, seconds: float = 1.0) -> float:
        self._now += seconds
        return self._now

    def set(self, moment: float) -> None:
        self._now = moment
