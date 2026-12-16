"""Advanced search engine automation with Camoufox - unlimited search without API keys."""

import asyncio
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Callable, Awaitable, Set
from urllib.parse import quote_plus, urlencode, urlparse, parse_qs

from playwright.async_api import Page, BrowserContext, Locator, TimeoutError as PlaywrightTimeoutError

from ..browser.manager import browser_manager
from ..browser.actions import BrowserAction, BrowserActionType, execute_browser_steps
from ..config import settings
from ..utils import rate_limit_manager, cache_manager

logger = logging.getLogger(__name__)


@dataclass
class SearchEngineScript:
    """Pre-built automation script for a search engine."""
    engine_id: str
    name: str
    base_url: str
    search_path: str
    query_param: str
    wait_for_selector: str
    result_container_selector: str
    result_selectors: Dict[str, str]  # title, url, snippet, metadata
    pagination_selector: Optional[str] = None
    pagination_type: str = "next_button"  # next_button, infinite_scroll, page_numbers
    max_pages: int = 3
    custom_steps: List[Dict[str, Any]] = field(default_factory=list)
    rate_limit_rpm: int = 20
    requires_consent: bool = False
    consent_selectors: List[str] = field(default_factory=list)
    blocked_selectors: List[str] = field(default_factory=list)  # Ads, etc.


@dataclass
class SearchEngineResult:
    """Result from a single search engine."""
    engine_id: str
    engine_name: str
    query: str
    page: int
    results: List[Dict[str, Any]]
    total_found: int
    took_ms: int
    success: bool
    error: Optional[str] = None
    raw_html: str = ""


@dataclass
class CombinedSearchResult:
    """Combined results from all engines."""
    query: str
    engines_used: List[str]
    total_queries: int
    successful_engines: int
    failed_engines: int
    total_raw_results: int
    unique_results: int
    results_by_engine: Dict[str, List[Dict[str, Any]]]
    link_tree: Dict[str, Any]
    structured_context: str
    aggregated_results: List[Dict[str, Any]]
    took_ms: int
    errors: List[str]


