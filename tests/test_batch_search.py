"""Tests for multi-provider batch search."""

import asyncio
import sys
sys.path.insert(0, "/root/hermes-web-mcp/src")

from hermes_web_mcp.search.batch import (
    multi_provider_batch_search,
    research_workflow,
    MultiProviderBatchSearch,
    ResearchWorkflow,
    BatchSearchConfig,
    BatchSearchResult,
    SearchKeyword,
    KeywordExpander,
    batch_search_topic,
    batch_search_keywords,
    batch_compare,
)


async def test_keyword_expander():
    """Test keyword expansion."""
    print("Testing keyword expander...")
    expander = KeywordExpander()
    
    # Test basic expansion
    queries = expander.expand("browser automation", depth=1, category="research")
    assert len(queries) > 1
    assert "browser automation" in queries
    assert "browser automation tutorial" in queries
    assert "browser automation best practices" in queries
    
    # Test with synonyms
    queries = expander.expand("browser automation stealth plugins", depth=1, category="technical")
    assert any("anti-detection" in q or "fingerprinting" in q for q in queries)
    
    print("  ✓ Keyword expander works")


async def test_batch_search_config():
    """Test batch search configuration."""
    print("Testing batch search config...")
    keywords = [
        SearchKeyword(query="test query 1", category="research", priority=2),
        SearchKeyword(query="test query 2", category="technical", priority=1),
    ]
    config = BatchSearchConfig(
        topic="test topic",
        keywords=keywords,
        engines=["duckduckgo", "brave"],
        max_results_per_query=5,
        max_concurrent=2,
        use_api=True,
    )
    assert config.topic == "test topic"
    assert len(config.keywords) == 2
    assert config.engines == ["duckduckgo", "brave"]
    print("  ✓ Batch search config works")


async def test_research_workflow():
    """Test research workflow (using API for speed)."""
    print("Testing research workflow...")
    # Use API mode with fast engines
    result = await research_workflow.research_topic(
        topic="python async programming",
        engines=["duckduckgo", "brave"],
        max_results_per_query=3,
        depth=1,
        use_api=True,
    )
    assert isinstance(result, BatchSearchResult)
    assert result.topic == "python async programming"
    assert result.total_queries > 0
    print(f"  ✓ Research workflow: {result.unique_results} unique results in {result.took_ms}ms")


async def test_compare_alternatives():
    """Test comparison workflow."""
    print("Testing compare alternatives...")
    result = await research_workflow.compare_alternatives(
        topic="playwright",
        alternatives=["puppeteer", "selenium"],
        engines=["duckduckgo"],
        use_api=True,
    )
    assert isinstance(result, BatchSearchResult)
    assert result.topic == "playwright vs alternatives"
    assert result.total_queries > 0
    print(f"  ✓ Compare alternatives: {result.unique_results} unique results")


async def test_batch_search_functions():
    """Test convenience functions."""
    print("Testing convenience functions...")
    
    # Test batch_search_topic
    result = await batch_search_topic(
        "web scraping tools",
        engines=["duckduckgo"],
        max_results=3,
        depth=1,
        use_api=True,
    )
    assert isinstance(result, BatchSearchResult)
    
    # Test batch_search_keywords
    result = await batch_search_keywords(
        "browser automation",
        keywords=["playwright stealth", "undetected chromedriver"],
        engines=["duckduckgo"],
        max_results=3,
        use_api=True,
    )
    assert isinstance(result, BatchSearchResult)
    
    print("  ✓ Convenience functions work")


async def main():
    """Run all tests."""
    print("Running batch search tests...\n")
    
    await test_keyword_expander()
    await test_batch_search_config()
    await test_research_workflow()
    await test_compare_alternatives()
    await test_batch_search_functions()
    
    print("\n✅ All batch search tests passed!")


if __name__ == "__main__":
    asyncio.run(main())
