"""Proxy management and rotation."""

import asyncio
import logging
import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class ProxyConfig:
    """Proxy configuration."""
    url: str
    username: Optional[str] = None
    password: Optional[str] = None
    domains: List[str] = field(default_factory=list)  # Domains this proxy is for
    healthy: bool = True
    last_used: float = 0
    success_count: int = 0
    failure_count: int = 0


class ProxyManager:
    """Manage proxy pool with health checking and rotation."""

    def __init__(self):
        self._proxies: List[ProxyConfig] = []
        self._current_index = 0
        self._lock = asyncio.Lock()
        self._round_robin = True

    def add_proxy(
        self,
        url: str,
        username: Optional[str] = None,
        password: Optional[str] = None,
        domains: Optional[List[str]] = None,
    ) -> None:
        """Add a proxy to the pool."""
        proxy = ProxyConfig(
            url=url,
            username=username,
            password=password,
            domains=domains or [],
        )
        self._proxies.append(proxy)
        logger.info(f"Added proxy: {url}")

    def add_proxies_from_list(self, proxies: List[str]) -> None:
        """Add multiple proxies from URL strings."""
        for proxy_url in proxies:
            self.add_proxy(proxy_url)

    async def get_proxy_for_domain(self, domain: str) -> Optional[ProxyConfig]:
        """Get best proxy for a domain."""
        if not self._proxies:
            return None

        # Filter proxies for this domain
        domain_proxies = [
            p for p in self._proxies
            if not p.domains or domain in p.domains
        ]

        if not domain_proxies:
            domain_proxies = self._proxies

        # Filter healthy
        healthy = [p for p in domain_proxies if p.healthy]
        if not healthy:
            healthy = domain_proxies

        if self._round_robin:
            # Round robin selection
            async with self._lock:
                proxy = healthy[self._current_index % len(healthy)]
                self._current_index += 1
                return proxy
        else:
            # Random weighted by success rate
            return self._weighted_random(healthy)

    def _weighted_random(self, proxies: List[ProxyConfig]) -> ProxyConfig:
        """Select proxy weighted by success rate."""
        weights = []
        for p in proxies:
            total = p.success_count + p.failure_count
            if total == 0:
                weights.append(1.0)
            else:
                weights.append(p.success_count / total + 0.1)  # Small base weight

        return random.choices(proxies, weights=weights)[0]

    def mark_success(self, proxy: ProxyConfig) -> None:
        """Mark proxy as successful."""
        proxy.success_count += 1
        proxy.healthy = True

    def mark_failure(self, proxy: ProxyConfig) -> None:
        """Mark proxy as failed."""
        proxy.failure_count += 1
        if proxy.failure_count > 5 and proxy.success_count == 0:
            proxy.healthy = False
            logger.warning(f"Proxy marked unhealthy: {proxy.url}")

    def get_stats(self) -> List[Dict[str, any]]:
        """Get proxy statistics."""
        return [
            {
                "url": p.url,
                "domains": p.domains,
                "healthy": p.healthy,
                "success_count": p.success_count,
                "failure_count": p.failure_count,
                "success_rate": round(
                    p.success_count / (p.success_count + p.failure_count) * 100, 1
                ) if (p.success_count + p.failure_count) > 0 else 0,
            }
            for p in self._proxies
        ]

    def set_round_robin(self, enabled: bool) -> None:
        """Set selection mode."""
        self._round_robin = enabled


# Global proxy manager
proxy_manager = ProxyManager()


def parse_proxy_url(proxy_url: str) -> Dict[str, Optional[str]]:
    """Parse proxy URL into components."""
    from urllib.parse import urlparse
    parsed = urlparse(proxy_url)
    return {
        "url": f"{parsed.scheme}://{parsed.hostname}:{parsed.port}",
        "username": parsed.username,
        "password": parsed.password,
    }


async def test_proxy(proxy_url: str, test_url: str = "http://httpbin.org/ip", timeout: int = 10) -> bool:
    """Test if a proxy works."""
    import httpx
    try:
        parsed = parse_proxy_url(proxy_url)
        async with httpx.AsyncClient(
            proxy=parsed["url"],
            auth=(parsed["username"], parsed["password"]) if parsed["username"] else None,
            timeout=timeout,
        ) as client:
            resp = await client.get(test_url)
            return resp.status_code == 200
    except Exception as e:
        logger.warning(f"Proxy test failed: {e}")
        return False
