"""Multi-provider async batch search for research workflows."""

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set
from collections import defaultdict

from .automation import search_automation, api_search_automation, SEARCH_ENGINES
from .free_engines import search_engine_manager
from ..utils import rate_limit_manager, cache_manager
from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class SearchKeyword:
    """A search keyword with metadata."""
    query: str
    category: str = "general"
    priority: int = 1
    source: str = "user"  # user, expanded, related
    engines: Optional[List[str]] = None


@dataclass
class BatchSearchConfig:
    """Configuration for batch search."""
    topic: str
    keywords: List[SearchKeyword]
    engines: List[str]
    max_results_per_query: int = 10
    max_concurrent: int = 5
    deduplicate: bool = True
    expand_keywords: bool = True
    expansion_depth: int = 1
    use_api: bool = False  # True for API engines, False for browser automation
    timeout_seconds: int = 300
    min_relevance_score: float = 0.0


@dataclass
class BatchSearchResult:
    """Result of a batch search."""
    topic: str
    total_queries: int
    successful_queries: int
    failed_queries: int
    total_results: int
    unique_results: int
    results_by_engine: Dict[str, List[Dict[str, Any]]]
    results_by_keyword: Dict[str, List[Dict[str, Any]]]
    aggregated_results: List[Dict[str, Any]]
    took_ms: int
    errors: List[str]


class KeywordExpander:
    """Expand keywords using various strategies."""

    # Common research expansion patterns
    EXPANSION_TEMPLATES = {
        "research": [
            "{topic} overview",
            "{topic} tutorial",
            "{topic} best practices",
            "{topic} examples",
            "{topic} vs alternatives",
            "{topic} pros cons",
            "{topic} getting started",
            "{topic} advanced",
            "{topic} troubleshooting",
            "{topic} documentation",
        ],
        "technical": [
            "{topic} implementation",
            "{topic} architecture",
            "{topic} performance",
            "{topic} security",
            "{topic} api reference",
            "{topic} configuration",
            "{topic} deployment",
            "{topic} monitoring",
            "{topic} testing",
            "{topic} debugging",
        ],
        "comparison": [
            "{topic} vs {alternative}",
            "{topic} alternative",
            "{topic} competitor",
            "{topic} comparison",
            "{topic} review",
            "best {topic}",
            "top {topic} tools",
        ],
        "learning": [
            "how to {topic}",
            "learn {topic}",
            "{topic} course",
            "{topic} guide",
            "{topic} for beginners",
            "{topic} step by step",
        ],
    }

    DOMAIN_SYNONYMS = {
        "browser automation": ["web automation", "browser control", "headless browser", "playwright", "puppeteer", "selenium"],
        "stealth": ["anti-detection", "anti-bot", "fingerprinting", "evasion", "undetected"],
        "plugins": ["extensions", "addons", "middleware", "integrations", "tools"],
        "web scraping": ["data extraction", "scraping", "crawling", "harvesting"],
        "search engines": ["search api", "metasearch", "search providers"],
        "proxy": ["rotating proxy", "residential proxy", "datacenter proxy", "mobile proxy"],
        "authentication": ["login automation", "session management", "cookie handling", "oauth automation"],
    }

    def __init__(self):
        self._cache: Dict[str, List[str]] = {}

    def expand(self, topic: str, depth: int = 1, category: str = "research") -> List[str]:
        """Expand a topic into multiple search queries."""
        cache_key = f"{topic}:{depth}:{category}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        queries = set([topic])
        topic_lower = topic.lower()

        # Add template-based expansions
        templates = self.EXPANSION_TEMPLATES.get(category, self.EXPANSION_TEMPLATES["research"])
        for template in templates:
            if "{alternative}" in template:
                queries.add(template.format(topic=topic, alternative="alternatives"))
            else:
                queries.add(template.format(topic=topic))

        # Add domain-specific synonyms
        for domain, synonyms in self.DOMAIN_SYNONYMS.items():
            if domain in topic_lower:
                for syn in synonyms:
                    queries.add(topic_lower.replace(domain, syn))
                    # Also add combinations
                    for template in templates[:3]:
                        if "{alternative}" in template:
                            queries.add(template.format(topic=f"{syn} {topic}", alternative="alternatives"))
                        else:
                            queries.add(template.format(topic=f"{syn} {topic}"))

        # Add comparison variations
        if depth >= 2:
            for q in list(queries)[:10]:  # Limit to avoid explosion
                for template in self.EXPANSION_TEMPLATES["comparison"]:
                    queries.add(template.format(topic=q, alternative="alternative")) if '{alternative}' in template else queries.add(template.format(topic=q))
                for template in self.EXPANSION_TEMPLATES["learning"]:
                    queries.add(template.format(topic=q))

        # Add related terms from common patterns
        related = self._generate_related(topic)
        queries.update(related)

        result = sorted(list(queries))
        self._cache[cache_key] = result
        return result

    def _generate_related(self, topic: str) -> Set[str]:
        """Generate related search terms."""
        related = set()
        words = topic.lower().split()

        # Add individual important words
        important_words = [w for w in words if len(w) > 3 and w not in ["the", "and", "for", "with", "from"]]
        for word in important_words[:3]:
            related.add(word)
            related.add(f"{word} tutorial")
            related.add(f"{word} guide")
            related.add(f"{word} best practices")

        # Add combinations
        if len(important_words) >= 2:
            for i, w1 in enumerate(important_words[:3]):
                for w2 in important_words[i+1:4]:
                    related.add(f"{w1} {w2}")
                    related.add(f"{w1} vs {w2}")

        return related


