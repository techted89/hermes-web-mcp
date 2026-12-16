"""Caching layer for HTTP responses and extraction results."""

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional
from collections import OrderedDict

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class CacheEntry:
    """A single cache entry with metadata."""
    key: str
    value: Any
    created_at: float = field(default_factory=time.time)
    expires_at: Optional[float] = None
    access_count: int = 0
    last_accessed: float = field(default_factory=time.time)
    size_bytes: int = 0


class LRUCache:
    """Thread-safe LRU cache with TTL and size limits."""

    def __init__(self, max_size_mb: int = 500, default_ttl: int = 300):
        self.max_size_bytes = max_size_mb * 1024 * 1024
        self.default_ttl = default_ttl
        self._cache: OrderedDict[str, CacheEntry] = OrderedDict()
        self._current_size = 0
        self._lock = asyncio.Lock()

    def _make_key(self, *parts: str) -> str:
        """Create a cache key from parts."""
        content = "|".join(parts)
        return hashlib.sha256(content.encode()).hexdigest()[:32]

    def _estimate_size(self, value: Any) -> int:
        """Estimate memory size of a value."""
        try:
            return len(json.dumps(value, default=str).encode())
        except Exception:
            return 1024  # Default estimate

    async def get(self, key: str) -> Optional[Any]:
        """Get value from cache if not expired."""
        async with self._lock:
            entry = self._cache.get(key)
            if not entry:
                return None

            # Check expiration
            if entry.expires_at and time.time() > entry.expires_at:
                await self._remove_entry(key)
                return None

            # Update access stats
            entry.access_count += 1
            entry.last_accessed = time.time()
            # Move to end (most recently used)
            self._cache.move_to_end(key)
            return entry.value

    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        """Set value in cache with optional TTL."""
        async with self._lock:
            size = self._estimate_size(value)
            
            # Check if we need to evict
            while self._current_size + size > self.max_size_bytes and self._cache:
                await self._evict_lru()

            # Remove existing if present
            if key in self._cache:
                await self._remove_entry(key)

            entry = CacheEntry(
                key=key,
                value=value,
                expires_at=time.time() + (ttl or self.default_ttl),
                size_bytes=size,
            )
            self._cache[key] = entry
            self._current_size += size

    async def _remove_entry(self, key: str) -> None:
        """Remove entry and update size."""
        if key in self._cache:
            entry = self._cache.pop(key)
            self._current_size -= entry.size_bytes

    async def _evict_lru(self) -> None:
        """Evict least recently used entry."""
        if self._cache:
            key, entry = self._cache.popitem(last=False)
            self._current_size -= entry.size_bytes

    async def delete(self, key: str) -> bool:
        """Delete a specific key."""
        async with self._lock:
            if key in self._cache:
                await self._remove_entry(key)
                return True
            return False

    async def clear(self) -> None:
        """Clear all cache entries."""
        async with self._lock:
            self._cache.clear()
            self._current_size = 0

    async def stats(self) -> Dict[str, Any]:
        """Get cache statistics."""
        async with self._lock:
            return {
                "entries": len(self._cache),
                "size_mb": round(self._current_size / (1024 * 1024), 2),
                "max_size_mb": round(self.max_size_bytes / (1024 * 1024), 2),
                "utilization_pct": round(self._current_size / self.max_size_bytes * 100, 1) if self.max_size_bytes > 0 else 0,
            }

    async def cleanup_expired(self) -> int:
        """Remove all expired entries."""
        async with self._lock:
            now = time.time()
            expired_keys = [
                key for key, entry in self._cache.items()
                if entry.expires_at and now > entry.expires_at
            ]
            for key in expired_keys:
                await self._remove_entry(key)
            return len(expired_keys)


class CacheManager:
    """Manages multiple cache namespaces."""

    def __init__(self):
        self._caches: Dict[str, LRUCache] = {}
        self._default_cache: Optional[LRUCache] = None

    def get_cache(self, namespace: str = "default") -> LRUCache:
        """Get or create a cache namespace."""
        if namespace not in self._caches:
            self._caches[namespace] = LRUCache(
                max_size_mb=settings.cache_max_size_mb,
                default_ttl=settings.cache_ttl_seconds,
            )
        return self._caches[namespace]

    @property
    def default(self) -> LRUCache:
        """Get default cache."""
        if self._default_cache is None:
            self._default_cache = self.get_cache("default")
        return self._default_cache

    async def get(self, key: str, namespace: str = "default") -> Optional[Any]:
        """Get from cache."""
        return await self.get_cache(namespace).get(key)

    async def set(self, key: str, value: Any, ttl: Optional[int] = None, namespace: str = "default") -> None:
        """Set in cache."""
        await self.get_cache(namespace).set(key, value, ttl)

    async def delete(self, key: str, namespace: str = "default") -> bool:
        """Delete from cache."""
        return await self.get_cache(namespace).delete(key)

    async def stats(self) -> Dict[str, Any]:
        """Get stats for all caches."""
        return {
            name: await cache.stats()
            for name, cache in self._caches.items()
        }

    async def cleanup_all(self) -> int:
        """Clean up expired entries in all caches."""
        total = 0
        for cache in self._caches.values():
            total += await cache.cleanup_expired()
        return total


# Global cache manager
cache_manager = CacheManager()


def cached(ttl: int = 300, namespace: str = "default", key_prefix: str = ""):
    """Decorator for caching function results."""
    def decorator(func):
        async def wrapper(*args, **kwargs):
            # Generate cache key
            key_parts = [key_prefix, func.__name__]
            key_parts.extend(str(arg) for arg in args)
            key_parts.extend(f"{k}={v}" for k, v in sorted(kwargs.items()))
            cache_key = cache_manager.default._make_key(*key_parts)

            # Try cache
            cached_value = await cache_manager.get(cache_key, namespace)
            if cached_value is not None:
                return cached_value

            # Execute function
            result = await func(*args, **kwargs)

            # Store in cache
            await cache_manager.set(cache_key, result, ttl, namespace)
            return result

        return wrapper
    return decorator
