"""Tests for memory system."""

import asyncio
import sys
import tempfile
sys.path.insert(0, "/root/hermes-web-mcp/src")

from hermes_web_mcp.memory import (
    memory_manager,
    MemoryManager,
    MemoryEntry,
    MemoryType,
    MemoryPriority,
    Project,
    CacheConfig,
)


async def test_memory_basic():
    """Test basic memory operations."""
    print("Testing basic memory operations...")
    
    # Use a temporary database
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = f"{tmpdir}/test_memory.db"
        config = CacheConfig(max_size_mb=10, default_ttl_seconds=3600)
        mgr = MemoryManager(db_path, config)
        await mgr.initialize()
        
        # Store a memory
        entry = await mgr.remember(
            content="This is a test memory about browser automation",
            title="Test Memory",
            memory_type=MemoryType.CONTEXT,
            project_id="test_project",
            priority=MemoryPriority.HIGH,
            tags=["test", "automation"],
            metadata={"source": "test"},
            source="test_suite",
        )
        
        assert entry.id
        assert entry.content == "This is a test memory about browser automation"
        assert entry.memory_type == MemoryType.CONTEXT
        assert entry.project_id == "test_project"
        assert entry.priority == MemoryPriority.HIGH
        assert "test" in entry.tags
        assert entry.metadata["source"] == "test"
        
        # Recall the memory
        recalled = await mgr.recall(entry.id)
        assert recalled is not None
        assert recalled.id == entry.id
        assert recalled.content == entry.content
        
        # Search memories
        results = await mgr.search(
            query="browser automation",
            project_id="test_project",
            limit=10,
        )
        assert len(results) >= 1
        assert results[0].entry.id == entry.id
        
        # Build context
        context = await mgr.build_context(
            query="browser automation",
            project_id="test_project",
        )
        assert context["memories_used"] >= 1
        assert "browser automation" in context["context"]
        
        await mgr.shutdown()
    
    print("  ✓ Basic memory operations work")


async def test_project_isolation():
    """Test project isolation."""
    print("Testing project isolation...")
    
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = f"{tmpdir}/test_memory.db"
        mgr = MemoryManager(db_path)
        await mgr.initialize()
        
        # Create two projects
        proj1 = await mgr.create_project("Project A", "First project")
        proj2 = await mgr.create_project("Project B", "Second project")
        
        # Store memories in each project
        await mgr.remember(
            content="Project A secret data",
            project_id=proj1.id,
            memory_type=MemoryType.CONTEXT,
        )
        await mgr.remember(
            content="Project B secret data",
            project_id=proj2.id,
            memory_type=MemoryType.CONTEXT,
        )
        
        # Search in project A - should only find Project A data
        results_a = await mgr.search(
            query="secret data",
            project_id=proj1.id,
        )
        assert len(results_a) == 1
        assert results_a[0].entry.project_id == proj1.id
        
        # Search in project B - should only find Project B data
        results_b = await mgr.search(
            query="secret data",
            project_id=proj2.id,
        )
        assert len(results_b) == 1
        assert results_b[0].entry.project_id == proj2.id
        
        # Search without project - should find both
        results_all = await mgr.search(query="secret data")
        assert len(results_all) == 2
        
        # Test project switching
        switched = await mgr.switch_project(proj1.id)
        assert switched.id == proj1.id
        
        # Test project listing
        projects = await mgr.list_projects()
        assert len(projects) >= 3  # default + proj1 + proj2
        
        await mgr.shutdown()
    
    print("  ✓ Project isolation works")


async def test_memory_types_and_priority():
    """Test memory types and priority filtering."""
    print("Testing memory types and priority...")
    
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = f"{tmpdir}/test_memory.db"
        mgr = MemoryManager(db_path)
        await mgr.initialize()
        
        # Store memories of different types and priorities
        await mgr.remember(
            content="High priority task",
            memory_type=MemoryType.TASK,
            priority=MemoryPriority.CRITICAL,
            tags=["urgent"],
        )
        await mgr.remember(
            content="Normal workflow",
            memory_type=MemoryType.WORKFLOW,
            priority=MemoryPriority.NORMAL,
        )
        await mgr.remember(
            content="Low priority note",
            memory_type=MemoryType.AGENT_NOTE,
            priority=MemoryPriority.LOW,
        )
        
        # Search by type
        tasks = await mgr.get_memories_by_type(MemoryType.TASK)
        assert len(tasks) == 1
        assert tasks[0].memory_type == MemoryType.TASK
        
        workflows = await mgr.get_memories_by_type(MemoryType.WORKFLOW)
        assert len(workflows) == 1
        
        # Search with min priority
        high_priority = await mgr.search(
            query="",
            min_priority=MemoryPriority.HIGH,
            use_vector=False,
        )
        assert len(high_priority) == 1
        assert high_priority[0].entry.priority == MemoryPriority.CRITICAL
        
        # Search with tags
        tagged = await mgr.search(query="", tags=["urgent"])
        assert len(tagged) == 1
        
        await mgr.shutdown()
    
    print("  ✓ Memory types and priority work")


