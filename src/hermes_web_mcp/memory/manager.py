"""Memory manager with project isolation, rotating cache, and agent integration."""

import asyncio
import json
import logging
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Callable, Awaitable

from .models import (
    MemoryEntry,
    MemoryType,
    MemoryPriority,
    Project,
    CacheConfig,
    SearchQuery,
    SearchResult,
)
from .database import MemoryDatabase
from ..config import settings

logger = logging.getLogger(__name__)


class MemoryManager:
    """High-level memory management with project isolation and cache rotation."""

    def __init__(self, db_path: Optional[str] = None, config: Optional[CacheConfig] = None):
        db_path = db_path or str(Path(settings.skills_output_dir) / "memory" / "agent_memory.db")
        self.config = config or CacheConfig()
        self.db = MemoryDatabase(db_path, self.config)
        self._maintenance_task: Optional[asyncio.Task] = None
        self._running = False
        
        # Callbacks for integration with browser/search
        self._capture_callbacks: List[Callable[[MemoryEntry], Awaitable[None]]] = []

    async def initialize(self) -> None:
        """Initialize the memory system."""
        await self.db.initialize()
        self._running = True
        self._maintenance_task = asyncio.create_task(self._maintenance_loop())
        logger.info("Memory manager initialized")

    async def shutdown(self) -> None:
        """Shutdown the memory system."""
        self._running = False
        if self._maintenance_task:
            self._maintenance_task.cancel()
            try:
                await self._maintenance_task
            except asyncio.CancelledError:
                pass
        await self.db.close()
        logger.info("Memory manager shutdown")

    async def _maintenance_loop(self) -> None:
        """Periodic maintenance loop."""
        while self._running:
            try:
                await asyncio.sleep(self.config.cleanup_interval_seconds)
                if self._running:
                    await self.db.run_maintenance()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Maintenance error: {e}")

    def register_capture_callback(self, callback: Callable[[MemoryEntry], Awaitable[None]]) -> None:
        """Register callback for automatic memory capture."""
        self._capture_callbacks.append(callback)

    async def _trigger_capture_callbacks(self, entry: MemoryEntry) -> None:
        """Trigger all capture callbacks."""
        for callback in self._capture_callbacks:
            try:
                await callback(entry)
            except Exception as e:
                logger.warning(f"Capture callback failed: {e}")

    # Project operations
    async def create_project(
        self, name: str, description: str = "", project_id: Optional[str] = None,
        config: Optional[Dict[str, Any]] = None
    ) -> Project:
        """Create a new project."""
        project = Project(
            id=project_id or uuid.uuid4().hex[:16],
            name=name,
            description=description,
            config=config or {},
        )
        return await self.db.create_project(project)

    async def get_project(self, project_id: str) -> Optional[Project]:
        """Get project by ID."""
        return await self.db.get_project(project_id)

    async def list_projects(self) -> List[Project]:
        """List all projects."""
        return await self.db.list_projects()

    async def switch_project(self, project_id: str) -> Project:
        """Switch to a project (create if doesn't exist)."""
        project = await self.get_project(project_id)
        if not project:
            project = await self.create_project(project_id, f"Auto-created project: {project_id}")
        return project

    async def delete_project(self, project_id: str) -> bool:
        """Delete a project."""
        if project_id == "default":
            return False
        return await self.db.delete_project(project_id)

    # Memory operations
    async def remember(
        self,
        content: str,
        title: str = "",
        memory_type: MemoryType = MemoryType.CONTEXT,
        project_id: str = "default",
        priority: MemoryPriority = MemoryPriority.NORMAL,
        tags: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        source: str = "agent",
        source_url: str = "",
        summary: str = "",
        expires_in_seconds: Optional[int] = None,
        embedding: Optional[List[float]] = None,
    ) -> MemoryEntry:
        """Store a memory entry."""
        entry = MemoryEntry(
            project_id=project_id,
            memory_type=memory_type,
            priority=priority,
            title=title or content[:100],
            content=content,
            summary=summary,
            tags=tags or [],
            metadata=metadata or {},
            source=source,
            source_url=source_url,
            embeddings=embedding,
        )
        
        if expires_in_seconds:
            entry.expires_at = datetime.utcnow() + timedelta(seconds=expires_in_seconds)
        
        stored = await self.db.store_memory(entry)
        await self._trigger_capture_callbacks(stored)
        return stored

    async def recall(self, memory_id: str) -> Optional[MemoryEntry]:
        """Retrieve a memory by ID."""
        return await self.db.get_memory(memory_id)

    async def update_memory(self, memory_id: str, **updates) -> Optional[MemoryEntry]:
        """Update a memory entry."""
        entry = await self.db.get_memory(memory_id)
        if not entry:
            return None
        
        for key, value in updates.items():
            if hasattr(entry, key):
                setattr(entry, key, value)
        
        return await self.db.update_memory(entry)

    async def forget(self, memory_id: str) -> bool:
        """Delete a memory."""
        return await self.db.delete_memory(memory_id)

    async def search(
        self,
        query: str,
        project_id: Optional[str] = None,
        memory_types: Optional[List[MemoryType]] = None,
        tags: Optional[List[str]] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        min_priority: Optional[MemoryPriority] = None,
        limit: int = 10,
        offset: int = 0,
        use_vector: bool = True,
        similarity_threshold: float = 0.7,
    ) -> List[SearchResult]:
        """Search memories."""
        search_query = SearchQuery(
            query=query,
            project_id=project_id,
            memory_types=memory_types,
            tags=tags,
            date_from=date_from,
            date_to=date_to,
            min_priority=min_priority,
            limit=limit,
            offset=offset,
            use_vector=use_vector,
            similarity_threshold=similarity_threshold,
        )
        return await self.db.search_memories(search_query)

    async def search_by_project(
        self,
        project_id: str,
        query: str = "",
        **kwargs
    ) -> List[SearchResult]:
        """Search within a specific project."""
        return await self.search(query, project_id=project_id, **kwargs)

    async def get_recent(
        self,
        project_id: str = "default",
        limit: int = 20,
        memory_types: Optional[List[MemoryType]] = None,
    ) -> List[MemoryEntry]:
        """Get recent memories."""
        results = await self.search(
            query="",
            project_id=project_id,
            memory_types=memory_types,
            limit=limit,
            use_vector=False,
        )
        return [r.entry for r in results]

    async def get_memories_by_type(
        self,
        memory_type: MemoryType,
        project_id: str = "default",
        limit: int = 50,
    ) -> List[MemoryEntry]:
        """Get memories of a specific type."""
        results = await self.search(
            query="",
            project_id=project_id,
            memory_types=[memory_type],
            limit=limit,
            use_vector=False,
        )
        return [r.entry for r in results]

    # Context building for agent
    async def build_context(
        self,
        query: str,
        project_id: str = "default",
        max_tokens: int = 4000,
        include_types: Optional[List[MemoryType]] = None,
    ) -> Dict[str, Any]:
        """Build context for agent from relevant memories."""
        include_types = include_types or [
            MemoryType.TASK, MemoryType.WORKFLOW, MemoryType.CONTEXT,
            MemoryType.SEARCH_RESULT, MemoryType.EXTRACTED_CONTENT,
        ]
        
        results = await self.search(
            query=query,
            project_id=project_id,
            memory_types=include_types,
            limit=20,
            use_vector=True,
        )
        
        # Build context string
        context_parts = []
        total_chars = 0
        
        for result in results:
            entry = result.entry
            entry_text = f"[{entry.memory_type.value.upper()}] {entry.title}\n{entry.content}"
            if total_chars + len(entry_text) > max_tokens * 4:
                break
            context_parts.append(entry_text)
            total_chars += len(entry_text)
        
        return {
            "query": query,
            "project_id": project_id,
            "memories_used": len(context_parts),
            "total_memories_found": len(results),
            "context": "\n\n---\n\n".join(context_parts),
            "sources": [
                {
                    "id": r.entry.id,
                    "type": r.entry.memory_type.value,
                    "title": r.entry.title,
                    "score": r.score,
                    "source": r.entry.source,
                    "url": r.entry.source_url,
                }
                for r in results[:len(context_parts)]
            ],
        }

    # Integration with browser/search workflows
    async def capture_search_results(
        self,
        query: str,
        results: List[Dict[str, Any]],
        project_id: str = "default",
        engine: str = "unknown",
    ) -> MemoryEntry:
        """Capture search results as memory."""
        content = f"Search query: {query}\nEngine: {engine}\nResults: {len(results)}\n\n"
        for i, r in enumerate(results[:10], 1):
            content += f"{i}. {r.get('title', '')}\n   URL: {r.get('url', '')}\n   Snippet: {r.get('snippet', '')}\n\n"
        
        return await self.remember(
            content=content,
            title=f"Search: {query[:80]}",
            memory_type=MemoryType.SEARCH_RESULT,
            project_id=project_id,
            priority=MemoryPriority.NORMAL,
            tags=["search", engine, "auto-captured"],
            metadata={"query": query, "engine": engine, "result_count": len(results)},
            source="web_search",
            source_url="",
            expires_in_seconds=86400 * 7,
        )

    async def capture_extracted_content(
        self,
        url: str,
        title: str,
        content: str,
        markdown: str,
        project_id: str = "default",
        extraction_method: str = "auto",
    ) -> MemoryEntry:
        """Capture extracted page content as memory."""
        return await self.remember(
            content=f"URL: {url}\nTitle: {title}\n\n{markdown[:5000]}",
            title=f"Page: {title[:100]}",
            memory_type=MemoryType.EXTRACTED_CONTENT,
            project_id=project_id,
            priority=MemoryPriority.NORMAL,
            tags=["extracted", "web-page", extraction_method, "auto-captured"],
            metadata={
                "url": url,
                "extraction_method": extraction_method,
                "content_length": len(content),
            },
            source="web_fetch",
            source_url=url,
            expires_in_seconds=86400 * 30,
        )

    async def capture_browser_session(
        self,
        session_id: str,
        url: str,
        actions: List[Dict[str, Any]],
        project_id: str = "default",
    ) -> MemoryEntry:
        """Capture browser session as memory."""
        content = f"Browser Session: {session_id}\nURL: {url}\nActions: {len(actions)}\n\n"
        for i, action in enumerate(actions, 1):
            content += f"{i}. {action.get('action', 'unknown')}: {action.get('selector', '')} = {action.get('value', '')}\n"
        
        return await self.remember(
            content=content,
            title=f"Browser Session: {url[:80]}",
            memory_type=MemoryType.BROWSER_SESSION,
            project_id=project_id,
            priority=MemoryPriority.NORMAL,
            tags=["browser", "session", "auto-captured"],
            metadata={"session_id": session_id, "url": url, "action_count": len(actions)},
            source="web_interact",
            source_url=url,
            expires_in_seconds=86400 * 7,
        )

    async def capture_task(
        self,
        task_description: str,
        steps: List[Dict[str, Any]],
        result: Dict[str, Any],
        project_id: str = "default",
        success: bool = True,
    ) -> MemoryEntry:
        """Capture task execution as memory."""
        status = "completed" if success else "failed"
        content = f"Task: {task_description}\nStatus: {status}\nSteps: {len(steps)}\nResult: {json.dumps(result, default=str)[:2000]}\n\n"
        for i, step in enumerate(steps, 1):
            content += f"Step {i}: {step.get('action', step.get('description', 'unknown'))}\n"
        
        return await self.remember(
            content=content,
            title=f"Task: {task_description[:100]}",
            memory_type=MemoryType.TASK,
            project_id=project_id,
            priority=MemoryPriority.HIGH if success else MemoryPriority.CRITICAL,
            tags=["task", status, "auto-captured"],
            metadata={"task": task_description, "steps": len(steps), "success": success, "result": result},
            source="agent_task",
            source_url="",
            expires_in_seconds=86400 * 30,
        )

    async def capture_workflow(
        self,
        workflow_name: str,
        steps: List[Dict[str, Any]],
        project_id: str = "default",
    ) -> MemoryEntry:
        """Capture workflow definition as memory."""
        content = f"Workflow: {workflow_name}\nSteps: {len(steps)}\n\n"
        for i, step in enumerate(steps, 1):
            content += f"Step {i}: {json.dumps(step, default=str)[:200]}\n"
        
        return await self.remember(
            content=content,
            title=f"Workflow: {workflow_name}",
            memory_type=MemoryType.WORKFLOW,
            project_id=project_id,
            priority=MemoryPriority.NORMAL,
            tags=["workflow", "auto-captured"],
            metadata={"workflow_name": workflow_name, "step_count": len(steps), "steps": steps},
            source="skill_creation",
            source_url="",
            expires_in_seconds=None,
        )

    # Cache management
    async def run_maintenance(self) -> Dict[str, int]:
        """Run cache maintenance."""
        return await self.db.run_maintenance()

    async def get_cache_stats(self) -> Dict[str, Any]:
        """Get cache statistics."""
        return await self.db.get_stats()

    async def clear_project_cache(self, project_id: str) -> int:
        """Clear all memories for a project."""
        if project_id == "default":
            return 0
        
        if not self.db._pool:
            return 0
        cursor = await self.db._pool.execute(
            "SELECT id FROM memories WHERE project_id = ?", (project_id,)
        )
        rows = await cursor.fetchall()
        
        if not rows:
            return 0
        
        memory_ids = [row["id"] for row in rows]
        
        async with self.db.transaction() as conn:
            placeholders = ",".join(["?" for _ in memory_ids])
            await conn.execute(f"DELETE FROM memories WHERE id IN ({placeholders})", memory_ids)
            await conn.execute(f"DELETE FROM memory_embeddings WHERE memory_id IN ({placeholders})", memory_ids)
        
        await self.db.update_project_stats(project_id)
        return len(memory_ids)

    async def export_project(self, project_id: str) -> Dict[str, Any]:
        """Export project memories."""
        project = await self.get_project(project_id)
        if not project:
            return {}
        
        memories = await self.get_recent(project_id, limit=10000)
        
        return {
            "project": project.to_dict(),
            "memories": [m.to_dict() for m in memories],
            "exported_at": datetime.utcnow().isoformat(),
        }

    async def import_project(self, data: Dict[str, Any], project_id: Optional[str] = None) -> Project:
        """Import project memories."""
        proj_data = data.get("project", {})
        project = await self.create_project(
            name=proj_data.get("name", "Imported Project"),
            description=proj_data.get("description", ""),
            project_id=project_id or proj_data.get("id"),
        )
        
        for mem_data in data.get("memories", []):
            entry = MemoryEntry.from_dict(mem_data)
            entry.project_id = project.id
            await self.db.store_memory(entry)
        
        await self.db.update_project_stats(project.id)
        return project


# Global memory manager instance
memory_manager = MemoryManager()