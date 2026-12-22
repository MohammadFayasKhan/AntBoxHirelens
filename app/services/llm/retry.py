"""Bounded async retry helper for transient LLM failures only.

Retrying authentication errors, invalid configs, or exhausted quotas wastes latency
and hides real setup bugs. This helper therefore retries only when ``exc.retryable``
is explicitly ``True`` (rate limits, timeouts, and transient network drops).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from app.services.llm.exceptions import LLMError

T = TypeVar("T")

DEFAULT_BASE_DELAY_SECONDS = 0.25
MAX_RETRY_DELAY_SECONDS = 4.0


async def retry_async[T](
    operation: Callable[[int], Awaitable[T]],
    *,
    max_retries: int,
    base_delay_seconds: float = DEFAULT_BASE_DELAY_SECONDS,
) -> T:
    """Invoke ``operation(attempt_number)`` with bounded exponential backoff."""
    bounded_retries = max(0, int(max_retries))
    last_error: LLMError | None = None

    for attempt in range(1, bounded_retries + 2):
        try:
            return await operation(attempt)
        except LLMError as exc:
            last_error = exc
            is_last = attempt > bounded_retries
            if not exc.retryable or is_last:
                raise
            delay = min(base_delay_seconds * (2 ** (attempt - 1)), MAX_RETRY_DELAY_SECONDS)
            if delay > 0:
                await asyncio.sleep(delay)

    # Unreachable in practice because the loop either returns or re-raises.
    assert last_error is not None
    raise last_error
