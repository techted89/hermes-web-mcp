"""Memory package."""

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
from .embeddings import (
    EmbeddingManager,
    embedding_manager,
    NVIDIAEmbeddingProvider,
    HuggingFaceInferenceProvider,
    LocalONNXProvider,
    EmbeddingConfig,
    EmbeddingProvider,
)
from .manager import memory_manager, MemoryManager
from .manager_v2 import (
    memory_manager_v2,
    MemoryManagerV2,
    MemoryWorkflow,
    InferenceResult,
)

__all__ = [
    # Models
    "MemoryEntry",
    "MemoryType",
    "MemoryPriority",
    "Project",
    "CacheConfig",
    "SearchQuery",
    "SearchResult",
    # Database
    "MemoryDatabase",
    "VectorDatabase",
    "VectorSearchResult",
    # Embeddings
    "EmbeddingManager",
    "embedding_manager",
    "NVIDIAEmbeddingProvider",
    "HuggingFaceInferenceProvider",
    "LocalONNXProvider",
    "EmbeddingConfig",
    "EmbeddingProvider",
    # Managers
    "memory_manager",
    "MemoryManager",
    "memory_manager_v2",
    "MemoryManagerV2",
    "MemoryWorkflow",
    "InferenceResult",
]