# Pre-built search engine scripts
SEARCH_ENGINE_SCRIPTS = {
    "google": SearchEngineScript(
        engine_id="google",
        name="Google",
        base_url="https://www.google.com",
        search_path="/search",
        query_param="q",
        wait_for_selector="#search",
        result_container_selector="div.g",
        result_selectors={
            "title": "h3",
            "url": "a[href]",
            "snippet": "div.VwiC3b, div.s3v9rd, span.aCOpRe, div[style*='-webkit-line-clamp']",
            "metadata": "div.kp-header, div.g-blk",
        },
        pagination_selector="#pnnext, a[aria-label='Next']",
        pagination_type="next_button",
        max_pages=3,
        rate_limit_rpm=15,
        requires_consent=True,
        consent_selectors=["button[id*='accept'], button:has-text('Accept'), button:has-text('I agree')"],
        blocked_selectors=["div.uEierd", "div[data-text-ad]", "div.commercial-unit"],
        custom_steps=[
            {"action": "wait", "value": "1000"},
        ],
    ),
    "bing": SearchEngineScript(
        engine_id="bing",
        name="Bing",
        base_url="https://www.bing.com",
        search_path="/search",
        query_param="q",
        wait_for_selector="#b_results",
        result_container_selector="li.b_algo",
        result_selectors={
            "title": "h2 a",
            "url": "h2 a",
            "snippet": "p.b_caption, div.b_caption p, div.b_snippet",
            "metadata": "cite, div.b_attribution",
        },
        pagination_selector="a[aria-label='Next page'], .sb_pagN",
        pagination_type="next_button",
        max_pages=3,
        rate_limit_rpm=20,
        requires_consent=False,
    ),
    "duckduckgo": SearchEngineScript(
        engine_id="duckduckgo",
        name="DuckDuckGo",
        base_url="https://html.duckduckgo.com",
        search_path="/html/",
        query_param="q",
        wait_for_selector=".results",
        result_container_selector=".result",
        result_selectors={
            "title": ".result__title",
            "url": ".result__title a",
            "snippet": ".result__snippet",
            "metadata": ".result__url",
        },
        pagination_selector=".result__more a, input[value='Next']",
        pagination_type="next_button",
        max_pages=3,
        rate_limit_rpm=30,
        requires_consent=False,
    ),
    "brave": SearchEngineScript(
        engine_id="brave",
        name="Brave Search",
        base_url="https://search.brave.com",
        search_path="/search",
        query_param="q",
        wait_for_selector="#results",
        result_container_selector=".snippet, .result",
        result_selectors={
            "title": ".snippet-title a, h3 a, .title a",
            "url": ".snippet-title a, h3 a, .title a",
            "snippet": ".snippet-description, .description, .snippet-text",
            "metadata": ".snippet-url, .url, cite",
        },
        pagination_selector="a[rel='next'], .pagination-next",
        pagination_type="next_button",
        max_pages=3,
        rate_limit_rpm=20,
        requires_consent=False,
    ),
    "yahoo": SearchEngineScript(
        engine_id="yahoo",
        name="Yahoo",
        base_url="https://search.yahoo.com",
        search_path="/search",
        query_param="p",
        wait_for_selector="#main",
        result_container_selector="div.algo, .dd.algo",
        result_selectors={
            "title": "h3 a, h3.title a",
            "url": "h3 a, h3.title a",
            "snippet": ".compText, .compText a, .algo-snippet",
            "metadata": ".fz-ms, .fc-2nd",
        },
        pagination_selector=".next a, a.next",
        pagination_type="next_button",
        max_pages=3,
        rate_limit_rpm=20,
        requires_consent=True,
        consent_selectors=["button[name='agree'], button:has-text('Accept')"],
    ),
    "startpage": SearchEngineScript(
        engine_id="startpage",
        name="Startpage",
        base_url="https://www.startpage.com",
        search_path="/sp/search",
        query_param="q",
        wait_for_selector=".w-gl__results",
        result_container_selector=".w-gl__result",
        result_selectors={
            "title": ".w-gl__result-title a",
            "url": ".w-gl__result-title a",
            "snippet": ".w-gl__description, .w-gl__snippet",
            "metadata": ".w-gl__url",
        },
        pagination_selector="a[aria-label='Next page']",
        pagination_type="next_button",
        max_pages=3,
        rate_limit_rpm=15,
        requires_consent=False,
    ),
    "searxng": SearchEngineScript(
        engine_id="searxng",
        name="SearXNG",
        base_url="",  # Set via config
        search_path="/search",
        query_param="q",
        wait_for_selector=".results",
        result_container_selector=".result",
        result_selectors={
            "title": "h3 a, .result-title a",
            "url": "h3 a, .result-title a",
            "snippet": ".result-snippet, .result-content, p",
            "metadata": ".result-url, .engine",
        },
        pagination_selector="a[rel='next'], .pagination a.next",
        pagination_type="next_button",
        max_pages=3,
        rate_limit_rpm=60,
        requires_consent=False,
    ),
    "qwant": SearchEngineScript(
        engine_id="qwant",
        name="Qwant",
        base_url="https://www.qwant.com",
        search_path="/",
        query_param="q",
        wait_for_selector=".results",
        result_container_selector=".result",
        result_selectors={
            "title": ".result__title a, h3 a",
            "url": ".result__title a, h3 a",
            "snippet": ".result__desc, .result__snippet",
            "metadata": ".result__url, .result__domain",
        },
        pagination_selector="button:has-text('More results'), .load-more",
        pagination_type="next_button",
        max_pages=3,
        rate_limit_rpm=20,
        requires_consent=True,
        consent_selectors=["button:has-text('Accept'), button[id*='accept']"],
    ),
    "mojeek": SearchEngineScript(
        engine_id="mojeek",
        name="Mojeek",
        base_url="https://www.mojeek.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".results",
        result_container_selector=".result",
        result_selectors={
            "title": ".title a",
            "url": ".title a",
            "snippet": ".desc, .snippet",
            "metadata": ".url",
        },
        pagination_selector="a.next, .pagination a:last-child",
        pagination_type="next_button",
        max_pages=3,
        rate_limit_rpm=30,
        requires_consent=False,
    ),
    "gibiru": SearchEngineScript(
        engine_id="gibiru",
        name="Gibiru",
        base_url="https://gibiru.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".results",
        result_container_selector=".result",
        result_selectors={
            "title": "h3 a, .title a",
            "url": "h3 a, .title a",
            "snippet": ".snippet, .desc",
            "metadata": ".url, cite",
        },
        pagination_selector="a.next, .pagination .next",
        pagination_type="next_button",
        max_pages=3,
        rate_limit_rpm=20,
        requires_consent=False,
    ),
}


