"""Free search engine integrations with free APIs."""

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus, urlencode

import httpx

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class SearchResult:
    """Unified search result."""
    title: str
    url: str
    snippet: str
    source: str
    score: float = 0.0
    metadata: Dict[str, Any] = None

    def __post_init__(self):
        if self.metadata is None:
            self.metadata = {}


class FreeSearchEngine:
    """Base class for free search engines."""

    def __init__(self, name: str, rate_limit_rpm: int = 60):
        self.name = name
        self.rate_limit_rpm = rate_limit_rpm
        self.client = httpx.AsyncClient(timeout=30.0, follow_redirects=True)
        self._last_request = 0.0

    async def close(self):
        await self.client.aclose()

    async def _rate_limit(self):
        """Simple rate limiting."""
        elapsed = time.time() - self._last_request
        min_interval = 60.0 / self.rate_limit_rpm
        if elapsed < min_interval:
            await asyncio.sleep(min_interval - elapsed)
        self._last_request = time.time()

    async def search(self, query: str, max_results: int = 10) -> List[SearchResult]:
        """Search - to be implemented by subclasses."""
        raise NotImplementedError


class DuckDuckGoHTML(FreeSearchEngine):
    """DuckDuckGo HTML scraping (no API key needed)."""

    def __init__(self):
        super().__init__("duckduckgo", rate_limit_rpm=30)

    async def search(self, query: str, max_results: int = 10) -> List[SearchResult]:
        await self._rate_limit()
        
        url = "https://html.duckduckgo.com/html/"
        params = {"q": query, "kl": "us-en"}
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }

        try:
            resp = await self.client.post(url, data=params, headers=headers)
            resp.raise_for_status()
            
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(resp.text, "lxml")
            
            results = []
            for result in soup.select(".result")[:max_results]:
                title_el = result.select_one(".result__title")
                snippet_el = result.select_one(".result__snippet")
                url_el = result.select_one(".result__url")
                
                if title_el:
                    title = title_el.get_text(strip=True)
                    link = title_el.find("a")
                    result_url = link.get("href") if link else ""
                    snippet = snippet_el.get_text(strip=True) if snippet_el else ""
                    
                    if result_url and title:
                        results.append(SearchResult(
                            title=title,
                            url=result_url,
                            snippet=snippet,
                            source="duckduckgo",
                        ))
            
            return results
        except Exception as e:
            logger.error(f"DuckDuckGo search failed: {e}")
            return []


