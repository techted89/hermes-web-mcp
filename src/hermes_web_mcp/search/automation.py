"""Search engine automation workflows for major search engines."""

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Callable
from urllib.parse import quote_plus, urlencode, urlparse

from playwright.async_api import Page, Locator

from ..browser.manager import browser_manager
from ..browser.actions import BrowserAction, BrowserActionType, execute_browser_steps
from ..config import settings
from .free_engines import (
    search_engine_manager,
    SearchEngineManager,
    DuckDuckGoHTML,
    BraveSearchAPI,
    GoogleCustomSearchAPI,
    BingWebSearchAPI,
    SerpAPI,
    SearchResult,
)
from ..utils import rate_limit_manager, cache_manager

logger = logging.getLogger(__name__)


@dataclass
class SearchEngineConfig:
    """Configuration for a search engine."""
    name: str
    base_url: str
    search_path: str
    query_param: str = "q"
    result_selectors: Dict[str, str] = field(default_factory=dict)
    pagination: Dict[str, Any] = field(default_factory=dict)
    requires_js: bool = False
    rate_limit_rpm: int = 30
    headers: Dict[str, str] = field(default_factory=dict)
    cookies: Dict[str, str] = field(default_factory=dict)


# Predefined search engine configurations
SEARCH_ENGINES = {
    "google": SearchEngineConfig(
        name="google",
        base_url="https://www.google.com",
        search_path="/search",
        query_param="q",
        result_selectors={
            "container": "div.g",
            "title": "h3",
            "url": "a[href]",
            "snippet": "div.VwiC3b, div.s3v9rd, span.aCOpRe",
        },
        pagination={"param": "start", "per_page": 10},
        requires_js=False,
        rate_limit_rpm=20,
    ),
    "bing": SearchEngineConfig(
        name="bing",
        base_url="https://www.bing.com",
        search_path="/search",
        query_param="q",
        result_selectors={
            "container": "li.b_algo",
            "title": "h2 a",
            "url": "h2 a",
            "snippet": "p.b_caption, div.b_caption p",
        },
        pagination={"param": "first", "per_page": 10},
        requires_js=False,
        rate_limit_rpm=20,
    ),
    "duckduckgo": SearchEngineConfig(
        name="duckduckgo",
        base_url="https://html.duckduckgo.com",
        search_path="/html/",
        query_param="q",
        result_selectors={
            "container": ".result",
            "title": ".result__title",
            "url": ".result__title a",
            "snippet": ".result__snippet",
        },
        pagination={"param": "s", "per_page": 50},
        requires_js=False,
        rate_limit_rpm=30,
    ),
    "yahoo": SearchEngineConfig(
        name="yahoo",
        base_url="https://search.yahoo.com",
        search_path="/search",
        query_param="p",
        result_selectors={
            "container": "div.algo",
            "title": "h3 a",
            "url": "h3 a",
            "snippet": ".compText, .compText a",
        },
        pagination={"param": "b", "per_page": 10},
        requires_js=False,
        rate_limit_rpm=20,
    ),
    "startpage": SearchEngineConfig(
        name="startpage",
        base_url="https://www.startpage.com",
        search_path="/sp/search",
        query_param="q",
        result_selectors={
            "container": ".w-gl__result",
            "title": ".w-gl__result-title a",
            "url": ".w-gl__result-title a",
            "snippet": ".w-gl__description",
        },
        pagination={"param": "page", "per_page": 10},
        requires_js=True,
        rate_limit_rpm=15,
    ),
    "searxng": SearchEngineConfig(
        name="searxng",
        base_url="",  # Set via config
        search_path="/search",
        query_param="q",
        result_selectors={
            "container": ".result",
            "title": "h3 a, .result-title a",
            "url": "h3 a, .result-title a",
            "snippet": ".result-snippet, .result-content",
        },
        pagination={"param": "pageno", "per_page": 10},
        requires_js=False,
        rate_limit_rpm=60,
    ),
    "brave": SearchEngineConfig(
        name="brave",
        base_url="https://search.brave.com",
        search_path="/search",
        query_param="q",
        result_selectors={
            "container": ".snippet",
            "title": ".snippet-title a, h3 a",
            "url": ".snippet-title a, h3 a",
            "snippet": ".snippet-description",
        },
        pagination={"param": "offset", "per_page": 10},
        requires_js=True,
        rate_limit_rpm=20,
    ),
}


