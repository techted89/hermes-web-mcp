"""Basic tests for Hermes Web MCP components."""

import asyncio
import sys
sys.path.insert(0, "/root/hermes-web-mcp/src")

from hermes_web_mcp.config import settings
from hermes_web_mcp.browser.manager import browser_manager
from hermes_web_mcp.extractors.content import content_extractor
from hermes_web_mcp.search.searxng import searxng_client
from hermes_web_mcp.skills.creator import skill_creator


async def test_config():
    """Test configuration loading."""
    print("Testing config...")
    assert settings.server_name == "hermes-web-mcp"
    assert settings.searxng_url == "http://localhost:8080"
    print("  ✓ Config loaded")


async def test_extractor():
    """Test content extraction."""
    print("Testing extractor...")
    html = """
    <html>
    <head><title>Test Page</title></head>
    <body>
        <article>
            <h1>Main Title</h1>
            <p>This is a test paragraph with <a href="/link">a link</a>.</p>
            <img src="/image.jpg" alt="Test image">
        </article>
    </body>
    </html>
    """
    result = content_extractor.extract_from_html(html, "https://example.com", method="markdownify")
    assert result.success
    assert result.title == "Test Page"
    assert "Main Title" in result.content
    assert "test paragraph" in result.content
    assert len(result.links) > 0
    assert len(result.images) > 0
    print("  ✓ Extractor works")


async def test_skill_creator():
    """Test skill creation."""
    print("Testing skill creator...")
    from hermes_web_mcp.browser.actions import BrowserAction, BrowserActionType
    
    steps = [
        BrowserAction(action=BrowserActionType.CLICK, selector="#login"),
        BrowserAction(action=BrowserActionType.TYPE, selector="#username", value="test"),
    ]
    
    path = skill_creator.create_skill_from_workflow(
        name="Test Login",
        description="Test login workflow",
        url="https://example.com/login",
        steps=steps,
        extracted_data={},
    )
    
    assert path.exists()
    content = path.read_text()
    assert "Test Login" in content
    assert "workflow" in content
    print(f"  ✓ Skill created at {path}")
    # Clean up
    path.unlink()


async def test_browser_manager():
    """Test browser manager initialization."""
    print("Testing browser manager...")
    await browser_manager.initialize()
    assert browser_manager._initialized
    assert browser_manager._browser is not None
    
    # Test session creation
    session = await browser_manager.create_session("test-session")
    assert session.session_id == "test-session"
    
    # Test listing sessions
    sessions = await browser_manager.list_sessions()
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == "test-session"
    
    # Clean up
    await browser_manager.delete_session("test-session")
    await browser_manager.shutdown()
    print("  ✓ Browser manager works")


async def main():
    """Run all tests."""
    print("Running basic tests...\n")
    
    await test_config()
    await test_extractor()
    await test_skill_creator()
    await test_browser_manager()
    
    print("\n✅ All tests passed!")


if __name__ == "__main__":
    asyncio.run(main())
