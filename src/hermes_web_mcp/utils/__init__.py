"""Utilities package."""

from .cache import cache_manager, LRUCache, CacheManager, cached
from .rate_limit import rate_limit_manager, RateLimiter, RateLimitManager, rate_limited
from .proxy import proxy_manager, ProxyConfig, ProxyManager, parse_proxy_url, test_proxy
from .auth import auth_manager, AuthConfig, AuthManager, init_auth_manager
from .retry import retry_async, with_retry, RetryPolicy, NETWORK_RETRY, BROWSER_RETRY, SEARXNG_RETRY
from .websocket import ws_manager, WebSocketManager, websocket_endpoint, setup_browser_handlers

__all__ = [
    # Cache
    "cache_manager", "LRUCache", "CacheManager", "cached",
    # Rate limiting
    "rate_limit_manager", "RateLimiter", "RateLimitManager", "rate_limited",
    # Proxy
    "proxy_manager", "ProxyConfig", "ProxyManager", "parse_proxy_url", "test_proxy",
    # Auth
    "auth_manager", "AuthConfig", "AuthManager", "init_auth_manager",
    # Retry
    "retry_async", "with_retry", "RetryPolicy", "NETWORK_RETRY", "BROWSER_RETRY", "SEARXNG_RETRY",
    # WebSocket
    "ws_manager", "WebSocketManager", "websocket_endpoint", "setup_browser_handlers",
]