@dataclass
class SearchWorkflowStep:
    """A step in a search automation workflow."""
    engine: str
    query: str
    params: Dict[str, str] = field(default_factory=dict)
    max_results: int = 10
    extract_snippets: bool = True
    follow_links: bool = False
    link_selector: Optional[str] = None
    wait_after: float = 1.0


@dataclass
class SearchWorkflowResult:
    """Result of a search workflow."""
    engine: str
    query: str
    results: List[SearchResult]
    total_found: int
    page: int
    took_ms: int
    error: Optional[str] = None


class SearchAutomation:
    """Automate search across multiple engines with browser."""

    def __init__(self):
        self._engine_configs = SEARCH_ENGINES.copy()
        self._custom_configs: Dict[str, SearchEngineConfig] = {}

    def add_engine(self, config: SearchEngineConfig) -> None:
        """Add or override a search engine configuration."""
        self._engine_configs[config.name] = config
        logger.info(f"Added search engine config: {config.name}")

    def get_engine(self, name: str) -> Optional[SearchEngineConfig]:
        """Get engine configuration."""
        return self._engine_configs.get(name)

    def list_engines(self) -> List[str]:
        """List available engine names."""
        return list(self._engine_configs.keys())

    async def search_single(
        self,
        engine_name: str,
        query: str,
        max_results: int = 10,
        page: int = 1,
        session_id: Optional[str] = None,
        custom_selectors: Optional[Dict[str, str]] = None,
    ) -> SearchWorkflowResult:
        """Search a single engine using browser automation."""
        start_time = time.time()
        config = self._engine_configs.get(engine_name)
        
        if not config:
            return SearchWorkflowResult(
                engine=engine_name,
                query=query,
                results=[],
                total_found=0,
                page=page,
                took_ms=0,
                error=f"Unknown engine: {engine_name}",
            )

        # Rate limit
        await rate_limit_manager.wait_for(f"search_{engine_name}")

        # Build search URL
        base_url = config.base_url or settings.searxng_url
        if engine_name == "searxng" and not config.base_url:
            base_url = settings.searxng_url
        
        search_url = f"{base_url}{config.search_path}"
        params = {config.query_param: query}
        params.update(config.pagination.get("params", {}))
        
        # Add pagination
        per_page = config.pagination.get("per_page", 10)
        if page > 1:
            pag_param = config.pagination.get("param", "start")
            params[pag_param] = (page - 1) * per_page

        search_url += "?" + urlencode(params)

        async with browser_manager.get_page(session_id) as page_obj:
            try:
                # Navigate
                wait_until = "networkidle" if config.requires_js else "domcontentloaded"
                await page_obj.goto(search_url, wait_until=wait_until, timeout=settings.browser_timeout_ms)

                # Wait for results
                container_sel = custom_selectors.get("container", config.result_selectors["container"])
                await page_obj.wait_for_selector(container_sel, timeout=settings.extract_timeout_ms)

                # Extract results
                results = await self._extract_results(
                    page_obj,
                    config,
                    max_results,
                    custom_selectors,
                )

                return SearchWorkflowResult(
                    engine=engine_name,
                    query=query,
                    results=results,
                    total_found=len(results),
                    page=page,
                    took_ms=int((time.time() - start_time) * 1000),
                )

            except Exception as e:
                logger.error(f"Search failed for {engine_name}: {e}")
                return SearchWorkflowResult(
                    engine=engine_name,
                    query=query,
                    results=[],
                    total_found=0,
                    page=page,
                    took_ms=int((time.time() - start_time) * 1000),
                    error=str(e),
                )

    async def _extract_results(
        self,
        page: Page,
        config: SearchEngineConfig,
        max_results: int,
        custom_selectors: Optional[Dict[str, str]] = None,
    ) -> List[SearchResult]:
        """Extract search results from page."""
        selectors = {**config.result_selectors, **(custom_selectors or {})}

        results = await page.evaluate(f"""
            () => {{
                const containers = document.querySelectorAll('{selectors["container"]}');
                const results = [];
                const max = {max_results};
                
                for (let i = 0; i < Math.min(containers.length, max); i++) {{
                    const container = containers[i];
                    
                    // Title
                    let title = '';
                    const titleEl = container.querySelector('{selectors["title"]}');
                    if (titleEl) title = titleEl.innerText.trim();
                    
                    // URL
                    let url = '';
                    const urlEl = container.querySelector('{selectors["url"]}');
                    if (urlEl) url = urlEl.href || urlEl.getAttribute('href') || '';
                    
                    // Snippet
                    let snippet = '';
                    const snippetEl = container.querySelector('{selectors["snippet"]}');
                    if (snippetEl) snippet = snippetEl.innerText.trim();
                    
                    if (title && url) {{
                        results.push({{title, url, snippet}});
                    }}
                }}
                return results;
            }}
        """)

        return [
            SearchResult(
                title=r["title"],
                url=r["url"],
                snippet=r["snippet"],
                source=config.name,
            )
            for r in results
        ]

    async def search_multi_engine(
        self,
        query: str,
        engines: Optional[List[str]] = None,
        max_results_per_engine: int = 10,
        session_id: Optional[str] = None,
        deduplicate: bool = True,
    ) -> List[SearchWorkflowResult]:
        """Search across multiple engines in parallel."""
        engines = engines or ["duckduckgo", "bing", "google"]
        available = [e for e in engines if e in self._engine_configs]

        tasks = [
            self.search_single(
                engine,
                query,
                max_results_per_engine,
                session_id=session_id,
            )
            for engine in available
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)

        processed = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                processed.append(SearchWorkflowResult(
                    engine=available[i],
                    query=query,
                    results=[],
                    total_found=0,
                    page=1,
                    took_ms=0,
                    error=str(result),
                ))
            else:
                processed.append(result)

        # Deduplicate across engines
        if deduplicate:
            seen = set()
            for result in processed:
                unique = []
                for r in result.results:
                    if r.url not in seen:
                        seen.add(r.url)
                        unique.append(r)
                result.results = unique
                result.total_found = len(unique)

        return processed

    async def run_workflow(
        self,
        steps: List[SearchWorkflowStep],
        session_id: Optional[str] = None,
        stop_on_error: bool = True,
    ) -> List[SearchWorkflowResult]:
        """Run a multi-step search workflow."""
        results = []

        for step in steps:
            # Substitute variables in query
            query = step.query
            for prev_result in results:
                # Could add variable substitution here
                pass

            result = await self.search_single(
                step.engine,
                query,
                step.max_results,
                session_id=session_id,
            )
            results.append(result)

            if result.error and stop_on_error:
                logger.warning(f"Workflow stopped at step {step.engine}: {result.error}")
                break

            if step.wait_after > 0:
                await asyncio.sleep(step.wait_after)

            # Follow links if requested
            if step.follow_links and step.link_selector and result.results:
                follow_results = await self._follow_links(
                    result.results[:5],  # Limit to first 5
                    step.link_selector,
                    session_id,
                )
                # Could merge follow_results into workflow

        return results

    async def _follow_links(
        self,
        results: List[SearchResult],
        link_selector: str,
        session_id: Optional[str],
    ) -> List[Dict[str, Any]]:
        """Follow links from search results and extract content."""
        followed = []
        for result in results:
            async with browser_manager.get_page(session_id) as page:
                try:
                    await page.goto(result.url, wait_until="networkidle")
                    await page.wait_for_selector(link_selector, timeout=10000)
                    
                    content = await page.evaluate(f"""
                        () => {{
                            const el = document.querySelector('{link_selector}');
                            return el ? el.innerText : '';
                        }}
                    """)
                    followed.append({
                        "source_url": result.url,
                        "source_title": result.title,
                        "extracted": content[:5000],
                    })
                except Exception as e:
                    followed.append({
                        "source_url": result.url,
                        "error": str(e),
                    })
        return followed

    async def search_with_pagination(
        self,
        engine: str,
        query: str,
        max_pages: int = 3,
        max_results_per_page: int = 10,
        session_id: Optional[str] = None,
    ) -> List[SearchWorkflowResult]:
        """Search with automatic pagination."""
        all_results = []

        for page_num in range(1, max_pages + 1):
            result = await self.search_single(
                engine,
                query,
                max_results_per_page,
                page=page_num,
                session_id=session_id,
            )
            all_results.append(result)

            if result.error or not result.results:
                break

            await asyncio.sleep(1)  # Be nice to the search engine

        return all_results


