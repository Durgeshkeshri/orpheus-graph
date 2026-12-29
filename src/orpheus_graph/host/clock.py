"""The system clock. Lives here, not in the engine, because it reads real time."""

from __future__ import annotations

import time


class SystemClock:
    """Seconds since the epoch, from the operating system."""

    def now(self) -> float:
        return time.time()
