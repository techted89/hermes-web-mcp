"""Memory models and data structures."""

import json
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Union

from ..config import settings


class MemoryType(str, Enum):
    """Types of memory entries."""
    TASK = "task"
    WORKFLOW = "workflow"
    CONTEXT = "context"
    SEARCH_RESULT = "search_result"
    EXTRACTED_CONTENT = "extracted_content"
    BROWSER_SESSION = "browser_session"
    AGENT_NOTE = "agent_note"
    SKILL_EXECUTION = "skill_execution"
    ERROR = "error"
    USER_PREFERENCE = "user_preference"


class MemoryPriority(str, Enum):
    """Memory priority levels."""
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass
class MemoryEntry:
    """A single memory entry."""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    project_id: str = "default"
    memory_type: MemoryType = MemoryType.CONTEXT
    priority: MemoryPriority = MemoryPriority.NORMAL
    title: str = ""
    content: str = ""
    summary: str = ""
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    source: str = ""  # e.g., "web_search", "web_fetch", "user_input"
    source_url: str = ""
    embeddings: Optional[List[float]] = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
    expires_at: Optional[datetime] = None
    access_count: int = 0
    last_accessed: Optional[datetime] = None
    size_bytes: int = 0

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for storage."""
        d = asdict(self)
        d["memory_type"] = self.memory_type.value
        d["priority"] = self.priority.value
        d["created_at"] = self.created_at.isoformat()
        d["updated_at"] = self.updated_at.isoformat()
        d["expires_at"] = self.expires_at.isoformat() if self.expires_at else None
        d["last_accessed"] = self.last_accessed.isoformat() if self.last_accessed else None
        # Don't store embeddings in dict (separate table)
        d.pop("embeddings", None)
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MemoryEntry":
        """Create from dictionary."""
        data = data.copy()
        data["memory_type"] = MemoryType(data["memory_type"])
        data["priority"] = MemoryPriority(data["priority"])
        data["created_at"] = datetime.fromisoformat(data["created_at"])
        data["updated_at"] = datetime.fromisoformat(data["updated_at"])
        if data.get("expires_at"):
            data["expires_at"] = datetime.fromisoformat(data["expires_at"])
        if data.get("last_accessed"):
            data["last_accessed"] = datetime.fromisoformat(data["last_accessed"])
        return cls(**data)


@dataclass
class Project:
    """Project isolation container."""
    id: str
    name: str
    description: str = ""
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
    metadata: Dict[str, Any] = field(default_factory=dict)
    memory_count: int = 0
    total_size_bytes: int = 0
    config: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["created_at"] = self.created_at.isoformat()
        d["updated_at"] = self.updated_at.isoformat()
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Project":
        data = data.copy()
        data["created_at"] = datetime.fromisoformat(data["created_at"])
        data["updated_at"] = datetime.fromisoformat(data["updated_at"])
        return cls(**data)


@dataclass
class CacheConfig:
    """Cache configuration."""
    max_size_mb: int = 500
    max_entries: int = 10000
    default_ttl_seconds: int = 3600  # 1 hour
    cleanup_interval_seconds: int = 300  # 5 minutes
    enable_vector_search: bool = True
    embedding_model: str = "all-MiniLM-L6-v2"  # sentence-transformers model


@dataclass
class SearchQuery:
    """Memory search query."""
    query: str
    project_id: Optional[str] = None
    memory_types: Optional[List[MemoryType]] = None
    tags: Optional[List[str]] = None
    date_from: Optional[datetime] = None
    date_to: Optional[datetime] = None
    min_priority: Optional[MemoryPriority] = None
    limit: int = 10
    offset: int = 0
    use_vector: bool = True
    similarity_threshold: float = 0.7


@dataclass
class SearchResult:
    """Memory search result."""
    entry: MemoryEntry
    score: float
    match_type: str  # "vector", "keyword", "tag", "exact"
    highlights: List[str] = field(default_factory=list)