class BraveSearchAPI(FreeSearchEngine):
    """Brave Search API (free tier: 2000 queries/month)."""

    def __init__(self, api_key: Optional[str] = None):
        super().__init__("brave", rate_limit_rpm=20)
        self.api_key = api_key or os.getenv("BRAVE_SEARCH_API_KEY")
        self.base_url = "https://api.search.brave.com/res/v1/web/search"

    async def search(self, query: str, max_results: int = 10) -> List[SearchResult]:
        if not self.api_key:
            logger.warning("Brave API key not configured")
            return []
        
        await self._rate_limit()
        
        params = {
            "q": query,
            "count": min(max_results, 20),
            "search_lang": "en",
            "country": "US",
            "safesearch": "moderate",
        }
        headers = {
            "Accept": "application/json",
            "X-Subscription-Token": self.api_key,
        }

        try:
            resp = await self.client.get(self.base_url, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            
            results = []
            for item in data.get("web", {}).get("results", [])[:max_results]:
                results.append(SearchResult(
                    title=item.get("title", ""),
                    url=item.get("url", ""),
                    snippet=item.get("description", ""),
                    source="brave",
                    score=item.get("score", 0.0),
                    metadata={
                        "age": item.get("age"),
                        "language": item.get("language"),
                        "is_source_local": item.get("is_source_local"),
                        "is_source_news": item.get("is_source_news"),
                    },
                ))
            return results
        except Exception as e:
            logger.error(f"Brave search failed: {e}")
            return []


class GoogleCustomSearchAPI(FreeSearchEngine):
    """Google Custom Search API (free tier: 100 queries/day)."""

    def __init__(self, api_key: Optional[str] = None, cx: Optional[str] = None):
        super().__init__("google_cse", rate_limit_rpm=10)
        self.api_key = api_key or os.getenv("GOOGLE_CSE_API_KEY")
        self.cx = cx or os.getenv("GOOGLE_CSE_CX")
        self.base_url = "https://www.googleapis.com/customsearch/v1"

    async def search(self, query: str, max_results: int = 10) -> List[SearchResult]:
        if not self.api_key or not self.cx:
            logger.warning("Google CSE API key or CX not configured")
            return []
        
        await self._rate_limit()
        
        params = {
            "key": self.api_key,
            "cx": self.cx,
            "q": query,
            "num": min(max_results, 10),
            "safe": "active",
        }

        try:
            resp = await self.client.get(self.base_url, params=params)
            resp.raise_for_status()
            data = resp.json()
            
            results = []
            for item in data.get("items", [])[:max_results]:
                results.append(SearchResult(
                    title=item.get("title", ""),
                    url=item.get("link", ""),
                    snippet=item.get("snippet", ""),
                    source="google_cse",
                    metadata={
                        "display_link": item.get("displayLink"),
                        "formatted_url": item.get("formattedUrl"),
                        "pagemap": item.get("pagemap", {}),
                    },
                ))
            return results
        except Exception as e:
            logger.error(f"Google CSE search failed: {e}")
            return []


class BingWebSearchAPI(FreeSearchEngine):
    """Bing Web Search API (free tier: 1000 transactions/month)."""

    def __init__(self, api_key: Optional[str] = None):
        super().__init__("bing", rate_limit_rpm=20)
        self.api_key = api_key or os.getenv("BING_SEARCH_API_KEY")
        self.base_url = "https://api.bing.microsoft.com/v7.0/search"

    async def search(self, query: str, max_results: int = 10) -> List[SearchResult]:
        if not self.api_key:
            logger.warning("Bing API key not configured")
            return []
        
        await self._rate_limit()
        
        params = {
            "q": query,
            "count": min(max_results, 50),
            "mkt": "en-US",
            "safeSearch": "Moderate",
        }
        headers = {
            "Ocp-Apim-Subscription-Key": self.api_key,
        }

        try:
            resp = await self.client.get(self.base_url, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            
            results = []
            for item in data.get("webPages", {}).get("value", [])[:max_results]:
                results.append(SearchResult(
                    title=item.get("name", ""),
                    url=item.get("url", ""),
                    snippet=item.get("snippet", ""),
                    source="bing",
                    metadata={
                        "display_url": item.get("displayUrl"),
                        "date_last_crawled": item.get("dateLastCrawled"),
                        "language": item.get("language"),
                    },
                ))
            return results
        except Exception as e:
            logger.error(f"Bing search failed: {e}")
            return []


class SerpAPI(FreeSearchEngine):
    """SerpAPI (free tier: 100 searches/month)."""

    def __init__(self, api_key: Optional[str] = None):
        super().__init__("serpapi", rate_limit_rpm=10)
        self.api_key = api_key or os.getenv("SERPAPI_KEY")
        self.base_url = "https://serpapi.com/search"

    async def search(self, query: str, max_results: int = 10) -> List[SearchResult]:
        if not self.api_key:
            logger.warning("SerpAPI key not configured")
            return []
        
        await self._rate_limit()
        
        params = {
            "api_key": self.api_key,
            "q": query,
            "engine": "google",
            "num": min(max_results, 100),
            "hl": "en",
            "gl": "us",
        }

        try:
            resp = await self.client.get(self.base_url, params=params)
            resp.raise_for_status()
            data = resp.json()
            
            results = []
            for item in data.get("organic_results", [])[:max_results]:
                results.append(SearchResult(
                    title=item.get("title", ""),
                    url=item.get("link", ""),
                    snippet=item.get("snippet", ""),
                    source="serpapi",
                    score=item.get("position", 0),
                    metadata={
                        "position": item.get("position"),
                        "displayed_link": item.get("displayed_link"),
                        "rich_snippet": item.get("rich_snippet"),
                    },
                ))
            return results
        except Exception as e:
            logger.error(f"SerpAPI search failed: {e}")
            return []


class SearchEngineManager:
    """Manage multiple free search engines with fallbacks."""

    def __init__(self):
        self._engines: Dict[str, FreeSearchEngine] = {}
        self._default_order = [
            "duckduckgo",
            "brave",
            "google_cse",
            "bing",
            "serpapi",
        ]

    def add_engine(self, name: str, engine: FreeSearchEngine):
        """Add a search engine."""
        self._engines[name] = engine
        logger.info(f"Added search engine: {name}")

    def get_engine(self, name: str) -> Optional[FreeSearchEngine]:
        """Get engine by name."""
        return self._engines.get(name)

    def list_engines(self) -> List[Dict[str, Any]]:
        """List available engines with status."""
        return [
            {
                "name": name,
                "configured": engine is not None,
                "rate_limit_rpm": engine.rate_limit_rpm if engine else 0,
            }
            for name, engine in self._engines.items()
        ]

    async def search(
        self,
        query: str,
        engines: Optional[List[str]] = None,
        max_results: int = 10,
        deduplicate: bool = True,
    ) -> Dict[str, Any]:
        """Search across multiple engines with fallback."""
        engines = engines or self._default_order
        available = [e for e in engines if e in self._engines and self._engines[e]]
        
        if not available:
            return {
                "query": query,
                "results": [],
                "engines_used": [],
                "error": "No search engines configured",
            }

        all_results = []
        engines_used = []

        for engine_name in available:
            engine = self._engines[engine_name]
            try:
                results = await engine.search(query, max_results)
                if results:
                    all_results.extend(results)
                    engines_used.append(engine_name)
            except Exception as e:
                logger.warning(f"Engine {engine_name} failed: {e}")

        # Deduplicate by URL
        if deduplicate:
            seen = set()
            unique_results = []
            for r in all_results:
                if r.url not in seen:
                    seen.add(r.url)
                    unique_results.append(r)
            all_results = unique_results

        # Sort by score (if available) then by source priority
        source_priority = {name: i for i, name in enumerate(self._default_order)}
        all_results.sort(key=lambda r: (-r.score, source_priority.get(r.source, 999)))

        return {
            "query": query,
            "results": [
                {
                    "title": r.title,
                    "url": r.url,
                    "snippet": r.snippet,
                    "source": r.source,
                    "score": r.score,
                    "metadata": r.metadata,
                }
                for r in all_results[:max_results]
            ],
            "total_results": len(all_results),
            "engines_used": engines_used,
        }

    async def close_all(self):
        """Close all engine clients."""
        for engine in self._engines.values():
            await engine.close()


# Global search engine manager
search_engine_manager = SearchEngineManager()

# Initialize default engines
def init_default_engines():
    """Initialize all available free search engines."""
    search_engine_manager.add_engine("duckduckgo", DuckDuckGoHTML())
    search_engine_manager.add_engine("brave", BraveSearchAPI())
    search_engine_manager.add_engine("google_cse", GoogleCustomSearchAPI())
    search_engine_manager.add_engine("bing", BingWebSearchAPI())
    search_engine_manager.add_engine("serpapi", SerpAPI())
