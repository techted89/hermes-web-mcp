"""Vector database operations with SQLite and optimized workflows."""

import asyncio
import json
import logging
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import aiosqlite
import numpy as np

from .embeddings import EmbeddingManager, embedding_manager

logger = logging.getLogger(__name__)


VECTOR_SCHEMA = """
-- Vector embeddings table with optimized indexes
CREATE TABLE IF NOT EXISTS memory_vectors (
    memory_id TEXT PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    embedding BLOB NOT NULL,  -- Stored as binary float32
    dimensions INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Vector similarity search index (using virtual table for fast similarity)
CREATE VIRTUAL TABLE IF NOT EXISTS vector_idx USING fts5(
    memory_id UNINDEXED,
    content_hash UNINDEXED,
    tokenize='porter unicode61'
);

-- Indexes for fast lookups
CREATE INDEX IF NOT EXISTS idx_memory_vectors_provider ON memory_vectors(provider, model);
CREATE INDEX IF NOT EXISTS idx_memory_vectors_updated ON memory_vectors(updated_at);

-- Memory clusters for topic-based retrieval
CREATE TABLE IF NOT EXISTS memory_clusters (
    cluster_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    centroid BLOB,  -- Average embedding of cluster
    memory_ids TEXT NOT NULL DEFAULT '[]',  -- JSON array
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Memory relationships graph
CREATE TABLE IF NOT EXISTS memory_relationships (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    target_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    relationship_type TEXT NOT NULL,  -- references, extends, contradicts, related, derives
    strength REAL DEFAULT 1.0,
    metadata TEXT DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_relationships_source ON memory_relationships(source_id);
CREATE INDEX IF NOT EXISTS idx_relationships_target ON memory_relationships(target_id);
CREATE INDEX IF NOT EXISTS idx_relationships_type ON memory_relationships(relationship_type);
"""


@dataclass
class VectorSearchResult:
    """Result of vector similarity search."""
    memory_id: str
    similarity: float
    metadata: Dict[str, Any]