class MultiProviderBatchSearch:
    """Execute batch searches across multiple providers."""

    def __init__(self):
        self.keyword_expander = KeywordExpander()
        self._semaphore: Optional[asyncio.Semaphore] = None

    async def search(
        self,
        config: BatchSearchConfig,
    ) -> BatchSearchResult:
        """Execute batch search with given configuration."""
        start_time = time.time()
        errors = []

        # Expand keywords if requested
        all_keywords = config.keywords.copy()
        if config.expand_keywords:
            expanded = self._expand_all_keywords(config.topic, config.keywords, config.expansion_depth)
            all_keywords.extend(expanded)

        # Build query-engine pairs
        query_tasks = []
        for keyword in all_keywords:
            engines = keyword.engines or config.engines
            for engine in engines:
                query_tasks.append({
                    "query": keyword.query,
                    "engine": engine,
                    "keyword_category": keyword.category,
                    "keyword_priority": keyword.priority,
                })

        # Limit concurrency
        self._semaphore = asyncio.Semaphore(config.max_concurrent)

        # Execute searches
        results_by_engine = defaultdict(list)
        results_by_keyword = defaultdict(list)
        all_results = []
        successful = 0
        failed = 0

        async def execute_search(task):
            nonlocal successful, failed
            async with self._semaphore:
                try:
                    if config.use_api:
                        result = await self._search_api(task["engine"], task["query"], config.max_results_per_query)
                    else:
                        result = await self._search_browser(task["engine"], task["query"], config.max_results_per_query)

                    if result and not result.get("error"):
                        successful += 1
                        return {
                            "engine": task["engine"],
                            "query": task["query"],
                            "category": task["keyword_category"],
                            "priority": task["keyword_priority"],
                            "results": result.get("results", []),
                            "total_found": result.get("total_found", 0),
                        }
                    else:
                        failed += 1
                        errors.append(f"{task['engine']}: {task['query']} - {result.get('error', 'Unknown error')}")
                        return None
                except Exception as e:
                    failed += 1
                    errors.append(f"{task['engine']}: {task['query']} - {str(e)}")
                    return None

        # Run all searches
        tasks = [execute_search(t) for t in query_tasks]
        completed = await asyncio.gather(*tasks, return_exceptions=True)

        for i, result in enumerate(completed):
            if isinstance(result, Exception):
                failed += 1
                task = query_tasks[i]
                errors.append(f"{task['engine']}: {task['query']} - {str(result)}")
            elif result:
                results_by_engine[result["engine"]].append(result)
                results_by_keyword[result["query"]].append(result)
                all_results.append(result)

        # Aggregate and deduplicate
        aggregated = self._aggregate_results(all_results, config.deduplicate, config.min_relevance_score)

        took_ms = int((time.time() - start_time) * 1000)

        return BatchSearchResult(
            topic=config.topic,
            total_queries=len(query_tasks),
            successful_queries=successful,
            failed_queries=failed,
            total_results=sum(len(r["results"]) for r in all_results),
            unique_results=len(aggregated),
            results_by_engine=dict(results_by_engine),
            results_by_keyword=dict(results_by_keyword),
            aggregated_results=aggregated,
            took_ms=took_ms,
            errors=errors,
        )

    def _expand_all_keywords(
        self,
        topic: str,
        keywords: List[SearchKeyword],
        depth: int,
    ) -> List[SearchKeyword]:
        """Expand all keywords."""
        expanded = []
        seen = set(k.query for k in keywords)

        for keyword in keywords:
            expansions = self.keyword_expander.expand(keyword.query, depth, keyword.category)
            for exp in expansions:
                if exp not in seen and len(exp) > 3:
                    seen.add(exp)
                    expanded.append(SearchKeyword(
                        query=exp,
                        category=keyword.category,
                        priority=keyword.priority - 1,  # Lower priority for expanded
                        source="expanded",
                        engines=keyword.engines,
                    ))

        return expanded

    async def _search_browser(self, engine: str, query: str, max_results: int) -> Dict[str, Any]:
        """Search using browser automation."""
        if engine not in SEARCH_ENGINES:
            return {"error": f"Unknown engine: {engine}", "results": []}

        result = await search_automation.search_single(engine, query, max_results)
        return {
            "results": [
                {"title": r.title, "url": r.url, "snippet": r.snippet, "source": r.source}
                for r in result.results
            ],
            "total_found": result.total_found,
            "error": result.error,
        }

    async def _search_api(self, engine: str, query: str, max_results: int) -> Dict[str, Any]:
        """Search using free APIs."""
        eng = search_engine_manager.get_engine(engine)
        if not eng:
            return {"error": f"API engine not available: {engine}", "results": []}

        results = await eng.search(query, max_results)
        return {
            "results": [
                {"title": r.title, "url": r.url, "snippet": r.snippet, "source": r.source, "score": r.score}
                for r in results
            ],
            "total_found": len(results),
            "error": None,
        }

    def _aggregate_results(
        self,
        all_results: List[Dict[str, Any]],
        deduplicate: bool,
        min_score: float,
    ) -> List[Dict[str, Any]]:
        """Aggregate and rank results."""
        # Flatten all results
        flat_results = []
        for engine_result in all_results:
            for item in engine_result["results"]:
                flat_results.append({
                    **item,
                    "engine": engine_result["engine"],
                    "query": engine_result["query"],
                    "category": engine_result["category"],
                    "priority": engine_result["priority"],
                })

        # Filter by relevance score if available
        if min_score > 0:
            flat_results = [r for r in flat_results if r.get("score", 1.0) >= min_score]

        # Deduplicate by URL
        if deduplicate:
            seen = set()
            unique = []
            for r in flat_results:
                url = r.get("url", "")
                if url and url not in seen:
                    seen.add(url)
                    unique.append(r)
            flat_results = unique

        # Sort by priority, then by score, then by engine priority
        engine_priority = {name: i for i, name in enumerate(
            ["google", "bing", "brave", "duckduckgo", "searxng", "yahoo", "startpage"]
        )}

        flat_results.sort(key=lambda r: (
            -r.get("priority", 0),
            -r.get("score", 0),
            engine_priority.get(r.get("engine", ""), 999),
        ))

        return flat_results


