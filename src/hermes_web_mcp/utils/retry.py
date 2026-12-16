"""Retry utilities with exponential backoff."""

import asyncio
import logging
import random
from functools import wraps
from typing import Any, Callable, Optional, Tuple, Type

logger = logging.getLogger(__name__)


class RetryPolicy:
    """Configurable retry policy."""

    def __init__(
        self,
        max_attempts: int = 3,
        base_delay: float = 1.0,
        max_delay: float = 60.0,
        exponential_base: float = 2.0,
        jitter: bool = True,
        jitter_factor: float = 0.1,
        retry_exceptions: Tuple[Type[Exception], ...] = (Exception,),
        should_retry: Optional[Callable[[Exception], bool]] = None,
    ):
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.exponential_base = exponential_base
        self.jitter = jitter
        self.jitter_factor = jitter_factor
        self.retry_exceptions = retry_exceptions
        self.should_retry = should_retry or (lambda e: True)

    def calculate_delay(self, attempt: int) -> float:
        """Calculate delay for attempt number (0-indexed)."""
        delay = min(
            self.base_delay * (self.exponential_base ** attempt),
            self.max_delay,
        )
        if self.jitter:
            # Add jitter: delay ± jitter_factor * delay
            jitter_range = delay * self.jitter_factor
            delay += random.uniform(-jitter_range, jitter_range)
        return max(0, delay)


async def retry_async(
    func: Callable,
    *args,
    policy: Optional[RetryPolicy] = None,
    **kwargs,
) -> Any:
    """Execute async function with retry policy."""
    policy = policy or RetryPolicy()
    last_exception = None

    for attempt in range(policy.max_attempts):
        try:
            return await func(*args, **kwargs)
        except policy.retry_exceptions as e:
            last_exception = e
            if not policy.should_retry(e):
                raise

            if attempt < policy.max_attempts - 1:
                delay = policy.calculate_delay(attempt)
                logger.warning(
                    f"Attempt {attempt + 1}/{policy.max_attempts} failed: {e}. "
                    f"Retrying in {delay:.2f}s..."
                )
                await asyncio.sleep(delay)
            else:
                logger.error(f"All {policy.max_attempts} attempts failed")

    raise last_exception


def with_retry(
    max_attempts: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 60.0,
    exponential_base: float = 2.0,
    jitter: bool = True,
    retry_exceptions: Tuple[Type[Exception], ...] = (Exception,),
    should_retry: Optional[Callable[[Exception], bool]] = None,
):
    """Decorator for async functions with retry."""
    policy = RetryPolicy(
        max_attempts=max_attempts,
        base_delay=base_delay,
        max_delay=max_delay,
        exponential_base=exponential_base,
        jitter=jitter,
        retry_exceptions=retry_exceptions,
        should_retry=should_retry,
    )

    def decorator(func: Callable):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            return await retry_async(func, *args, policy=policy, **kwargs)
        return wrapper
    return decorator


# Common retry policies
NETWORK_RETRY = RetryPolicy(
    max_attempts=3,
    base_delay=1.0,
    max_delay=30.0,
    retry_exceptions=(
        ConnectionError,
        TimeoutError,
        OSError,
    ),
)

BROWSER_RETRY = RetryPolicy(
    max_attempts=2,
    base_delay=2.0,
    max_delay=10.0,
    retry_exceptions=(Exception,),
    should_retry=lambda e: "timeout" in str(e).lower() or "navigation" in str(e).lower(),
)

SEARXNG_RETRY = RetryPolicy(
    max_attempts=3,
    base_delay=0.5,
    max_delay=5.0,
    retry_exceptions=(Exception,),
)
