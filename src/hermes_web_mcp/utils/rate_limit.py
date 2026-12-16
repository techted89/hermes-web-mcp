"""Rate limiting utilities."""

import asyncio
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, Optional

from ..config import settings


@dataclass
class RateLimiter:
    """Token bucket rate limiter."""
    requests_per_minute: int = 60
    burst: int = 10
    _tokens: Dict[str, float] = field(default_factory=dict)
    _last_refill: Dict[str, float] = field(default_factory=dict)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def _refill(self, key: str) -> None:
        """Refill tokens for a key."""
        now = time.time()
        last = self._last_refill.get(key, now)
        elapsed = now - last
        # Refill rate: requests_per_minute / 60 per second
        refill_rate = self.requests_per_minute / 60.0
        current = self._tokens.get(key, self.burst)
        new_tokens = min(self.burst, current + elapsed * refill_rate)
        self._tokens[key] = new_tokens
        self._last_refill[key] = now

    async def acquire(self, key: str = "default", tokens: int = 1) -> bool:
        """Try to acquire tokens, return True if successful."""
        async with self._lock:
            self._refill(key)
            current = self._tokens.get(key, self.burst)
            if current >= tokens:
                self._tokens[key] = current - tokens
                return True
            return False

    async def wait_for(self, key: str = "default", tokens: int = 1, timeout: float = 30.0) -> bool:
        """Wait until tokens are available."""
        start = time.time()
        while time.time() - start < timeout:
            if await self.acquire(key, tokens):
                return True
            await asyncio.sleep(0.1)
        return False

    def get_available(self, key: str = "default") -> float:
        """Get available tokens for a key (non-blocking)."""
        self._refill(key)
        return self._tokens.get(key, self.burst)

    def reset(self, key: str = "default") -> None:
        """Reset tokens for a key."""
        self._tokens[key] = self.burst
        self._last_refill[key] = time.time()


class RateLimitManager:
    """Manages rate limiters for different namespaces."""

    def __init__(self):
        self._limiters: Dict[str, RateLimiter] = {}

    def get_limiter(self, name: str, requests_per_minute: Optional[int] = None, burst: Optional[int] = None) -> RateLimiter:
        """Get or create a rate limiter."""
        if name not in self._limiters:
            self._limiters[name] = RateLimiter(
                requests_per_minute=requests_per_minute or settings.rate_limit_requests_per_minute,
                burst=burst or settings.rate_limit_burst,
            )
        return self._limiters[name]

    async def acquire(self, name: str = "default", tokens: int = 1) -> bool:
        """Acquire tokens from a limiter."""
        return await self.get_limiter(name).acquire(tokens)

    async def wait_for(self, name: str = "default", tokens: int = 1, timeout: float = 30.0) -> bool:
        """Wait for tokens."""
        return await self.get_limiter(name).wait_for(tokens, timeout)


# Global rate limit manager
rate_limit_manager = RateLimitManager()


# Decorator for rate limiting
def rate_limited(limiter_name: str = "default", tokens: int = 1, timeout: float = 30.0):
    """Decorator to rate limit a function."""
    def decorator(func):
        async def wrapper(*args, **kwargs):
            limiter = rate_limit_manager.get_limiter(limiter_name)
            await limiter.wait_for(tokens=tokens, timeout=timeout)
            return await func(*args, **kwargs)
        return wrapper
    return decorator