class ResearchWorkflow:
    """High-level research workflow builder."""

    def __init__(self):
        self.batch_search = MultiProviderBatchSearch()

    async def research_topic(
        self,
        topic: str,
        engines: Optional[List[str]] = None,
        max_results_per_query: int = 10,
        depth: int = 2,
        use_api: bool = False,
        categories: Optional[List[str]] = None,
    ) -> BatchSearchResult:
        """Research a topic comprehensively."""
        engines = engines or (["brave", "duckduckgo", "google_cse"] if use_api else ["google", "bing", "duckduckgo", "brave"])
        categories = categories or ["research", "technical", "comparison", "learning"]

        # Create base keywords from topic
        keywords = [SearchKeyword(query=topic, category="research", priority=3, source="user")]

        # Add category-specific keywords
        for cat in categories:
            expanded = self.batch_search.keyword_expander.expand(topic, depth=1, category=cat)
            for exp in expanded[:5]:  # Top 5 per category
                keywords.append(SearchKeyword(
                    query=exp,
                    category=cat,
                    priority=2,
                    source="category",
                ))

        config = BatchSearchConfig(
            topic=topic,
            keywords=keywords,
            engines=engines,
            max_results_per_query=max_results_per_query,
            max_concurrent=5,
            deduplicate=True,
            expand_keywords=True,
            expansion_depth=depth,
            use_api=use_api,
        )

        return await self.batch_search.search(config)

    async def research_with_keywords(
        self,
        topic: str,
        custom_keywords: List[str],
        engines: Optional[List[str]] = None,
        max_results_per_query: int = 10,
        use_api: bool = False,
    ) -> BatchSearchResult:
        """Research with custom keywords."""
        engines = engines or (["brave", "duckduckgo", "google_cse"] if use_api else ["google", "bing", "duckduckgo", "brave"])

        keywords = [
            SearchKeyword(query=k, category="custom", priority=2, source="user")
            for k in custom_keywords
        ]
        # Always include the main topic
        keywords.insert(0, SearchKeyword(query=topic, category="research", priority=3, source="user"))

        config = BatchSearchConfig(
            topic=topic,
            keywords=keywords,
            engines=engines,
            max_results_per_query=max_results_per_query,
            max_concurrent=5,
            deduplicate=True,
            expand_keywords=True,
            expansion_depth=1,
            use_api=use_api,
        )

        return await self.batch_search.search(config)

    async def compare_alternatives(
        self,
        topic: str,
        alternatives: List[str],
        engines: Optional[List[str]] = None,
        use_api: bool = False,
    ) -> BatchSearchResult:
        """Compare a topic against alternatives."""
        engines = engines or (["brave", "duckduckgo", "google_cse"] if use_api else ["google", "bing", "duckduckgo", "brave"])

        keywords = [
            SearchKeyword(query=f"{topic} vs {alt}", category="comparison", priority=3, source="user")
            for alt in alternatives
        ]
        keywords.append(SearchKeyword(query=f"best {topic} alternatives", category="comparison", priority=2, source="user"))
        keywords.append(SearchKeyword(query=f"{topic} comparison", category="comparison", priority=2, source="user"))
        keywords.append(SearchKeyword(query=topic, category="research", priority=1, source="user"))

        config = BatchSearchConfig(
            topic=f"{topic} vs alternatives",
            keywords=keywords,
            engines=engines,
            max_results_per_query=10,
            max_concurrent=5,
            deduplicate=True,
            expand_keywords=False,  # Don't expand comparison queries
            use_api=use_api,
        )

        return await self.batch_search.search(config)


# Global instances
multi_provider_batch_search = MultiProviderBatchSearch()
research_workflow = ResearchWorkflow()


# Convenience functions
async def batch_search_topic(
    topic: str,
    engines: Optional[List[str]] = None,
    max_results: int = 10,
    depth: int = 2,
    use_api: bool = False,
) -> BatchSearchResult:
    """Quick batch search for a topic."""
    return await research_workflow.research_topic(topic, engines, max_results, depth, use_api)


async def batch_search_keywords(
    topic: str,
    keywords: List[str],
    engines: Optional[List[str]] = None,
    max_results: int = 10,
    use_api: bool = False,
) -> BatchSearchResult:
    """Batch search with custom keywords."""
    return await research_workflow.research_with_keywords(topic, keywords, engines, max_results, use_api)


async def batch_compare(
    topic: str,
    alternatives: List[str],
    engines: Optional[List[str]] = None,
    use_api: bool = False,
) -> BatchSearchResult:
    """Compare topic against alternatives."""
    return await research_workflow.compare_alternatives(topic, alternatives, engines, use_api)
