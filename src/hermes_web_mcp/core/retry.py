"""Retry policy with jittered backoff and retryable classification."""

from __future__ import annotations

import asyncio
import random
import time
from typing import Callable, Any, Optional


def is_retryable(exc: BaseException) -> bool:
    msg = str(exc).lower()
    retryable_markers = ("timeout", "429", "500", "502", "503", "504", "connection", "rate limit")
    return any(m in msg for m in retryable_markers)


class RetryPolicy:
    def __init__(self, max_attempts: int = 3, base_delay: float = 0.5,
                 max_delay: float = 10.0, jitter: float = 0.25):
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.jitter = jitter

    async def execute(self, fn: Callable, *args, **kwargs) -> Any:
        last_exc: Optional[BaseException] = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                import inspect
                if asyncio.iscoroutinefunction(fn):
                    return await fn(*args, **kwargs)
                return fn(*args, **kwargs)
            except Exception as e:
                last_exc = e
                if attempt >= self.max_attempts or not is_retryable(e):
                    raise
                delay = min(self.max_delay, self.base_delay * (2 ** (attempt - 1)))
                delay *= (1 + random.uniform(-self.jitter, self.jitter))
                await asyncio.sleep(max(0.0, delay))
        if last_exc is not None:
            raise last_exc
