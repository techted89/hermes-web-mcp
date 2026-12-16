"""Advanced tests for Hermes Web MCP new features."""

import asyncio
import sys
sys.path.insert(0, "/root/hermes-web-mcp/src")

from hermes_web_mcp.utils.cache import cache_manager
from hermes_web_mcp.utils.rate_limit import rate_limit_manager
from hermes_web_mcp.utils.proxy import proxy_manager, parse_proxy_url
from hermes_web_mcp.utils.auth import auth_manager, AuthConfig
from hermes_web_mcp.utils.retry import retry_async, RetryPolicy, NETWORK_RETRY
from hermes_web_mcp.extractors.documents import document_extractor


async def test_cache():
    """Test cache manager."""
    print("Testing cache...")
    cache = cache_manager.get_cache("test")
    
    # Set and get
    await cache.set("key1", {"data": "value1"})
    result = await cache.get("key1")
    assert result == {"data": "value1"}
    
    # Test expiration
    await cache.set("key2", "expires", ttl=1)
    result = await cache.get("key2")
    assert result == "expires"
    
    await asyncio.sleep(1.1)
    result = await cache.get("key2")
    assert result is None
    
    # Test stats
    stats = await cache.stats()
    assert "entries" in stats
    
    await cache.clear()
    print("  ✓ Cache works")


async def test_rate_limit():
    """Test rate limiter."""
    print("Testing rate limiter...")
    limiter = rate_limit_manager.get_limiter("test", requests_per_minute=60, burst=5)
    
    # Should succeed for burst
    for i in range(5):
        assert await limiter.acquire()
    
    # Should fail after burst
    assert not await limiter.acquire()
    
    # Wait for refill
    await asyncio.sleep(1.1)
    assert await limiter.acquire()
    
    limiter.reset()
    assert await limiter.acquire()
    print("  ✓ Rate limiter works")


async def test_proxy():
    """Test proxy manager."""
    print("Testing proxy manager...")
    proxy_manager.add_proxy("http://proxy1.example.com:8080", domains=["example.com"])
    proxy_manager.add_proxy("http://proxy2.example.com:8080")
    
    # Get proxy for domain
    proxy = await proxy_manager.get_proxy_for_domain("example.com")
    assert proxy is not None
    assert proxy.url == "http://proxy1.example.com:8080"
    
    # Get proxy for other domain
    proxy = await proxy_manager.get_proxy_for_domain("other.com")
    assert proxy is not None
    
    stats = proxy_manager.get_stats()
    assert len(stats) == 2
    print("  ✓ Proxy manager works")


async def test_parse_proxy_url():
    """Test proxy URL parsing."""
    print("Testing proxy URL parsing...")
    result = parse_proxy_url("http://user:pass@proxy.example.com:8080")
    assert result["url"] == "http://proxy.example.com:8080"
    assert result["username"] == "user"
    assert result["password"] == "pass"
    
    result = parse_proxy_url("http://proxy.example.com:8080")
    assert result["username"] is None
    assert result["password"] is None
    print("  ✓ Proxy URL parsing works")


async def test_auth():
    """Test auth manager."""
    print("Testing auth manager...")
    auth_manager.add_basic_auth("example.com", "user", "pass")
    auth_manager.add_bearer_token("api.example.com", "token123")
    auth_manager.add_cookies("site.com", {"session": "abc123"})
    auth_manager.add_form_auth(
        "login.example.com",
        "https://login.example.com/login",
        "#username",
        "#password",
        "myuser",
        "mypass",
    )
    
    # Test get
    config = auth_manager.get_auth("example.com")
    assert config is not None
    assert config.auth_type == "basic"
    assert "authorization" in config.credentials
    
    config = auth_manager.get_auth("api.example.com")
    assert config is not None
    assert config.auth_type == "bearer"
    assert config.headers["Authorization"] == "Bearer token123"
    
    config = auth_manager.get_auth("site.com")
    assert config is not None
    assert config.cookies["session"] == "abc123"
    
    config = auth_manager.get_auth("login.example.com")
    assert config is not None
    assert config.auth_type == "form"
    assert config.form_config["username"] == "myuser"
    
    # Test subdomain matching
    config = auth_manager.get_auth("sub.example.com")
    assert config is not None
    assert config.auth_type == "basic"
    
    print("  ✓ Auth manager works")


async def test_retry():
    """Test retry utilities."""
    print("Testing retry...")
    
    attempt_count = 0
    
    async def failing_func():
        nonlocal attempt_count
        attempt_count += 1
        if attempt_count < 3:
            raise ConnectionError("Simulated failure")
        return "success"
    
    policy = RetryPolicy(max_attempts=5, base_delay=0.01, max_delay=0.1)
    result = await retry_async(failing_func, policy=policy)
    assert result == "success"
    assert attempt_count == 3
    
    # Test decorator
    attempt_count = 0
    
    from hermes_web_mcp.utils.retry import with_retry
    
    @with_retry(max_attempts=3, base_delay=0.01, retry_exceptions=(ValueError,))
    async def decorated_func():
        nonlocal attempt_count
        attempt_count += 1
        if attempt_count < 2:
            raise ValueError("Fail")
        return "ok"
    
    result = await decorated_func()
    assert result == "ok"
    assert attempt_count == 2
    
    print("  ✓ Retry works")


async def test_document_extractor():
    """Test document extractor (basic)."""
    print("Testing document extractor...")
    
    # Test PDF extraction with dummy content
    # Note: Real test would need actual PDF/DOCX files
    # Just verify the extractor initializes
    assert document_extractor is not None
    print("  ✓ Document extractor initializes")


async def main():
    """Run all tests."""
    print("Running advanced tests...\n")
    
    await test_cache()
    await test_rate_limit()
    await test_proxy()
    await test_parse_proxy_url()
    await test_auth()
    await test_retry()
    await test_document_extractor()
    
    print("\n✅ All advanced tests passed!")


if __name__ == "__main__":
    asyncio.run(main())