# API-based search (using free APIs)
class APISearchAutomation:
    """Search using free APIs without browser."""

    def __init__(self):
        self.manager = search_engine_manager

    async def search(
        self,
        query: str,
        engines: Optional[List[str]] = None,
        max_results: int = 10,
        deduplicate: bool = True,
    ) -> Dict[str, Any]:
        """Search using free APIs."""
        return await self.manager.search(
            query=query,
            engines=engines,
            max_results=max_results,
            deduplicate=deduplicate,
        )

    async def search_single_api(
        self,
        engine: str,
        query: str,
        max_results: int = 10,
    ) -> List[SearchResult]:
        """Search a single API engine."""
        eng = self.manager.get_engine(engine)
        if not eng:
            return []
        return await eng.search(query, max_results)

    def get_available_apis(self) -> List[Dict[str, Any]]:
        """List available API engines."""
        return self.manager.list_engines()


# Global instances
search_automation = SearchAutomation()
api_search_automation = APISearchAutomation()


# High-level workflow builders
class SearchWorkflowBuilder:
    """Build complex search workflows."""

    def __init__(self):
        self.steps: List[SearchWorkflowStep] = []

    def search(
        self,
        engine: str,
        query: str,
        max_results: int = 10,
        **kwargs,
    ) -> "SearchWorkflowBuilder":
        """Add a search step."""
        self.steps.append(SearchWorkflowStep(
            engine=engine,
            query=query,
            max_results=max_results,
            **kwargs,
        ))
        return self

    def google(self, query: str, max_results: int = 10) -> "SearchWorkflowBuilder":
        return self.search("google", query, max_results)

    def bing(self, query: str, max_results: int = 10) -> "SearchWorkflowBuilder":
        return self.search("bing", query, max_results)

    def duckduckgo(self, query: str, max_results: int = 10) -> "SearchWorkflowBuilder":
        return self.search("duckduckgo", query, max_results)

    def searxng(self, query: str, max_results: int = 10) -> "SearchWorkflowBuilder":
        return self.search("searxng", query, max_results)

    def follow_links(self, selector: str, max_links: int = 5) -> "SearchWorkflowBuilder":
        """Add link following to last step."""
        if self.steps:
            self.steps[-1].follow_links = True
            self.steps[-1].link_selector = selector
        return self

    def wait(self, seconds: float) -> "SearchWorkflowBuilder":
        """Add wait to last step."""
        if self.steps:
            self.steps[-1].wait_after = seconds
        return self

    def build(self) -> List[SearchWorkflowStep]:
        return self.steps

    async def execute(
        self,
        session_id: Optional[str] = None,
        stop_on_error: bool = True,
    ) -> List[SearchWorkflowResult]:
        """Execute the workflow."""
        return await search_automation.run_workflow(
            self.steps,
            session_id=session_id,
            stop_on_error=stop_on_error,
        )


def create_workflow() -> SearchWorkflowBuilder:
    """Create a new search workflow builder."""
    return SearchWorkflowBuilder()