class SearchEngineAutomator:
    """Automates search across multiple engines using Camoufox."""

    def __init__(self):
        self.scripts = SEARCH_ENGINE_SCRIPTS.copy()
        self._semaphore: Optional[asyncio.Semaphore] = None
        self._active_browsers: Dict[str, BrowserContext] = {}

    def add_script(self, script: SearchEngineScript) -> None:
        """Add or override a search engine script."""
        self.scripts[script.engine_id] = script
        logger.info(f"Added search engine script: {script.name}")

    def get_script(self, engine_id: str) -> Optional[SearchEngineScript]:
        """Get script for engine."""
        return self.scripts.get(engine_id)

    def list_engines(self) -> List[Dict[str, Any]]:
        """List available engines."""
        return [
            {
                "engine_id": script.engine_id,
                "name": script.name,
                "base_url": script.base_url,
                "rate_limit_rpm": script.rate_limit_rpm,
                "max_pages": script.max_pages,
                "requires_consent": script.requires_consent,
            }
            for script in self.scripts.values()
        ]

    async def search_single_engine(
        self,
        engine_id: str,
        query: str,
        max_pages: Optional[int] = None,
        max_results_per_page: int = 10,
        session_id: Optional[str] = None,
        custom_selectors: Optional[Dict[str, str]] = None,
    ) -> SearchEngineResult:
        """Search a single engine using browser automation."""
        script = self.scripts.get(engine_id)
        if not script:
            return SearchEngineResult(
                engine_id=engine_id,
                engine_name=engine_id,
                query=query,
                page=1,
                results=[],
                total_found=0,
                took_ms=0,
                success=False,
                error=f"Unknown engine: {engine_id}",
            )

        start_time = time.time()
        max_p = max_pages or script.max_pages
        all_results = []
        errors = []

        # Rate limit
        await rate_limit_manager.wait_for(f"search_{engine_id}")

        async with browser_manager.get_page(session_id) as page:
            try:
                for page_num in range(1, max_p + 1):
                    # Build search URL
                    base_url = script.base_url
                    if engine_id == "searxng" and not base_url:
                        base_url = settings.searxng_url
                    
                    if page_num == 1:
                        search_url = f"{base_url}{script.search_path}?{script.query_param}={quote_plus(query)}"
                    else:
                        # For pagination, we'll click next button instead
                        pass

                    if page_num == 1:
                        await page.goto(search_url, wait_until="networkidle", timeout=settings.browser_timeout_ms)
                        
                        # Handle consent if needed
                        if script.requires_consent:
                            await self._handle_consent(page, script.consent_selectors)
                    
                    # Wait for results
                    await page.wait_for_selector(script.wait_for_selector, timeout=settings.extract_timeout_ms)
                    
                    # Remove blocked elements (ads, etc.)
                    if script.blocked_selectors:
                        for selector in script.blocked_selectors:
                            try:
                                await page.eval_on_selector_all(selector, "elements => elements.forEach(e => e.remove())")
                            except Exception:
                                pass

                    # Extract results from current page
                    page_results = await self._extract_results(page, script, custom_selectors, max_results_per_page)
                    all_results.extend(page_results)

                    # Check if we should continue to next page
                    if page_num < max_p:
                        next_clicked = await self._click_next_page(page, script)
                        if not next_clicked:
                            break
                        await asyncio.sleep(2)  # Be nice

            except Exception as e:
                logger.error(f"Search failed for {engine_id}: {e}")
                errors.append(str(e))

        took_ms = int((time.time() - start_time) * 1000)

        return SearchEngineResult(
            engine_id=engine_id,
            engine_name=script.name,
            query=query,
            page=1,
            results=all_results,
            total_found=len(all_results),
            took_ms=took_ms,
            success=len(errors) == 0,
            error="; ".join(errors) if errors else None,
        )

    async def _handle_consent(self, page: Page, selectors: List[str]) -> None:
        """Handle cookie consent dialogs."""
        for selector in selectors:
            try:
                await page.wait_for_selector(selector, timeout=3000)
                await page.click(selector, timeout=3000)
                await asyncio.sleep(1)
                break
            except Exception:
                continue

    async def _extract_results(
        self,
        page: Page,
        script: SearchEngineScript,
        custom_selectors: Optional[Dict[str, str]],
        max_results: int,
    ) -> List[Dict[str, Any]]:
        """Extract search results from page."""
        selectors = {**script.result_selectors, **(custom_selectors or {})}
        container = selectors.get("container", script.result_container_selector)

        results = await page.evaluate(f"""
            () => {{
                const containers = document.querySelectorAll('{container}');
                const results = [];
                const max = {max_results};
                
                for (let i = 0; i < Math.min(containers.length, max); i++) {{
                    const container = containers[i];
                    
                    // Title
                    let title = '';
                    const titleEl = container.querySelector('{selectors.get("title", "")}');
                    if (titleEl) title = titleEl.innerText.trim();
                    
                    // URL
                    let url = '';
                    const urlEl = container.querySelector('{selectors.get("url", "")}');
                    if (urlEl) url = urlEl.href || urlEl.getAttribute('href') || '';
                    
                    // Snippet
                    let snippet = '';
                    const snippetEl = container.querySelector('{selectors.get("snippet", "")}');
                    if (snippetEl) snippet = snippetEl.innerText.trim();
                    
                    // Metadata
                    let metadata = '';
                    const metaEl = container.querySelector('{selectors.get("metadata", "")}');
                    if (metaEl) metadata = metaEl.innerText.trim();
                    
                    if (title && url) {{
                        results.push({{title, url, snippet, metadata}});
                    }}
                }}
                return results;
            }}
        """)

        return results

    async def _click_next_page(self, page: Page, script: SearchEngineScript) -> bool:
        """Click next page button."""
        if not script.pagination_selector:
            return False

        try:
            # Try multiple selectors
            selectors = script.pagination_selector.split(", ")
            for selector in selectors:
                try:
                    await page.wait_for_selector(selector.strip(), timeout=5000)
                    await page.click(selector.strip(), timeout=5000)
                    await page.wait_for_load_state("networkidle", timeout=15000)
                    return True
                except Exception:
                    continue
            return False
        except Exception:
            return False


