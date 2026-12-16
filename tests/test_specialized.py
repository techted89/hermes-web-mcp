"""Tests for specialized search engines."""

import asyncio
import sys
sys.path.insert(0, "/root/hermes-web-mcp/src")

from hermes_web_mcp.search.specialized import (
    specialized_automator,
    specialized_orchestrator,
    SpecializedSearchAutomator,
    SpecializedSearchOrchestrator,
    CATEGORY_TEMPLATES,
)


async def test_specialized_engines():
    """Test specialized engines list."""
    print("Testing specialized engines...")
    engines = specialized_automator.list_engines()
    assert len(engines) >= 35
    
    # Check categories
    categories = specialized_automator.get_categories()
    expected_categories = ['academic', 'api', 'articles', 'code', 'community', 'containers', 'curated', 'docs', 'learning', 'packages', 'security']
    for cat in expected_categories:
        assert cat in categories
    
    # Check specific engines exist
    engine_ids = [e["engine_id"] for e in engines]
    expected = ["github", "gitlab", "npm", "pypi", "stackoverflow", "arxiv", "dockerhub", "readthedocs", "devto", "semantic_scholar", "cve", "rapidapi", "dockerhub", "google_scholar", "semantic_scholar", "pubmed", "gitbook", "devdocs", "medium", "devto", "hashnode", "freecodecamp", "stackexchange", "reddit_programming", "cve", "github_advisory", "dockerhub", "quay", "rapidapi", "publicapis", "postman", "awesome_lists", "roadmap_sh"]
    for e in expected:
        assert e in engine_ids, f"Missing engine: {e}"
    
    print("  ✓ Specialized engines valid")


async def test_category_templates():
    """Test category templates."""
    print("Testing category templates...")
    assert "code_search" in CATEGORY_TEMPLATES
    assert "package_search" in CATEGORY_TEMPLATES
    assert "academic_search" in CATEGORY_TEMPLATES
    assert "security_audit" in CATEGORY_TEMPLATES
    
    for cat, tmpl in CATEGORY_TEMPLATES.items():
        assert "name" in tmpl
        assert "description" in tmpl
        assert "engines" in tmpl
        assert "default_filters" in tmpl
        assert len(tmpl["engines"]) > 0
    
    print("  ✓ Category templates valid")


async def test_orchestrator():
    """Test orchestrator initialization."""
    print("Testing orchestrator...")
    orchestrator = SpecializedSearchOrchestrator()
    assert orchestrator.automator is not None
    assert len(orchestrator.automator.engines) >= 35
    print("  ✓ Orchestrator initialized")


async def main():
    """Run all specialized search tests."""
    print("Running specialized search tests...\n")
    
    await test_specialized_engines()
    await test_category_templates()
    await test_orchestrator()
    
    print("\n✅ All specialized search tests passed!")


if __name__ == "__main__":
    asyncio.run(main())
