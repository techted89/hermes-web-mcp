"""Memory database with SQLite and optional vector search."""

import asyncio
import json
import logging
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import aiosqlite

from .models import (
    MemoryEntry,
    MemoryType,
    MemoryPriority,
    Project,
    CacheConfig,
    SearchQuery,
    SearchResult,
)

logger = logging.getLogger(__name__)


SCHEMA = """
-- Projects table
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    metadata TEXT DEFAULT '{}',
    memory_count INTEGER DEFAULT 0,
    total_size_bytes INTEGER DEFAULT 0,
    config TEXT DEFAULT '{}'
);

-- Memory entries table
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    memory_type TEXT NOT NULL,
    priority TEXT NOT NULL,
    title TEXT DEFAULT '',
    content TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    tags TEXT DEFAULT '[]',
    metadata TEXT DEFAULT '{}',
    source TEXT DEFAULT '',
    source_url TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT,
    access_count INTEGER DEFAULT 0,
    last_accessed TEXT,
    size_bytes INTEGER DEFAULT 0,
    -- Full-text search
    fts_content TEXT DEFAULT ''
);

-- FTS5 virtual table for full-text search
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    id UNINDEXED,
    title,
    content,
    summary,
    tags,
    source,
    source_url,
    tokenize='porter unicode61'
);

-- Vector embeddings table (stored as JSON for portability)
CREATE TABLE IF NOT EXISTS memory_embeddings (
    memory_id TEXT PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
    embedding TEXT NOT NULL,  -- JSON array of floats
    model TEXT NOT NULL,
    dimensions INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_memories_project ON memories(project_id);
CREATE INDEX IF NOT EXISTS idx_memories_type ON memories(memory_type);
CREATE INDEX IF NOT EXISTS idx_memories_priority ON memories(priority);
CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at);
CREATE INDEX IF NOT EXISTS idx_memories_expires ON memories(expires_at);
CREATE INDEX IF NOT EXISTS idx_memories_tags ON memories(tags);
CREATE INDEX IF NOT EXISTS idx_memories_source ON memories(source);

-- Triggers to keep FTS in sync
CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(id, title, content, summary, tags, source, source_url)
    VALUES (new.id, new.title, new.content, new.summary, new.tags, new.source, new.source_url);
END;

CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    DELETE FROM memories_fts WHERE id = old.id;
END;

CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    UPDATE memories_fts SET
        title = new.title,
        content = new.content,
        summary = new.summary,
        tags = new.tags,
        source = new.source,
        source_url = new.source_url
    WHERE id = new.id;
END;
"""