class MultiAgentSearchOrchestrator:
    """Orchestrates multi-agent search workflows."""

    def __init__(self):
        self.automator = SearchEngineAutomator()
        self._workflow_callbacks: Dict[str, List[Callable]] = {}

    async def search_all_engines(
        self,
        query: str,
        engines: Optional[List[str]] = None,
        max_pages: int = 2,
        max_results_per_page: int = 10,
        max_concurrent: int = 5,
        session_id: Optional[str] = None,
    ) -> CombinedSearchResult:
        """Search across all specified engines concurrently."""
        engines = engines or list(self.automator.scripts.keys())
        available = [e for e in engines if e in self.automator.scripts]
        
        start_time = time.time()
        semaphore = asyncio.Semaphore(max_concurrent)
        errors = []

        async def search_with_semaphore(engine_id: str) -> SearchEngineResult:
            async with semaphore:
                return await self.automator.search_single_engine(
                    engine_id, query, max_pages, max_results_per_page, session_id
                )

        # Execute all searches concurrently
        tasks = [search_with_semaphore(e) for e in available]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Process results
        successful = 0
        failed = 0
        results_by_engine = {}
        all_raw_results = []

        for i, result in enumerate(results):
            engine = available[i]
            if isinstance(result, Exception):
                failed += 1
                errors.append(f"{engine}: {str(result)}")
                results_by_engine[engine] = []
            elif result.success:
                successful += 1
                results_by_engine[engine] = result.results
                all_raw_results.extend(result.results)
            else:
                failed += 1
                errors.append(f"{engine}: {result.error}")
                results_by_engine[engine] = []

        # Build link tree
        link_tree = self._build_link_tree(all_raw_results)

        # Build structured context
        structured_context = self._build_structured_context(query, results_by_engine, link_tree)

        # Aggregate and deduplicate
        aggregated = self._aggregate_results(all_raw_results)

        took_ms = int((time.time() - start_time) * 1000)

        return CombinedSearchResult(
            query=query,
            engines_used=available,
            total_queries=len(available),
            successful_engines=successful,
            failed_engines=failed,
            total_raw_results=len(all_raw_results),
            unique_results=len(aggregated),
            results_by_engine=results_by_engine,
            link_tree=link_tree,
            structured_context=structured_context,
            aggregated_results=aggregated,
            took_ms=took_ms,
            errors=errors,
        )

    def _build_link_tree(self, results: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Build a hierarchical link tree from results."""
        tree = {"root": {"name": "Search Results", "children": {}}}
        
        # Group by domain
        domains = {}
        for r in results:
            try:
                domain = urlparse(r.get("url", "")).netloc.replace("www.", "")
                if domain not in domains:
                    domains[domain] = {"name": domain, "children": {}, "results": []}
                domains[domain]["results"].append(r)
            except Exception:
                if "other" not in domains:
                    domains["other"] = {"name": "Other", "children": {}, "results": []}
                domains["other"]["results"].append(r)

        # Build tree structure
        for domain, data in domains.items():
            tree["root"]["children"][domain] = {
                "name": domain,
                "type": "domain",
                "result_count": len(data["results"]),
                "children": {},
                "results": [
                    {
                        "title": r.get("title", ""),
                        "url": r.get("url", ""),
                        "snippet": r.get("snippet", "")[:200],
                        "source_engine": r.get("source_engine", ""),
                    }
                    for r in data["results"]
                ],
            }

        return tree

    def _build_structured_context(
        self,
        query: str,
        results_by_engine: Dict[str, List[Dict]],
        link_tree: Dict,
    ) -> str:
        """Build structured context for LLM consumption."""
        lines = [
            f"# Multi-Engine Search Results for: {query}",
            f"## Engines Queried: {len(results_by_engine)}",
            "",
        ]

        for engine, results in results_by_engine.items():
            if not results:
                lines.append(f"### {engine.upper()}: No results")
                continue

            lines.append(f"### {engine.upper()} ({len(results)} results)")
            for i, r in enumerate(results[:10], 1):
                lines.append(f"{i}. **{r.get('title', 'No title')}**")
                lines.append(f"   URL: {r.get('url', '')}")
                lines.append(f"   Snippet: {r.get('snippet', '')[:300]}")
                if r.get("metadata"):
                    lines.append(f"   Metadata: {r.get('metadata')}")
                lines.append("")

        # Add link tree summary
        lines.append("## Link Tree (by Domain)")
        for domain, data in link_tree.get("root", {}).get("children", {}).items():
            lines.append(f"- **{domain}**: {data.get('result_count', 0)} results")
            for r in data.get("results", [])[:3]:
                lines.append(f"  - {r.get('title', '')[:80]}")

        return "\n".join(lines)

    def _aggregate_results(self, results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Aggregate and deduplicate results."""
        seen = set()
        unique = []
        
        for r in results:
            url = r.get("url", "")
            if url and url not in seen:
                seen.add(url)
                unique.append(r)

        # Sort by relevance signals
        for r in unique:
            r["_score"] = 0
            # Boost for title match
            # Could add more sophisticated scoring here

        unique.sort(key=lambda x: -x.get("_score", 0))
        return unique


# Global instances
search_engine_automator = SearchEngineAutomator()
multi_agent_orchestrator = MultiAgentSearchOrchestrator()


# Quick instruction templates
QUICK_TEMPLATES = {
    "research": {
        "name": "Deep Research",
        "description": "Comprehensive multi-engine research with link tree",
        "engines": ["google", "bing", "duckduckgo", "brave", "startpage"],
        "max_pages": 3,
        "max_results_per_page": 10,
    },
    "quick": {
        "name": "Quick Search",
        "description": "Fast search across top engines",
        "engines": ["duckduckgo", "brave", "startpage"],
        "max_pages": 1,
        "max_results_per_page": 5,
    },
    "technical": {
        "name": "Technical Documentation",
        "description": "Focus on technical docs and references",
        "engines": ["google", "bing", "duckduckgo", "searxng"],
        "max_pages": 2,
        "max_results_per_page": 10,
    },
    "news": {
        "name": "News & Updates",
        "description": "Latest news and updates",
        "engines": ["google", "bing", "brave"],
        "max_pages": 1,
        "max_results_per_page": 10,
    },
    "comparison": {
        "name": "Product Comparison",
        "description": "Compare products/services across engines",
        "engines": ["google", "bing", "duckduckgo", "brave", "yahoo"],
        "max_pages": 2,
        "max_results_per_page": 10,
    },
    "privacy": {
        "name": "Privacy-Focused",
        "description": "No tracking, privacy-respecting engines only",
        "engines": ["duckduckgo", "brave", "startpage", "mojeek", "qwant"],
        "max_pages": 2,
        "max_results_per_page": 10,
    },
}


async def quick_search(
    query: str,
    template: str = "research",
    custom_engines: Optional[List[str]] = None,
    max_pages: Optional[int] = None,
    session_id: Optional[str] = None,
) -> CombinedSearchResult:
    """Quick search using a template."""
    tmpl = QUICK_TEMPLATES.get(template, QUICK_TEMPLATES["research"])
    engines = custom_engines or tmpl["engines"]
    pages = max_pages or tmpl["max_pages"]
    results_per = tmpl["max_results_per_page"]

    return await multi_agent_orchestrator.search_all_engines(
        query=query,
        engines=engines,
        max_pages=pages,
        max_results_per_page=results_per,
        max_concurrent=5,
        session_id=session_id,
    )


async def research_workflow(
    topic: str,
    subtopics: List[str],
    template: str = "research",
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Run a multi-topic research workflow."""
    results = {}
    
    # Main topic
    results["main"] = await quick_search(topic, template, session_id=session_id)
    
    # Subtopics in parallel
    subtopic_tasks = [
        quick_search(subtopic, template, session_id=session_id)
        for subtopic in subtopics
    ]
    subtopic_results = await asyncio.gather(*subtopic_tasks, return_exceptions=True)
    
    for i, subtopic in enumerate(subtopics):
        if isinstance(subtopic_results[i], Exception):
            results[subtopic] = {"error": str(subtopic_results[i])}
        else:
            results[subtopic] = subtopic_results[i]
    
    return {
        "topic": topic,
        "subtopics": subtopics,
        "results": results,
        "timestamp": datetime.utcnow().isoformat(),
    }
