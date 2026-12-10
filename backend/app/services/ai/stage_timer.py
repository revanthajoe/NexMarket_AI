"""Wall-clock timing of pipeline stages.

Poster generation had no timing data anywhere, so no latency claim could be checked. Each stage
is wrapped in `with timer.stage("name")`; repeated stages (retries) accumulate, and the totals plus
a per-call list go into the poster metadata.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Dict, Iterator, List


class StageTimer:
    def __init__(self) -> None:
        self._start = time.perf_counter()
        self._totals: Dict[str, float] = {}
        self._calls: List[dict] = []

    @contextmanager
    def stage(self, name: str, **info) -> Iterator[None]:
        began = time.perf_counter()
        try:
            yield
        finally:
            elapsed = time.perf_counter() - began
            self._totals[name] = self._totals.get(name, 0.0) + elapsed
            self._calls.append({"stage": name, "seconds": round(elapsed, 3), **info})

    def snapshot(self) -> dict:
        """JSON-safe copy: per-stage totals, every call in order, and elapsed time since creation."""
        return {
            "stages_s": {name: round(value, 3) for name, value in self._totals.items()},
            "calls": list(self._calls),
            "total_s": round(time.perf_counter() - self._start, 3),
        }
