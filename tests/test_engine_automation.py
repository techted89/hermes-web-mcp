"""Tests for search engine automation."""

import asyncio
import sys
sys.path.insert(0, "/root/hermes-web-mcp/src")

from hermes_web_mcp.search.engine_automation import (
    search_engine_automator,
    multi_agent_orchestrator,
    SearchEngineAutomator,
    MultiAgentSearchOrchestrator,
    SearchEngineScript,
    SearchEngineResult,
    CombinedSearchResult,
    QUICK_TEMPLATES,
    quick_search,
    research_workflow as engine_research_workflow,
)


async def test_engine_scripts():
    """Test built-in engine scripts."""
    print("Testing engine scripts...")
    engines = search_engine_automator.list_engines()
    assert len(engines) >= 10
    
    engine_ids = [e["engine_id"] for e in engines]
    expected = ["google", "bing", "duckduckgo", "brave", "yahoo", "startpage", "searxng", "qwant", "mojeek", "gibiru"]
    for e in expected:
        assert e in engine_ids
    
    # Check structure
    for engine in engines:
        assert "engine_id" in engine
        assert "name" in engine
        assert "base_url" in engine
        assert "rate_limit_rpm" in engine
        assert "max_pages" in engine
    
    print("  ✓ Engine scripts loaded correctly")


async def test_templates():
    """Test quick search templates."""
    print("Testing quick search templates...")
    assert "research" in QUICK_TEMPLATES
    assert "quick" in QUICK_TEMPLATES
    assert "technical" in QUICK_TEMPLATES
    assert "news" in QUICK_TEMPLATES
    assert "comparison" in QUICK_TEMPLATES
    assert "privacy" in QUICK_TEMPLATES
    
    for name, template in QUICK_TEMPLATES.items():
        assert "name" in template
        assert "description" in template
        assert "engines" in template
        assert "max_pages" in template
        assert "max_results_per_page" in template
    
    print("  ✓ Templates valid")


async def test_add_custom_engine():
    """Test adding custom engine."""
    print("Testing custom engine addition...")
    automator = SearchEngineAutomator()
    
    custom_script = SearchEngineScript(
        engine_id="custom_test",
        name="Custom Test Engine",
        base_url="https://example.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".results",
        result_container_selector=".result",
        result_selectors={
            "title": "h3 a",
            "url": "h3 a",
            "snippet": ".snippet",
            "metadata": ".meta",
        },
    )
    
    automator.add_script(custom_script)
    script = automator.get_script("custom_test")
    assert script is not None
    assert script.engine_id == "custom_test"
    assert script.name == "Custom Test Engine"
    
    print("  ✓ Custom engine addition works")


async def test_orchestrator():
    """Test multi-agent orchestrator initialization."""
    print("Testing orchestrator...")
    orchestrator = MultiAgentSearchOrchestrator()
    assert orchestrator.automator is not None
    assert len(orchestrator.automator.scripts) >= 10
    
    # Test template listing
    assert hasattr(orchestrator, '_workflow_callbacks')
    
    print("  ✓ Orchestrator initialized")


async def main():
    """Run all engine automation tests."""
    print("Running engine automation tests...\n")
    
    await test_engine_scripts()
    await test_templates()
    await test_add_custom_engine()
    await test_orchestrator()
    
    print("\n✅ All engine automation tests passed!")


if __name__ == "__main__":
    asyncio.run(main())
