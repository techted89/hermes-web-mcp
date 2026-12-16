"""Tests for search automation and browser resources."""

import asyncio
import sys
sys.path.insert(0, "/root/hermes-web-mcp/src")

from hermes_web_mcp.search.automation import (
    search_automation,
    api_search_automation,
    create_workflow,
    SearchWorkflowStep,
    SEARCH_ENGINES,
)
from hermes_web_mcp.search.free_engines import init_default_engines, search_engine_manager
from hermes_web_mcp.browser.resources import browser_resource_manager, context_search


async def test_search_engines_config():
    """Test search engine configurations."""
    print("Testing search engine configs...")
    assert "google" in SEARCH_ENGINES
    assert "bing" in SEARCH_ENGINES
    assert "duckduckgo" in SEARCH_ENGINES
    assert "searxng" in SEARCH_ENGINES
    assert "brave" in SEARCH_ENGINES
    
    for name, config in SEARCH_ENGINES.items():
        assert config.name == name
        assert config.base_url or config.name == "searxng"
        assert config.search_path
        assert config.query_param
        assert "container" in config.result_selectors
        assert "title" in config.result_selectors
        assert "url" in config.result_selectors
        assert "snippet" in config.result_selectors
    print("  ✓ Search engine configs valid")


async def test_free_engines():
    """Test free search engines."""
    print("Testing free engines...")
    init_default_engines()
    engines = search_engine_manager.list_engines()
    assert len(engines) == 5
    names = [e["name"] for e in engines]
    assert "duckduckgo" in names
    assert "brave" in names
    assert "google_cse" in names
    assert "bing" in names
    assert "serpapi" in names
    print("  ✓ Free engines initialized")


async def test_workflow_builder():
    """Test workflow builder."""
    print("Testing workflow builder...")
    workflow = create_workflow()
    workflow.google("test query 1", max_results=5)
    workflow.bing("test query 2", max_results=5)
    workflow.duckduckgo("test query 3").wait(1.5).follow_links("article")
    workflow.searxng("test query 4")
    
    steps = workflow.build()
    assert len(steps) == 4
    assert steps[0].engine == "google"
    assert steps[1].engine == "bing"
    assert steps[2].engine == "duckduckgo"
    assert steps[2].follow_links == True
    assert steps[2].link_selector == "article"
    assert steps[2].wait_after == 1.5
    assert steps[3].engine == "searxng"
    print("  ✓ Workflow builder works")


async def test_search_workflow_step():
    """Test SearchWorkflowStep dataclass."""
    print("Testing SearchWorkflowStep...")
    step = SearchWorkflowStep(
        engine="google",
        query="test",
        max_results=10,
        follow_links=True,
        link_selector="article",
        wait_after=2.0,
    )
    assert step.engine == "google"
    assert step.query == "test"
    assert step.max_results == 10
    assert step.follow_links == True
    assert step.link_selector == "article"
    assert step.wait_after == 2.0
    print("  ✓ SearchWorkflowStep works")


async def test_browser_resources():
    """Test browser resource manager initialization."""
    print("Testing browser resources...")
    assert browser_resource_manager is not None
    assert context_search is not None
    print("  ✓ Browser resources initialized")


async def main():
    """Run all tests."""
    print("Running search automation tests...\n")
    
    await test_search_engines_config()
    await test_free_engines()
    await test_workflow_builder()
    await test_search_workflow_step()
    await test_browser_resources()
    
    print("\n✅ All search automation tests passed!")


if __name__ == "__main__":
    asyncio.run(main())