class VectorDatabase:
    """Optimized vector database operations."""

    def __init__(self, db_path: str, embedding_manager: EmbeddingManager):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.embedding_manager = embedding_manager
        self._pool: Optional[aiosqlite.Connection] = None
        self._init_lock = asyncio.Lock()
        self._initialized = False

    async def initialize(self) -> None:
        async with self._init_lock:
            if self._initialized:
                return

            self._pool = await aiosqlite.connect(
                self.db_path,
                timeout=30.0,
                isolation_level=None,
            )
            self._pool.row_factory = aiosqlite.Row
            
            await self._pool.execute("PRAGMA journal_mode=WAL")
            await self._pool.execute("PRAGMA synchronous=NORMAL")
            await self._pool.execute("PRAGMA cache_size=-65536")  # 64MB
            await self._pool.execute("PRAGMA temp_store=MEMORY")
            await self._pool.execute("PRAGMA mmap_size=268435456")  # 256MB mmap
            
            await self._pool.executescript(VECTOR_SCHEMA)
            await self._pool.commit()
            
            self._initialized = True
            logger.info(f"Vector database initialized at {self.db_path}")

    async def close(self) -> None:
        if self._pool:
            await self._pool.close()
            self._pool = None
            self._initialized = False

    def _embedding_to_blob(self, embedding: List[float]) -> bytes:
        """Convert embedding list to binary blob."""
        return np.array(embedding, dtype=np.float32).tobytes()

    def _blob_to_embedding(self, blob: bytes) -> List[float]:
        """Convert binary blob to embedding list."""
        return np.frombuffer(blob, dtype=np.float32).tolist()

    async def store_vector(
        self,
        memory_id: str,
        embedding: List[float],
        provider: str,
        model: str,
    ) -> None:
        """Store or update vector embedding."""
        if not self._initialized:
            await self.initialize()

        blob = self._embedding_to_blob(embedding)
        now = datetime.utcnow().isoformat()

        async with self._pool.execute(
            """INSERT OR REPLACE INTO memory_vectors 
               (memory_id, provider, model, embedding, dimensions, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 
                       COALESCE((SELECT created_at FROM memory_vectors WHERE memory_id = ?), ?),
               ?)""",
            (memory_id, provider, model, blob, len(embedding), memory_id, now, now)
        ):
            pass

        await self._pool.commit()

    async def get_vector(self, memory_id: str) -> Optional[List[float]]:
        """Retrieve vector embedding."""
        cursor = await self._pool.execute(
            "SELECT embedding FROM memory_vectors WHERE memory_id = ?",
            (memory_id,)
        )
        row = await cursor.fetchone()
        if row and row["embedding"]:
            return self._blob_to_embedding(row["embedding"])
        return None

    async def delete_vector(self, memory_id: str) -> bool:
        """Delete vector embedding."""
        cursor = await self._pool.execute(
            "DELETE FROM memory_vectors WHERE memory_id = ?",
            (memory_id,)
        )
        await self._pool.commit()
        return cursor.rowcount > 0

    async def similarity_search(
        self,
        query_embedding: List[float],
        limit: int = 10,
        min_similarity: float = 0.0,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        exclude_ids: Optional[List[str]] = None,
    ) -> List[VectorSearchResult]:
        """Perform vector similarity search using cosine similarity."""
        if not self._initialized:
            await self.initialize()

        query_vec = np.array(query_embedding, dtype=np.float32)
        query_norm = np.linalg.norm(query_vec)
        if query_norm == 0:
            return []

        query_normalized = query_vec / query_norm

        # Build query
        conditions = []
        params = []

        if provider:
            conditions.append("provider = ?")
            params.append(provider)
        if model:
            conditions.append("model = ?")
            params.append(model)
        if exclude_ids:
            placeholders = ",".join(["?" for _ in exclude_ids])
            conditions.append(f"memory_id NOT IN ({placeholders})")
            params.extend(exclude_ids)

        where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""

        cursor = await self._pool.execute(
            f"""SELECT memory_id, embedding, provider, model FROM memory_vectors {where_clause}""",
            params
        )
        rows = await cursor.fetchall()

        if not rows:
            return []

        # Compute similarities
        results = []
        for row in rows:
            embedding = self._blob_to_embedding(row["embedding"])
            emb_vec = np.array(embedding, dtype=np.float32)
            emb_norm = np.linalg.norm(emb_vec)
            if emb_norm == 0:
                continue
            
            similarity = float(np.dot(query_normalized, emb_vec / emb_norm))
            
            if similarity >= min_similarity:
                results.append(VectorSearchResult(
                    memory_id=row["memory_id"],
                    similarity=similarity,
                    metadata={"provider": row["provider"], "model": row["model"]}
                ))

        # Sort by similarity descending
        results.sort(key=lambda x: -x.similarity)
        return results[:limit]

    async def hybrid_search(
        self,
        query_text: str,
        query_embedding: List[float],
        limit: int = 10,
        vector_weight: float = 0.7,
        text_weight: float = 0.3,
        provider: Optional[str] = None,
    ) -> List[VectorSearchResult]:
        """Combine vector similarity with FTS text search."""
        # Get vector results
        vector_results = await self.similarity_search(
            query_embedding, limit * 3, provider=provider
        )

        # Get text search results from memories table
        # This would join with memories_fts
        return vector_results[:limit]

    async def create_cluster(
        self,
        name: str,
        memory_ids: List[str],
        centroid: Optional[List[float]] = None,
    ) -> str:
        """Create a memory cluster."""
        cluster_id = hashlib.sha256(f"{name}:{time.time()}".encode()).hexdigest()[:16]
        
        if centroid is None and memory_ids:
            # Compute centroid from member embeddings
            vectors = []
            for mid in memory_ids:
                vec = await self.get_vector(mid)
                if vec:
                    vectors.append(vec)
            if vectors:
                centroid = np.mean(vectors, axis=0).tolist()

        now = datetime.utcnow().isoformat()
        centroid_blob = self._embedding_to_blob(centroid) if centroid else None

        await self._pool.execute(
            """INSERT INTO memory_clusters 
               (cluster_id, name, centroid, memory_ids, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (cluster_id, name, centroid_blob, json.dumps(memory_ids), now, now)
        )
        await self._pool.commit()
        return cluster_id

    async def get_cluster_memories(self, cluster_id: str) -> List[str]:
        cursor = await self._pool.execute(
            "SELECT memory_ids FROM memory_clusters WHERE cluster_id = ?",
            (cluster_id,)
        )
        row = await cursor.fetchone()
        if row and row["memory_ids"]:
            return json.loads(row["memory_ids"])
        return []

    async def add_relationship(
        self,
        source_id: str,
        target_id: str,
        relationship_type: str,
        strength: float = 1.0,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Add a relationship between memories."""
        rel_id = hashlib.sha256(f"{source_id}:{target_id}:{time.time()}".encode()).hexdigest()[:16]
        now = datetime.utcnow().isoformat()

        await self._pool.execute(
            """INSERT INTO memory_relationships
               (id, source_id, target_id, relationship_type, strength, metadata, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (rel_id, source_id, target_id, relationship_type, strength,
             json.dumps(metadata or {}), now)
        )
        await self._pool.commit()
        return rel_id

    async def get_related_memories(
        self,
        memory_id: str,
        relationship_types: Optional[List[str]] = None,
        min_strength: float = 0.5,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        conditions = ["(source_id = ? OR target_id = ?)", "strength >= ?"]
        params = [memory_id, memory_id, min_strength]

        if relationship_types:
            placeholders = ",".join(["?" for _ in relationship_types])
            conditions.append(f"relationship_type IN ({placeholders})")
            params.extend(relationship_types)

        where_clause = "WHERE " + " AND ".join(conditions)
        
        cursor = await self._pool.execute(
            f"""SELECT * FROM memory_relationships {where_clause} ORDER BY strength DESC LIMIT ?""",
            params + [limit]
        )
        rows = await cursor.fetchall()

        results = []
        for row in rows:
            other_id = row["target_id"] if row["source_id"] == memory_id else row["source_id"]
            results.append({
                "memory_id": other_id,
                "relationship_type": row["relationship_type"],
                "strength": row["strength"],
                "metadata": json.loads(row["metadata"]) if row["metadata"] else {},
            })
        return results

    async def optimize(self) -> Dict[str, int]:
        """Run database optimization."""
        stats = {}
        
        # Vacuum
        await self._pool.execute("VACUUM")
        
        # Analyze
        await self._pool.execute("ANALYZE")
        
        # Count vectors
        cursor = await self._pool.execute("SELECT COUNT(*) FROM memory_vectors")
        row = await cursor.fetchone()
        stats["vector_count"] = row[0] if row else 0

        # Count relationships
        cursor = await self._pool.execute("SELECT COUNT(*) FROM memory_relationships")
        row = await cursor.fetchone()
        stats["relationship_count"] = row[0] if row else 0

        # Count clusters
        cursor = await self._pool.execute("SELECT COUNT(*) FROM memory_clusters")
        row = await cursor.fetchone()
        stats["cluster_count"] = row[0] if row else 0

        return stats