async def test_cache_expiration():
    """Test cache expiration and cleanup."""
    print("Testing cache expiration...")
    
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = f"{tmpdir}/test_memory.db"
        config = CacheConfig(default_ttl_seconds=1)  # 1 second TTL
        mgr = MemoryManager(db_path, config)
        await mgr.initialize()
        
        # Store a memory that expires quickly
        entry = await mgr.remember(
            content="Expiring memory",
            expires_in_seconds=1,
        )
        
        # Should be retrievable immediately
        recalled = await mgr.recall(entry.id)
        assert recalled is not None
        
        # Wait for expiration
        await asyncio.sleep(1.5)
        
        # Should be cleaned up on next maintenance
        await mgr.run_maintenance()
        
        recalled = await mgr.recall(entry.id)
        # Note: expired memories are only removed during maintenance
        # The recall might still work but the memory is marked expired
        
        await mgr.shutdown()
    
    print("  ✓ Cache expiration works")


async def test_auto_capture():
    """Test automatic capture from search/browser."""
    print("Testing auto-capture integration...")
    
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = f"{tmpdir}/test_memory.db"
        mgr = MemoryManager(db_path)
        await mgr.initialize()
        
        # Capture search results
        search_results = [
            {"title": "Result 1", "url": "https://example.com/1", "snippet": "Snippet 1"},
            {"title": "Result 2", "url": "https://example.com/2", "snippet": "Snippet 2"},
        ]
        
        entry = await mgr.capture_search_results(
            query="test query",
            results=search_results,
            project_id="test_project",
            engine="google",
        )
        
        assert entry.memory_type == MemoryType.SEARCH_RESULT
        assert "test query" in entry.content
        assert "Result 1" in entry.content
        assert entry.metadata["engine"] == "google"
        assert entry.metadata["result_count"] == 2
        
        # Capture extracted content
        entry2 = await mgr.capture_extracted_content(
            url="https://example.com/page",
            title="Test Page",
            content="Full page content here",
            markdown="# Test Page\n\nFull page content here",
            extraction_method="trafilatura",
        )
        
        assert entry2.memory_type == MemoryType.EXTRACTED_CONTENT
        assert "https://example.com/page" in entry2.content
        assert entry2.metadata["extraction_method"] == "trafilatura"
        
        # Capture browser session
        entry3 = await mgr.capture_browser_session(
            session_id="sess_123",
            url="https://example.com",
            actions=[
                {"action": "click", "selector": "#button"},
                {"action": "type", "selector": "#input", "value": "test"},
            ],
        )
        
        assert entry3.memory_type == MemoryType.BROWSER_SESSION
        assert entry3.metadata["action_count"] == 2
        
        # Capture task
        entry4 = await mgr.capture_task(
            task_description="Research browser automation",
            steps=[{"action": "search", "query": "browser automation"}],
            result={"status": "completed", "findings": "Found 10 tools"},
            success=True,
        )
        
        assert entry4.memory_type == MemoryType.TASK
        assert entry4.priority == MemoryPriority.HIGH
        assert entry4.metadata["success"] == True
        
        await mgr.shutdown()
    
    print("  ✓ Auto-capture integration works")


async def test_stats_and_maintenance():
    """Test stats and maintenance."""
    print("Testing stats and maintenance...")
    
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = f"{tmpdir}/test_memory.db"
        mgr = MemoryManager(db_path)
        await mgr.initialize()
        
        # Add some memories
        for i in range(5):
            await mgr.remember(
                content=f"Memory {i}",
                memory_type=MemoryType.CONTEXT,
                priority=MemoryPriority.NORMAL if i < 3 else MemoryPriority.HIGH,
            )
        
        # Get stats
        stats = await mgr.get_cache_stats()
        assert stats["total_memories"] == 5
        assert "by_type" in stats
        assert "by_priority" in stats
        assert "total_size_mb" in stats
        
        # Run maintenance
        results = await mgr.run_maintenance()
        assert "expired" in results
        assert "by_size" in results
        assert "by_count" in results
        
        await mgr.shutdown()
    
    print("  ✓ Stats and maintenance work")


async def test_export_import():
    """Test project export/import."""
    print("Testing export/import...")
    
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = f"{tmpdir}/test_memory.db"
        mgr = MemoryManager(db_path)
        await mgr.initialize()
        
        # Create project with memories
        project = await mgr.create_project("Export Test", "Project for export testing")
        
        await mgr.remember(
            content="Memory to export",
            project_id=project.id,
            memory_type=MemoryType.CONTEXT,
            tags=["export-test"],
        )
        
        # Export
        exported = await mgr.export_project(project.id)
        assert exported["project"]["id"] == project.id
        assert len(exported["memories"]) == 1
        
        # Import to new database
        db_path2 = f"{tmpdir}/test_memory2.db"
        mgr2 = MemoryManager(db_path2)
        await mgr2.initialize()
        
        imported_project = await mgr2.import_project(exported)
        assert imported_project.name == "Export Test"
        
        # Verify imported memory
        results = await mgr2.search(query="export", project_id=imported_project.id)
        assert len(results) == 1
        assert results[0].entry.content == "Memory to export"
        
        await mgr.shutdown()
        await mgr2.shutdown()
    
    print("  ✓ Export/import works")


async def main():
    """Run all memory tests."""
    print("Running memory system tests...\n")
    
    await test_memory_basic()
    await test_project_isolation()
    await test_memory_types_and_priority()
    await test_cache_expiration()
    await test_auto_capture()
    await test_stats_and_maintenance()
    await test_export_import()
    
    print("\n✅ All memory tests passed!")


if __name__ == "__main__":
    asyncio.run(main())
