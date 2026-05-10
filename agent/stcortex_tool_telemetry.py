"""STcortex procedural telemetry helpers."""
from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Iterator


@contextmanager
def time_tool_call() -> Iterator[callable]:
    start = time.perf_counter()
    duration_ms = 0

    def elapsed_ms() -> int:
        nonlocal duration_ms
        duration_ms = int((time.perf_counter() - start) * 1000)
        return duration_ms

    yield elapsed_ms
