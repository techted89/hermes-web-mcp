"""Enhanced Memory Manager with vector search, automated workflows, and optimized DB."""

import asyncio
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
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
from .vector_db import VectorDatabase, VectorSearchResult
from .embeddings import EmbeddingManager, embedding_manager
from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class MemoryWorkflow:
    """Automated memory workflow definition."""
    name: str
    description: str
    trigger: str  # on_store, on_search, on_schedule, manual
    conditions: Dict[str, Any]
    actions: List[Dict[str, Any]]
    enabled: bool = True


@dataclass
class InferenceResult:
    """Result from LLM inference for memory processing."""
    summary: str
    key_points: List[str]
    entities: List[Dict[str, str]]
    topics: List[str]
    sentiment: str
    importance_score: float
    suggested_tags: List[str]
    related_queries: List[str]


class MemoryManagerV2:
    """Enhanced Memory Manager with vector search, LLM inference, and automated workflows."""

    def __init__(
        self,
        db_path: Optional[str] = None,
        config: Optional[CacheConfig] = None,
        embedding_manager: Optional[EmbeddingManager] = None,
    ):
        db_path = db_path or str(Path(settings.skills_output_dir) / "memory" / "agent_memory_v2.db")
        self.config = config or CacheConfig()
        self.embedding_manager = embedding_manager or EmbeddingManager()
        
        # Core databases
        self.db = MemoryDatabase(db_path, self.config)
        self.vector_db = VectorDatabase(
            str(Path(db_path).with_suffix(".vec.db")),
            self.embedding_manager
        )
        
        self._maintenance_task: Optional[asyncio.Task] = None
        self._running = False
        self._workflows: List[MemoryWorkflow] = []
        self._capture_callbacks: List[Callable[[MemoryEntry], Awaitable[None]]] = []
        self._inference_cache: Dict[str, InferenceResult] = {}

    async def initialize(self) -> None:
        """Initialize all memory systems."""
        await self.db.initialize()
        await self.vector_db.initialize()
        self._running = True
        self._maintenance_task = asyncio.create_task(self._maintenance_loop())
        self._register_default_workflows()
        logger.info("Enhanced Memory Manager V2 initialized")

    async def shutdown(self) -> None:
        self._running = False
        if self._maintenance_task:
            self._maintenance_task.cancel()
            try:
                await self._maintenance_task
            except asyncio.CancelledError:
                pass
        await self.db.close()
        await self.vector_db.close()
        await self.embedding_manager.close_all()
        logger.info("Enhanced Memory Manager V2 shutdown")

    def _register_default_workflows(self) -> None:
        """Register default automated workflows."""
        self._workflows = [
            MemoryWorkflow(
                name="auto_embed",
                description="Automatically generate embeddings for new memories",
                trigger="on_store",
                conditions={"memory_types": ["task", "context", "extracted_content", "search_result"]},
                actions=[{"type": "generate_embedding", "provider": "default"}],
            ),
            MemoryWorkflow(
                name="auto_summarize",
                description="Generate LLM summary for long content",
                trigger="on_store",
                conditions={"min_content_length": 2000},
                actions=[{"type": "llm_summarize", "model": "auto"}],
            ),
            MemoryWorkflow(
                name="auto_tag",
                description="Auto-generate tags from content",
                trigger="on_store",
                conditions={},
                actions=[{"type": "llm_extract_tags", "max_tags": 10}],
            ),
            MemoryWorkflow(
                name="auto_link",
                description="Find and create relationships to existing memories",
                trigger="on_store",
                conditions={"min_similarity": 0.75},
                actions=[{"type": "find_related", "create_relationships": True}],
            ),
            MemoryWorkflow(
                name="periodic_cluster",
                description="Cluster memories by topic",
                trigger="on_schedule",
                conditions={"interval_hours": 24},
                actions=[{"type": "cluster_memories", "min_cluster_size": 3}],
            ),
            MemoryWorkflow(
                name="cleanup_expired",
                description="Remove expired low-priority memories",
                trigger="on_schedule",
                conditions={"interval_hours": 6},
                actions=[{"type": "cleanup", "protect_priority": "high"}],
            ),
        ]

    # ==================== Core Memory Operations ====================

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
        auto_embed: bool = True,
        auto_summarize: bool = True,
        auto_tag: bool = True,
        auto_link: bool = True,
    ) -> MemoryEntry:
        """Store a memory entry with full automation."""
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
        )

        if expires_in_seconds:
            entry.expires_at = datetime.utcnow() + timedelta(seconds=expires_in_seconds)

        # Run pre-store workflows
        await self._run_workflows("on_store", entry, {
            "auto_embed": auto_embed,
            "auto_summarize": auto_summarize,
            "auto_tag": auto_tag,
            "auto_link": auto_link,
        })

        # Store in primary DB
        stored = await self.db.store_memory(entry)

        # Generate and store embedding
        if auto_embed:
            await self._generate_and_store_embedding(stored)

        # Run post-store workflows
        await self._run_workflows("post_store", stored)

        await self._trigger_capture_callbacks(stored)
        return stored

    async def _generate_and_store_embedding(self, entry: MemoryEntry) -> None:
        """Generate embedding for memory entry."""
        try:
            # Prepare text for embedding
            embed_text = f"{entry.title}\n{entry.content}"
            if entry.summary:
                embed_text += f"\n{entry.summary}"

            # Truncate if too long
            if len(embed_text) > 8000:
                embed_text = embed_text[:8000]

            # Generate embedding
            embedding = await self.embedding_manager.embed_single(embed_text)
            
            # Store in vector DB
            provider = self.embedding_manager.default_provider or "default"
            await self.vector_db.store_vector(
                entry.id,
                embedding,
                provider=provider,
                model=self.embedding_manager.get_provider(provider).model_name
                if self.embedding_manager.get_provider(provider) else "unknown",
            )

            # Update memory metadata
            entry.metadata["embedding"] = {
                "provider": provider,
                "dimensions": len(embedding),
                "generated_at": datetime.utcnow().isoformat(),
            }
            await self.db.update_memory(entry)

        except Exception as e:
            logger.warning(f"Failed to generate embedding for {entry.id}: {e}")

    async def recall(self, memory_id: str) -> Optional[MemoryEntry]:
        """Retrieve a memory by ID."""
        return await self.db.get_memory(memory_id)

    async def update_memory(self, memory_id: str, **updates) -> Optional[MemoryEntry]:
        """Update a memory entry."""
        entry = await self.db.get_memory(memory_id)
        if not entry:
            return None

        content_changed = False
        for key, value in updates.items():
            if hasattr(entry, key):
                old_value = getattr(entry, key)
                if old_value != value:
                    setattr(entry, key, value)
                    if key in ("content", "title", "summary"):
                        content_changed = True

        if content_changed:
            # Regenerate embedding
            await self._generate_and_store_embedding(entry)

        return await self.db.update_memory(entry)

    async def forget(self, memory_id: str) -> bool:
        """Delete a memory and its vector."""
        await self.vector_db.delete_vector(memory_id)
        return await self.db.delete_memory(memory_id)

    # ==================== Search Operations ====================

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
        vector_weight: float = 0.7,
        similarity_threshold: float = 0.3,
    ) -> List[SearchResult]:
        """Hybrid search combining vector and text search."""
        if use_vector:
            # Generate query embedding
            query_embedding = await self.embedding_manager.embed_single(query)

            # Vector search
            vector_results = await self.vector_db.similarity_search(
                query_embedding,
                limit=limit * 3,
                min_similarity=similarity_threshold,
            )

            # Get full memory entries
            results = []
            for vr in vector_results:
                entry = await self.db.get_memory(vr.memory_id)
                if entry:
                    # Apply filters
                    if project_id and entry.project_id != project_id:
                        continue
                    if memory_types and entry.memory_type not in memory_types:
                        continue
                    if tags and not any(t in entry.tags for t in tags):
                        continue
                    if date_from and entry.created_at < date_from:
                        continue
                    if date_to and entry.created_at > date_to:
                        continue
                    if min_priority:
                        priority_order = {"low": 0, "normal": 1, "high": 2, "critical": 3}
                        if priority_order.get(entry.priority.value, 0) < priority_order.get(min_priority.value, 0):
                            continue

                    results.append(SearchResult(
                        entry=entry,
                        score=vr.similarity,
                        match_type="vector",
                        highlights=self._extract_highlights(entry, query),
                    ))

                    if len(results) >= limit:
                        break

            if results:
                return results

        # Fallback to text search
        return await self.db.search_memories(SearchQuery(
            query=query,
            project_id=project_id,
            memory_types=memory_types,
            tags=tags,
            date_from=date_from,
            date_to=date_to,
            min_priority=min_priority,
            limit=limit,
            offset=offset,
            use_vector=False,
        ))

    async def search_similar(
        self,
        memory_id: str,
        limit: int = 10,
        min_similarity: float = 0.5,
    ) -> List[SearchResult]:
        """Find memories similar to a given memory."""
        entry = await self.db.get_memory(memory_id)
        if not entry:
            return []

        # Get embedding
        vector = await self.vector_db.get_vector(memory_id)
        if not vector:
            # Generate if missing
            await self._generate_and_store_embedding(entry)
            vector = await self.vector_db.get_vector(memory_id)

        if not vector:
            return []

        vector_results = await self.vector_db.similarity_search(
            vector,
            limit=limit + 1,
            min_similarity=min_similarity,
            exclude_ids=[memory_id],
        )

        results = []
        for vr in vector_results:
            entry = await self.db.get_memory(vr.memory_id)
            if entry:
                results.append(SearchResult(
                    entry=entry,
                    score=vr.similarity,
                    match_type="vector",
                ))
        return results

    async def search_by_relationship(
        self,
        memory_id: str,
        relationship_types: Optional[List[str]] = None,
        max_depth: int = 2,
    ) -> List[Dict[str, Any]]:
        """Traverse memory relationship graph."""
        visited = set()
        results = []

        async def traverse(current_id: str, depth: int):
            if depth > max_depth or current_id in visited:
                return
            visited.add(current_id)

            related = await self.vector_db.get_related_memories(
                current_id,
                relationship_types=relationship_types,
            )
            
            for rel in related:
                other_id = rel["memory_id"]
                if other_id not in visited:
                    entry = await self.db.get_memory(other_id)
                    if entry:
                        results.append({
                            "memory": entry,
                            "relationship": rel["relationship_type"],
                            "strength": rel["strength"],
                            "depth": depth,
                            "path": f"{memory_id} -> {other_id}",
                        })
                    await traverse(other_id, depth + 1)

        await traverse(memory_id, 1)
        return results

    # ==================== Context Building ====================

    async def build_context(
        self,
        query: str,
        project_id: str = "default",
        max_tokens: int = 8000,
        include_types: Optional[List[MemoryType]] = None,
        use_vector: bool = True,
    ) -> Dict[str, Any]:
        """Build optimized context for LLM with citations."""
        include_types = include_types or [
            MemoryType.TASK, MemoryType.WORKFLOW, MemoryType.CONTEXT,
            MemoryType.SEARCH_RESULT, MemoryType.EXTRACTED_CONTENT,
            MemoryType.BROWSER_SESSION,
        ]

        results = await self.search(
            query=query,
            project_id=project_id,
            memory_types=include_types,
            limit=30,
            use_vector=use_vector,
        )

        # Build context with token budget
        context_parts = []
        total_tokens = 0
        sources = []

        for result in results:
            entry = result.entry
            # Estimate tokens (rough: 1 token ≈ 4 chars)
            entry_text = f"[{entry.memory_type.value.upper()}] {entry.title}\n{entry.content}"
            est_tokens = len(entry_text) // 4
            
            if total_tokens + est_tokens > max_tokens:
                break

            context_parts.append(entry_text)
            total_tokens += est_tokens
            sources.append({
                "id": entry.id,
                "type": entry.memory_type.value,
                "title": entry.title,
                "score": result.score,
                "match_type": result.match_type,
                "source": entry.source,
                "url": entry.source_url,
                "created_at": entry.created_at.isoformat(),
            })

        return {
            "query": query,
            "project_id": project_id,
            "memories_used": len(context_parts),
            "total_memories_found": len(results),
            "est_tokens": total_tokens,
            "context": "\n\n---\n\n".join(context_parts),
            "sources": sources,
        }

    # ==================== LLM Inference Integration ====================

    async def _run_llm_inference(
        self,
        prompt: str,
        model: str = "auto",
        max_tokens: int = 1000,
        temperature: float = 0.3,
    ) -> str:
        """Run LLM inference via available free endpoints."""
        # Try NVIDIA Nemotron first
        nvidia_key = os.getenv("NVIDIA_API_KEY")
        if nvidia_key:
            try:
                async with httpx.AsyncClient(timeout=60.0) as client:
                    response = await client.post(
                        "https://integrate.api.nvidia.com/v1/chat/completions",
                        headers={
                            "Authorization": f"Bearer {nvidia_key}",
                            "Content-Type": "application/json",
                        },
                        json={
                            "model": "nvidia/nemotron-3-ultra" if model == "auto" else model,
                            "messages": [{"role": "user", "content": prompt}],
                            "max_tokens": max_tokens,
                            "temperature": temperature,
                        }
                    )
                    response.raise_for_status()
                    return response.json()["choices"][0]["message"]["content"]
            except Exception as e:
                logger.warning(f"NVIDIA inference failed: {e}")

        # Fallback to Hugging Face
        hf_key = os.getenv("HF_API_KEY")
        if hf_key:
            try:
                async with httpx.AsyncClient(timeout=60.0) as client:
                    response = await client.post(
                        "https://api-inference.huggingface.co/models/mistralai/Mixtral-8x7B-Instruct-v0.1",
                        headers={"Authorization": f"Bearer {os.getenv('HF_API_KEY')}"},
                        json={"inputs": prompt, "parameters": {"max_new_tokens": max_tokens, "temperature": temperature}}
                    )
                    response.raise_for_status()
                    return response.json()[0]["generated_text"]
            except Exception as e:
                logger.warning(f"HF inference failed: {e}")

        return ""

    async def llm_summarize(self, content: str, max_length: int = 500) -> str:
        """Generate summary using LLM."""
        cache_key = hashlib.sha256(f"summarize:{content[:500]}".encode()).hexdigest()[:32]
        if cache_key in self._inference_cache:
            return self._inference_cache[cache_key].summary

        prompt = f"""Summarize the following text in {max_length} characters or less, preserving key information:

{content[:8000]}

Summary:"""

        summary = await self._run_llm_inference(prompt, max_tokens=max_length // 4)
        
        result = InferenceResult(
            summary=summary,
            key_points=[],
            entities=[],
            topics=[],
            sentiment="neutral",
            importance_score=0.5,
            suggested_tags=[],
            related_queries=[],
        )
        self._inference_cache[cache_key] = result
        return summary

    async def llm_extract_tags(self, content: str, max_tags: int = 10) -> List[str]:
        """Extract tags from content using LLM."""
        cache_key = hashlib.sha256(f"tags:{content[:500]}".encode()).hexdigest()[:32]
        if cache_key in self._inference_cache:
            return self._inference_cache[cache_key].suggested_tags[:max_tags]

        prompt = f"""Extract up to {max_tags} relevant tags from this text. Return only a comma-separated list:

{content[:5000]}

Tags:"""

        tags_text = await self._run_llm_inference(prompt, max_tokens=100)
        tags = [t.strip() for t in tags_text.split(",") if t.strip()][:max_tags]
        
        result = InferenceResult(
            summary="",
            key_points=[],
            entities=[],
            topics=[],
            sentiment="neutral",
            importance_score=0.5,
            suggested_tags=tags,
            related_queries=[],
        )
        self._inference_cache[cache_key] = result
        return tags

    async def llm_extract_entities(self, content: str) -> List[Dict[str, str]]:
        """Extract named entities from content."""
        prompt = f"""Extract named entities (people, organizations, technologies, products, concepts) from this text. Return as JSON array with "name" and "type" fields:

{content[:5000]}

Entities:"""

        entities_text = await self._run_llm_inference(prompt, max_tokens=500)
        try:
            entities = json.loads(entities_text)
            return entities if isinstance(entities, list) else []
        except json.JSONDecodeError:
            return []

    async def llm_generate_related_queries(self, query: str, count: int = 5) -> List[str]:
        """Generate related search queries."""
        prompt = f"""Generate {count} related search queries for this topic:

Original query: {query}

Related queries:"""

        queries_text = await self._run_llm_inference(prompt, max_tokens=200)
        queries = [q.strip() for q in queries_text.split("\n") if q.strip()]
        return queries[:count]

    # ==================== Automated Workflows ====================

    async def _run_workflows(self, trigger: str, entry: MemoryEntry, context: Dict[str, Any]) -> None:
        """Execute matching workflows."""
        for workflow in self._workflows:
            if not workflow.enabled or workflow.trigger != trigger:
                continue

            # Check conditions
            if not self._check_conditions(workflow.conditions, entry, context):
                continue

            # Execute actions
            for action in workflow.actions:
                try:
                    await self._execute_action(action, entry, context)
                except Exception as e:
                    logger.warning(f"Workflow action failed: {e}")

    def _check_conditions(self, conditions: Dict[str, Any], entry: MemoryEntry, context: Dict[str, Any]) -> bool:
        for key, value in conditions.items():
            if key == "memory_types" and entry.memory_type not in value:
                return False
            if key == "min_content_length" and len(entry.content) < value:
                return False
            if key == "min_similarity" and context.get("similarity", 1.0) < value:
                return False
        return True

    async def _execute_action(self, action: Dict[str, Any], entry: MemoryEntry, context: Dict[str, Any]) -> None:
        action_type = action.get("type")
        
        if action_type == "generate_embedding":
            provider = action.get("provider", "default")
            await self._generate_and_store_embedding(entry)
        
        elif action_type == "llm_summarize":
            if not entry.summary and len(entry.content) > 500:
                entry.summary = await self.llm_summarize(entry.content)
                await self.db.update_memory(entry)
        
        elif action_type == "llm_extract_tags":
            if not entry.tags:
                tags = await self.llm_extract_tags(entry.content, action.get("max_tags", 10))
                entry.tags.extend(tags)
                await self.db.update_memory(entry)
        
        elif action_type == "find_related":
            similar = await self.search_similar(entry.id, limit=5, min_similarity=action.get("min_similarity", 0.75))
            if action.get("create_relationships") and similar:
                for sim in similar:
                    await self.vector_db.add_relationship(
                        entry.id,
                        sim.entry.id,
                        "related",
                        strength=sim.score,
                        metadata={"auto_created": True, "similarity": sim.score}
                    )

    # ==================== Automated Maintenance ====================

    async def _maintenance_loop(self) -> None:
        while self._running:
            try:
                await asyncio.sleep(self.config.cleanup_interval_seconds)
                if self._running:
                    await self._run_scheduled_workflows()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Maintenance error: {e}")

    async def _run_scheduled_workflows(self) -> None:
        for workflow in self._workflows:
            if not workflow.enabled or workflow.trigger != "on_schedule":
                continue

            interval = workflow.conditions.get("interval_hours", 24)
            # Simple check - in production, track last run time
            if True:  # Would check last_run + interval
                for action in workflow.actions:
                    try:
                        if action["type"] == "cluster_memories":
                            await self._cluster_memories(action.get("min_cluster_size", 3))
                        elif action["type"] == "cleanup":
                            await self._cleanup_memories(action.get("protect_priority", "high"))
                    except Exception as e:
                        logger.warning(f"Scheduled workflow failed: {e}")

    async def _cluster_memories(self, min_cluster_size: int = 3) -> int:
        """Cluster memories by embedding similarity."""
        # Get all memories with embeddings
        cursor = await self.vector_db._pool.execute(
            "SELECT memory_id FROM memory_vectors"
        )
        rows = await cursor.fetchall()
        memory_ids = [row["memory_id"] for row in rows]

        if len(memory_ids) < min_cluster_size:
            return 0

        # Get embeddings
        vectors = {}
        for mid in memory_ids:
            vec = await self.vector_db.get_vector(mid)
            if vec:
                memory_ids[mid] = vec

        # Simple clustering (in production, use sklearn or FAISS)
        # This is a placeholder - real implementation would use proper clustering
        return 0

    async def _cleanup_memories(self, protect_priority: str = "high") -> int:
        """Remove expired low-priority memories."""
        protected_priorities = {"critical", "high"} if protect_priority == "high" else {"critical"}
        return await self.db.run_maintenance()

    # ==================== Project Operations ====================

    async def create_project(
        self, name: str, description: str = "", project_id: Optional[str] = None,
        config: Optional[Dict[str, Any]] = None
    ) -> Project:
        project = Project(
            id=project_id or uuid.uuid4().hex[:16],
            name=name,
            description=description,
            config=config or {},
        )
        return await self.db.create_project(project)

    async def get_project(self, project_id: str) -> Optional[Project]:
        return await self.db.get_project(project_id)

    async def list_projects(self) -> List[Project]:
        return await self.db.list_projects()

    async def switch_project(self, project_id: str) -> Project:
        project = await self.get_project(project_id)
        if not project:
            project = await self.create_project(project_id, f"Auto-created project: {project_id}")
        return project

    # ==================== Cache Management ====================

    async def run_maintenance(self) -> Dict[str, int]:
        """Run full maintenance on all databases."""
        db_results = await self.db.run_maintenance()
        vec_results = await self.vector_db.optimize()
        return {**db_results, **vec_results}

    async def get_cache_stats(self) -> Dict[str, Any]:
        db_stats = await self.db.get_stats()
        vec_stats = await self.vector_db.optimize()
        return {
            "primary_db": db_stats,
            "vector_db": vec_stats,
            "embedding_cache_size": len(self.embedding_manager.providers),
            "inference_cache_size": len(self._inference_cache),
        }

    async def clear_project_cache(self, project_id: str) -> int:
        if project_id == "default":
            return 0
        # Delete vectors for project memories
        # Then delete memories
        return await self.db.clear_project_cache(project_id)

    async def export_project(self, project_id: str) -> Dict[str, Any]:
        project = await self.get_project(project_id)
        if not project:
            return {}
        
        memories = await self.get_recent(project_id, limit=10000)
        vectors = {}
        for m in memories:
            vec = await self.vector_db.get_vector(m.id)
            if vec:
                vectors[m.id] = vec

        return {
            "project": project.to_dict(),
            "memories": [m.to_dict() for m in memories],
            "vectors": vectors,
            "exported_at": datetime.utcnow().isoformat(),
        }

    async def import_project(self, data: Dict[str, Any], project_id: Optional[str] = None) -> Project:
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
            
            # Import vector if available
            if mem_data.get("id") in data.get("vectors", {}):
                await self.vector_db.store_vector(
                    entry.id,
                    data["vectors"][mem_data["id"]],
                    provider="imported",
                    model="unknown",
                )

        await self.db.update_project_stats(project.id)
        return project

    # ==================== Integration Helpers ====================

    async def capture_search_results(
        self,
        query: str,
        results: List[Dict[str, Any]],
        project_id: str = "default",
        engine: str = "unknown",
    ) -> MemoryEntry:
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
        return await self.remember(
            content=f"URL: {url}\nTitle: {title}\n\n{markdown[:5000]}",
            title=f"Page: {title[:100]}",
            memory_type=MemoryType.EXTRACTED_CONTENT,
            project_id=project_id,
            priority=MemoryPriority.NORMAL,
            tags=["extracted", "web-page", extraction_method, "auto-captured"],
            metadata={"url": url, "extraction_method": extraction_method, "content_length": len(content)},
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
            expires_in_seconds=86400 * 30,
        )

    async def get_recent(
        self,
        project_id: str = "default",
        limit: int = 20,
        memory_types: Optional[List[MemoryType]] = None,
    ) -> List[MemoryEntry]:
        return await self.db.get_recent(project_id, limit, memory_types)

    def register_capture_callback(self, callback: Callable[[MemoryEntry], Awaitable[None]]) -> None:
        self._capture_callbacks.append(callback)

    async def _trigger_capture_callbacks(self, entry: MemoryEntry) -> None:
        for callback in self._capture_callbacks:
            try:
                await callback(entry)
            except Exception as e:
                logger.warning(f"Capture callback failed: {e}")

    def _extract_highlights(self, entry: MemoryEntry, query: str) -> List[str]:
        highlights = []
        terms = query.lower().split()
        content = entry.content[:2000]
        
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


# Global instance
memory_manager_v2 = MemoryManagerV2()