class MemoryDatabase:
    """Async SQLite database for memory storage."""

    def __init__(self, db_path: str, config: Optional[CacheConfig] = None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.config = config or CacheConfig()
        self._pool: Optional[aiosqlite.Connection] = None
        self._init_lock = asyncio.Lock()
        self._initialized = False

    async def initialize(self) -> None:
        """Initialize database schema."""
        async with self._init_lock:
            if self._initialized:
                return
            
            self._pool = await aiosqlite.connect(
                self.db_path,
                timeout=30.0,
                isolation_level=None,  # Autocommit
            )
            self._pool.row_factory = aiosqlite.Row
            
            # Enable WAL mode for better concurrency
            await self._pool.execute("PRAGMA journal_mode=WAL")
            await self._pool.execute("PRAGMA synchronous=NORMAL")
            await self._pool.execute("PRAGMA cache_size=-32768")  # 32MB cache
            await self._pool.execute("PRAGMA temp_store=MEMORY")
            
            # Create schema
            await self._pool.executescript(SCHEMA)
            await self._pool.commit()
            
            # Ensure default project exists
            await self._ensure_default_project()
            
            self._initialized = True
            logger.info(f"Memory database initialized at {self.db_path}")

    async def _ensure_default_project(self) -> None:
        """Ensure default project exists."""
        cursor = await self._pool.execute(
            "SELECT id FROM projects WHERE id = 'default'"
        )
        row = await cursor.fetchone()
        if not row:
            now = datetime.utcnow().isoformat()
            await self._pool.execute(
                """INSERT INTO projects (id, name, description, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?)""",
                ("default", "Default Project", "Default project for memory storage", now, now)
            )
            await self._pool.commit()

    async def close(self) -> None:
        """Close database connection."""
        if self._pool:
            await self._pool.close()
            self._pool = None
            self._initialized = False

    @asynccontextmanager
    async def transaction(self):
        """Transaction context manager."""
        if not self._pool:
            raise RuntimeError("Database not initialized")
        await self._pool.execute("BEGIN")
        try:
            yield self._pool
            await self._pool.execute("COMMIT")
        except Exception:
            await self._pool.execute("ROLLBACK")
            raise

    # Project operations
    async def create_project(self, project: Project) -> Project:
        """Create a new project."""
        now = datetime.utcnow().isoformat()
        project.created_at = datetime.fromisoformat(now)
        project.updated_at = datetime.fromisoformat(now)
        
        async with self.transaction() as conn:
            await conn.execute(
                """INSERT INTO projects (id, name, description, created_at, updated_at, metadata, config)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    project.id, project.name, project.description,
                    project.created_at.isoformat(), project.updated_at.isoformat(),
                    json.dumps(project.metadata), json.dumps(project.config)
                )
            )
        return project

    async def get_project(self, project_id: str) -> Optional[Project]:
        """Get project by ID."""
        cursor = await self._pool.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        )
        row = await cursor.fetchone()
        if row:
            return Project.from_dict(dict(row))
        return None

    async def list_projects(self) -> List[Project]:
        """List all projects."""
        cursor = await self._pool.execute("SELECT * FROM projects ORDER BY updated_at DESC")
        rows = await cursor.fetchall()
        return [Project.from_dict(dict(row)) for row in rows]

    async def update_project_stats(self, project_id: str) -> None:
        """Update project memory count and size."""
        cursor = await self._pool.execute(
            """SELECT COUNT(*), COALESCE(SUM(size_bytes), 0)
               FROM memories WHERE project_id = ?""",
            (project_id,)
        )
        row = await cursor.fetchone()
        if row:
            count, size = row
            await self._pool.execute(
                """UPDATE projects SET memory_count = ?, total_size_bytes = ?, updated_at = ?
                   WHERE id = ?""",
                (count, size, datetime.utcnow().isoformat(), project_id)
            )
            await self._pool.commit()

    async def delete_project(self, project_id: str) -> bool:
        """Delete a project and all its memories."""
        if project_id == "default":
            return False  # Cannot delete default project
        
        async with self.transaction() as conn:
            await conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return True

    # Memory operations
    async def store_memory(self, entry: MemoryEntry) -> MemoryEntry:
        """Store a memory entry."""
        if not self._initialized:
            await self.initialize()

        entry.updated_at = datetime.utcnow()
        entry.size_bytes = len(entry.content.encode()) + len(entry.title.encode()) + 100
        
        # Calculate expiration
        if entry.expires_at is None and self.config.default_ttl_seconds > 0:
            from datetime import timedelta
            entry.expires_at = datetime.utcnow() + timedelta(seconds=self.config.default_ttl_seconds)
            # Critical memories don't expire
            if entry.priority == MemoryPriority.CRITICAL:
                entry.expires_at = None

        fts_content = " ".join([
            entry.title, entry.content, entry.summary,
            " ".join(entry.tags), entry.source, entry.source_url
        ])

        async with self.transaction() as conn:
            await conn.execute(
                """INSERT INTO memories 
                   (id, project_id, memory_type, priority, title, content, summary,
                    tags, metadata, source, source_url, created_at, updated_at,
                    expires_at, access_count, last_accessed, size_bytes, fts_content)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    entry.id, entry.project_id, entry.memory_type.value, entry.priority.value,
                    entry.title, entry.content, entry.summary,
                    json.dumps(entry.tags), json.dumps(entry.metadata),
                    entry.source, entry.source_url,
                    entry.created_at.isoformat(), entry.updated_at.isoformat(),
                    entry.expires_at.isoformat() if entry.expires_at else None,
                    entry.access_count, 
                    entry.last_accessed.isoformat() if entry.last_accessed else None,
                    entry.size_bytes, fts_content
                )
            )
            
            # Store embedding if provided
            if entry.embeddings:
                await conn.execute(
                    """INSERT OR REPLACE INTO memory_embeddings 
                       (memory_id, embedding, model, dimensions, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        entry.id, json.dumps(entry.embeddings),
                        self.config.embedding_model, len(entry.embeddings),
                        datetime.utcnow().isoformat()
                    )
                )

        # Update project stats
        await self.update_project_stats(entry.project_id)
        
        # Trigger cleanup if needed
        await self._maybe_cleanup()
        
        return entry

    async def get_memory(self, memory_id: str) -> Optional[MemoryEntry]:
        """Get memory by ID."""
        cursor = await self._pool.execute(
            "SELECT * FROM memories WHERE id = ?", (memory_id,)
        )
        row = await cursor.fetchone()
        if not row:
            return None
        
        entry = self._row_to_entry(row)
        
        # Update access stats
        await self._pool.execute(
            """UPDATE memories SET access_count = access_count + 1, last_accessed = ?
               WHERE id = ?""",
            (datetime.utcnow().isoformat(), memory_id)
        )
        await self._pool.commit()
        
        # Load embedding if exists
        cursor = await self._pool.execute(
            "SELECT embedding FROM memory_embeddings WHERE memory_id = ?", (memory_id,)
        )
        row = await cursor.fetchone()
        if row:
            entry.embeddings = json.loads(row["embedding"])
        
        return entry

    async def update_memory(self, entry: MemoryEntry) -> MemoryEntry:
        """Update an existing memory entry."""
        entry.updated_at = datetime.utcnow()
        entry.size_bytes = len(entry.content.encode()) + len(entry.title.encode()) + 100
        
        fts_content = " ".join([
            entry.title, entry.content, entry.summary,
            " ".join(entry.tags), entry.source, entry.source_url
        ])

        async with self.transaction() as conn:
            await conn.execute(
                """UPDATE memories SET
                    memory_type = ?, priority = ?, title = ?, content = ?, summary = ?,
                    tags = ?, metadata = ?, source = ?, source_url = ?,
                    updated_at = ?, expires_at = ?, size_bytes = ?, fts_content = ?
                   WHERE id = ?""",
                (
                    entry.memory_type.value, entry.priority.value,
                    entry.title, entry.content, entry.summary,
                    json.dumps(entry.tags), json.dumps(entry.metadata),
                    entry.source, entry.source_url,
                    entry.updated_at.isoformat(),
                    entry.expires_at.isoformat() if entry.expires_at else None,
                    entry.size_bytes, fts_content, entry.id
                )
            )
            
            if entry.embeddings:
                await conn.execute(
                    """INSERT OR REPLACE INTO memory_embeddings 
                       (memory_id, embedding, model, dimensions, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        entry.id, json.dumps(entry.embeddings),
                        self.config.embedding_model, len(entry.embeddings),
                        datetime.utcnow().isoformat()
                    )
                )

        await self.update_project_stats(entry.project_id)
        return entry

    async def delete_memory(self, memory_id: str) -> bool:
        """Delete a memory entry."""
        cursor = await self._pool.execute(
            "SELECT project_id FROM memories WHERE id = ?", (memory_id,)
        )
        row = await cursor.fetchone()
        if not row:
            return False
        
        project_id = row["project_id"]
        
        async with self.transaction() as conn:
            await conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            await conn.execute("DELETE FROM memory_embeddings WHERE memory_id = ?", (memory_id,))
        
        await self.update_project_stats(project_id)
        return True

    async def search_memories(self, query: SearchQuery) -> List[SearchResult]:
        """Search memories using FTS and/or vector similarity."""
        results = []
        
        # Build WHERE clause
        conditions = []
        params = []
        
        if query.project_id:
            conditions.append("project_id = ?")
            params.append(query.project_id)
        else:
            # Search all projects by default
            pass
        
        if query.memory_types:
            placeholders = ",".join(["?" for _ in query.memory_types])
            conditions.append(f"memory_type IN ({placeholders})")
            params.extend([t.value for t in query.memory_types])
        
        if query.min_priority:
            priority_order = ["low", "normal", "high", "critical"]
            min_idx = priority_order.index(query.min_priority.value)
            allowed = priority_order[min_idx:]
            placeholders = ",".join(["?" for _ in allowed])
            conditions.append(f"priority IN ({placeholders})")
            params.extend(allowed)
        
        if query.date_from:
            conditions.append("created_at >= ?")
            params.append(query.date_from.isoformat())
        
        if query.date_to:
            conditions.append("created_at <= ?")
            params.append(query.date_to.isoformat())
        
        if query.tags:
            # Tags stored as JSON array, use LIKE for each tag
            for tag in query.tags:
                conditions.append("tags LIKE ?")
                params.append(f'%"{tag}"%')
        
        where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""
        
        # FTS search
        if query.query and query.use_vector is False:
            # Keyword search using FTS
            fts_query = query.query.replace('"', '""')
            fts_sql = f"""
                SELECT m.*, bm25(memories_fts) as rank
                FROM memories m
                JOIN memories_fts ON m.id = memories_fts.id
                {where_clause}
                AND memories_fts MATCH ?
                ORDER BY rank
                LIMIT ? OFFSET ?
            """
            params.append(fts_query)
            params.append(query.limit)
            params.append(query.offset)
            
            cursor = await self._pool.execute(fts_sql, params)
            rows = await cursor.fetchall()
            
            for row in rows:
                entry = self._row_to_entry(row)
                results.append(SearchResult(
                    entry=entry,
                    score=1.0 / (1.0 + row["rank"]),
                    match_type="keyword",
                    highlights=self._extract_highlights(entry, query.query)
                ))
        
        elif query.query and query.use_vector:
            # Vector similarity search (if embeddings available)
            # For now, fall back to keyword search with relevance scoring
            # TODO: Implement actual vector search with sqlite-vec or similar
            results.extend(await self._keyword_search_with_scoring(query, where_clause, params))
        
        else:
            # No query - return recent memories
            sql = f"""
                SELECT * FROM memories
                {where_clause}
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
            """
            params.extend([query.limit, query.offset])
            cursor = await self._pool.execute(sql, params)
            rows = await cursor.fetchall()
            
            for row in rows:
                entry = self._row_to_entry(row)
                results.append(SearchResult(
                    entry=entry,
                    score=1.0,
                    match_type="recent",
                ))
        
        return results

    async def _keyword_search_with_scoring(
        self, query: SearchQuery, where_clause: str, params: List
    ) -> List[SearchResult]:
        """Keyword search with basic TF-IDF-like scoring."""
        search_terms = query.query.lower().split()
        
        sql = f"""
            SELECT * FROM memories
            {where_clause}
            ORDER BY created_at DESC
            LIMIT 1000
        """
        cursor = await self._pool.execute(sql, params)
        rows = await cursor.fetchall()
        
        results = []
        for row in rows:
            entry = self._row_to_entry(row)
            score = self._calculate_relevance(entry, search_terms)
            if score > 0:
                results.append(SearchResult(
                    entry=entry,
                    score=score,
                    match_type="keyword",
                    highlights=self._extract_highlights(entry, query.query)
                ))
        
        results.sort(key=lambda r: -r.score)
        return results[:query.limit]

    def _calculate_relevance(self, entry: MemoryEntry, terms: List[str]) -> float:
        """Calculate simple relevance score."""
        content = (entry.title + " " + entry.content + " " + entry.summary + " " + 
                  " ".join(entry.tags)).lower()
        
        score = 0.0
        for term in terms:
            # Title matches worth more
            score += content.count(term) * 1.0
            score += entry.title.lower().count(term) * 3.0
            score += entry.summary.lower().count(term) * 2.0
            for tag in entry.tags:
                if term in tag.lower():
                    score += 2.0
        
        # Boost by priority
        priority_boost = {"low": 0.5, "normal": 1.0, "high": 1.5, "critical": 2.0}
        score *= priority_boost.get(entry.priority.value, 1.0)
        
        # Recency boost (newer = higher)
        age_hours = (datetime.utcnow() - entry.created_at).total_seconds() / 3600
        if age_hours < 24:
            score *= 1.5
        elif age_hours < 168:  # 1 week
            score *= 1.2
        
        return score

    def _extract_highlights(self, entry: MemoryEntry, query: str) -> List[str]:
        """Extract highlighted snippets."""
        highlights = []
        terms = query.lower().split()
        content = entry.content[:2000]  # First 2000 chars
        
        for term in terms:
            idx = content.lower().find(term)
            if idx >= 0:
                start = max(0, idx - 50)
                end = min(len(content), idx + len(term) + 100)
                snippet = content[start:end]
                if start > 0:
                    snippet = "..." + snippet
                if end < len(content):
                    snippet = snippet + "..."
                highlights.append(snippet)
        
        return highlights[:3]

    def _row_to_entry(self, row: sqlite3.Row) -> MemoryEntry:
        """Convert database row to MemoryEntry."""
        data = dict(row)
        data["memory_type"] = MemoryType(data["memory_type"])
        data["priority"] = MemoryPriority(data["priority"])
        data["created_at"] = datetime.fromisoformat(data["created_at"])
        data["updated_at"] = datetime.fromisoformat(data["updated_at"])
        if data.get("expires_at"):
            data["expires_at"] = datetime.fromisoformat(data["expires_at"])
        if data.get("last_accessed"):
            data["last_accessed"] = datetime.fromisoformat(data["last_accessed"])
        data["tags"] = json.loads(data["tags"]) if data["tags"] else []
        data["metadata"] = json.loads(data["metadata"]) if data["metadata"] else {}
        # Remove FTS-specific fields
        data.pop("fts_content", None)
        data.pop("rank", None)
        return MemoryEntry(**data)

    # Cache management
    async def cleanup_expired(self) -> int:
        """Remove expired memories."""
        now = datetime.utcnow().isoformat()
        
        cursor = await self._pool.execute(
            "SELECT id, project_id FROM memories WHERE expires_at IS NOT NULL AND expires_at < ?",
            (now,)
        )
        rows = await cursor.fetchall()
        
        if not rows:
            return 0
        
        project_ids = set()
        memory_ids = [row["id"] for row in rows]
        for row in rows:
            project_ids.add(row["project_id"])
        
        async with self.transaction() as conn:
            placeholders = ",".join(["?" for _ in memory_ids])
            await conn.execute(f"DELETE FROM memories WHERE id IN ({placeholders})", memory_ids)
            await conn.execute(f"DELETE FROM memory_embeddings WHERE memory_id IN ({placeholders})", memory_ids)
        
        for pid in project_ids:
            await self.update_project_stats(pid)
        
        logger.info(f"Cleaned up {len(memory_ids)} expired memories")
        return len(memory_ids)

    async def cleanup_by_size(self) -> int:
        """Remove oldest low-priority memories if cache exceeds size limit."""
        max_bytes = self.config.max_size_mb * 1024 * 1024
        
        cursor = await self._pool.execute(
            "SELECT COALESCE(SUM(size_bytes), 0) FROM memories"
        )
        row = await cursor.fetchone()
        total_size = row[0] if row else 0
        
        if total_size <= max_bytes:
            return 0
        
        # Need to remove (total_size - max_bytes) bytes
        # Remove oldest low-priority memories first
        to_remove = total_size - max_bytes
        removed = 0
        
        for priority in ["low", "normal", "high"]:  # Never remove critical
            cursor = await self._pool.execute(
                """SELECT id, size_bytes, project_id FROM memories 
                   WHERE priority = ? ORDER BY created_at ASC""",
                (priority,)
            )
            rows = await cursor.fetchall()
            
            memory_ids = []
            project_ids = set()
            for row in rows:
                if removed >= to_remove:
                    break
                memory_ids.append(row["id"])
                project_ids.add(row["project_id"])
                removed += row["size_bytes"]
            
            if memory_ids:
                async with self.transaction() as conn:
                    placeholders = ",".join(["?" for _ in memory_ids])
                    await conn.execute(
                        f"DELETE FROM memories WHERE id IN ({placeholders})", memory_ids
                    )
                    await conn.execute(
                        f"DELETE FROM memory_embeddings WHERE memory_id IN ({placeholders})", memory_ids
                    )
        
        for pid in project_ids:
            await self.update_project_stats(pid)
        
        logger.info(f"Cleaned up {len(memory_ids)} memories to reduce cache size")
        return len(memory_ids)

    async def cleanup_by_count(self) -> int:
        """Remove oldest memories if count exceeds limit."""
        cursor = await self._pool.execute("SELECT COUNT(*) FROM memories")
        row = await cursor.fetchone()
        count = row[0] if row else 0
        
        if count <= self.config.max_entries:
            return 0
        
        to_remove = count - self.config.max_entries
        
        cursor = await self._pool.execute(
            """SELECT id, project_id FROM memories 
               WHERE priority != 'critical' ORDER BY created_at ASC LIMIT ?""",
            (to_remove,)
        )
        rows = await cursor.fetchall()
        
        if not rows:
            return 0
        
        memory_ids = [row["id"] for row in rows]
        project_ids = set(row["project_id"] for row in rows)
        
        async with self.transaction() as conn:
            placeholders = ",".join(["?" for _ in memory_ids])
            await conn.execute(f"DELETE FROM memories WHERE id IN ({placeholders})", memory_ids)
            await conn.execute(f"DELETE FROM memory_embeddings WHERE memory_id IN ({placeholders})", memory_ids)
        
        for pid in project_ids:
            await self.update_project_stats(pid)
        
        logger.info(f"Cleaned up {len(memory_ids)} memories to reduce cache count")
        return len(memory_ids)

    async def _maybe_cleanup(self) -> None:
        """Run cleanup if needed (called after writes)."""
        # Check size
        cursor = await self._pool.execute("SELECT COALESCE(SUM(size_bytes), 0) FROM memories")
        row = await cursor.fetchone()
        total_size = row[0] if row else 0
        max_bytes = self.config.max_size_mb * 1024 * 1024
        
        if total_size > max_bytes:
            await self.cleanup_by_size()
        
        # Check count
        cursor = await self._pool.execute("SELECT COUNT(*) FROM memories")
        row = await cursor.fetchone()
        count = row[0] if row else 0
        
        if count > self.config.max_entries:
            await self.cleanup_by_count()

    async def run_maintenance(self) -> Dict[str, int]:
        """Run all maintenance tasks."""
        results = {}
        results["expired"] = await self.cleanup_expired()
        results["by_size"] = await self.cleanup_by_size()
        results["by_count"] = await self.cleanup_by_count()
        
        # Vacuum to reclaim space
        await self._pool.execute("VACUUM")
        
        return results

    async def get_stats(self) -> Dict[str, Any]:
        """Get database statistics."""
        stats = {}
        
        # Total memories
        cursor = await self._pool.execute("SELECT COUNT(*) FROM memories")
        row = await cursor.fetchone()
        stats["total_memories"] = row[0] if row else 0
        
        # By type
        cursor = await self._pool.execute(
            "SELECT memory_type, COUNT(*) FROM memories GROUP BY memory_type"
        )
        stats["by_type"] = {row[0]: row[1] for row in await cursor.fetchall()}
        
        # By priority
        cursor = await self._pool.execute(
            "SELECT priority, COUNT(*) FROM memories GROUP BY priority"
        )
        stats["by_priority"] = {row[0]: row[1] for row in await cursor.fetchall()}
        
        # By project
        cursor = await self._pool.execute(
            "SELECT project_id, COUNT(*) FROM memories GROUP BY project_id"
        )
        stats["by_project"] = {row[0]: row[1] for row in await cursor.fetchall()}
        
        # Size
        cursor = await self._pool.execute("SELECT COALESCE(SUM(size_bytes), 0) FROM memories")
        row = await cursor.fetchone()
        stats["total_size_mb"] = round((row[0] if row else 0) / (1024 * 1024), 2)
        
        # Expired count
        cursor = await self._pool.execute(
            "SELECT COUNT(*) FROM memories WHERE expires_at IS NOT NULL AND expires_at < ?",
            (datetime.utcnow().isoformat(),)
        )
        row = await cursor.fetchone()
        stats["expired_count"] = row[0] if row else 0
        
        # Embeddings count
        cursor = await self._pool.execute("SELECT COUNT(*) FROM memory_embeddings")
        row = await cursor.fetchone()
        stats["embeddings_count"] = row[0] if row else 0
        
        return stats
