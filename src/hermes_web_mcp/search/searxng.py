"""SearXNG search integration."""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode, quote_plus

import httpx

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class SearchResult:
    """A single search result."""
    title: str
    url: str
    snippet: str
    engine: str
    category: str
    score: float = 0.0
    metadata: Dict[str, Any] = None

    def __post_init__(self):
        if self.metadata is None:
            self.metadata = {}


@dataclass
class SearchResponse:
    """Search response container."""
    query: str
    results: List[SearchResult]
    total_results: int
    took_ms: int
    engines: List[str]
    categories: List[str]
    suggestions: List[str]
    corrections: List[str]
    success: bool
    error: Optional[str] = None


class SearXNGClient:
    """Client for interacting with SearXNG instance."""

    def __init__(self, base_url: Optional[str] = None):
        self.base_url = (base_url or settings.searxng_url).rstrip("/")
        self.timeout = settings.searxng_timeout_ms / 1000
        self.client = httpx.AsyncClient(timeout=self.timeout, follow_redirects=True)

    async def close(self):
        """Close the HTTP client."""
        await self.client.aclose()

    async def search(
        self,
        query: str,
        categories: Optional[str] = None,
        language: Optional[str] = None,
        safe_search: Optional[int] = None,
        time_range: Optional[str] = None,
        page: int = 1,
        format: str = "json",
    ) -> SearchResponse:
        """Perform a search query."""
        start_time = time.perf_counter()

        params = {
            "q": query,
            "format": format,
            "pageno": page,
        }

        if categories:
            params["categories"] = categories
        elif settings.searxng_categories:
            params["categories"] = settings.searxng_categories

        if language:
            params["language"] = language
        elif settings.searxng_language:
            params["language"] = settings.searxng_language

        if safe_search is not None:
            params["safesearch"] = safe_search
        elif settings.searxng_safe_search:
            params["safesearch"] = settings.searxng_safe_search

        if time_range:
            params["time_range"] = time_range

        try:
            url = f"{self.base_url}/search"
            response = await self.client.get(url, params=params)
            response.raise_for_status()

            data = response.json()
            took_ms = int((time.perf_counter() - start_time) * 1000)

            results = []
            for r in data.get("results", []):
                results.append(SearchResult(
                    title=r.get("title", ""),
                    url=r.get("url", ""),
                    snippet=r.get("content", ""),
                    engine=r.get("engine", ""),
                    category=r.get("category", ""),
                    score=r.get("score", 0.0),
                    metadata={k: v for k, v in r.items() if k not in ["title", "url", "content", "engine", "category", "score"]},
                ))

            return SearchResponse(
                query=query,
                results=results,
                total_results=data.get("number_of_results", 0),
                took_ms=took_ms,
                engines=data.get("engines", []),
                categories=data.get("categories", []),
                suggestions=data.get("suggestions", []),
                corrections=data.get("corrections", []),
                success=True,
            )

        except Exception as e:
            logger.error(f"SearXNG search failed: {e}")
            return SearchResponse(
                query=query,
                results=[],
                total_results=0,
                took_ms=int((time.perf_counter() - start_time) * 1000),
                engines=[],
                categories=[],
                suggestions=[],
                corrections=[],
                success=False,
                error=str(e),
            )

    async def search_news(self, query: str, **kwargs) -> SearchResponse:
        """Search news category."""
        return await self.search(query, categories="news", **kwargs)

    async def search_images(self, query: str, **kwargs) -> SearchResponse:
        """Search images category."""
        return await self.search(query, categories="images", **kwargs)

    async def search_videos(self, query: str, **kwargs) -> SearchResponse:
        """Search videos category."""
        return await self.search(query, categories="videos", **kwargs)

    async def search_music(self, query: str, **kwargs) -> SearchResponse:
        """Search music category."""
        return await self.search(query, categories="music", **kwargs)

    async def search_files(self, query: str, **kwargs) -> SearchResponse:
        """Search files category."""
        return await self.search(query, categories="files", **kwargs)

    async def search_social(self, query: str, **kwargs) -> SearchResponse:
        """Search social media category."""
        return await self.search(query, categories="social media", **kwargs)

    async def search_it(self, query: str, **kwargs) -> SearchResponse:
        """Search IT category."""
        return await self.search(query, categories="it", **kwargs)

    async def search_science(self, query: str, **kwargs) -> SearchResponse:
        """Search science category."""
        return await self.search(query, categories="science", **kwargs)

    async def search_map(self, query: str, **kwargs) -> SearchResponse:
        """Search maps category."""
        return await self.search(query, categories="map", **kwargs)

    async def get_engines(self) -> List[Dict[str, Any]]:
        """Get list of available engines."""
        try:
            response = await self.client.get(f"{self.base_url}/engines.json")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"Failed to get engines: {e}")
            return []

    async def get_categories(self) -> List[Dict[str, Any]]:
        """Get list of available categories."""
        try:
            response = await self.client.get(f"{self.base_url}/categories.json")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"Failed to get categories: {e}")
            return []

    async def health_check(self) -> bool:
        """Check if SearXNG instance is healthy."""
        try:
            response = await self.client.get(f"{self.base_url}/healthz")
            return response.status_code == 200
        except Exception:
            return False


# Global client instance
searxng_client = SearXNGClient()
