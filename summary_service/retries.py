"""Small bounded-retry helper used for database and SMTP operations."""

from __future__ import annotations

import time
from typing import Callable, TypeVar


T = TypeVar("T")


def retry_operation(
    operation: Callable[[], T],
    *,
    retries: int,
    backoff_seconds: float,
    sleep: Callable[[float], None] | None = None,
    on_retry: Callable[[int, Exception], None] | None = None,
) -> T:
    """Run an operation with at most ``retries`` retries after the first call."""

    sleep = sleep or time.sleep
    for attempt in range(retries + 1):
        try:
            return operation()
        except Exception as exc:
            if attempt >= retries:
                raise
            if on_retry is not None:
                on_retry(attempt + 1, exc)
            delay = backoff_seconds * (2**attempt)
            if delay:
                sleep(delay)
    raise RuntimeError("unreachable retry state")  # pragma: no cover
