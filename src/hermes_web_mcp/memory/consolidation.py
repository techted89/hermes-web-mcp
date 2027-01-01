"""Canonical memory consolidation: capacity enforcement & eviction policy."""

from __future__ import annotations

import os
from typing import Any, Dict, List

from ..config import settings


def memory_db_size_bytes(db_path: str) -> int:
    try:
        return os.path.getsize(os.path.expanduser(db_path))
    except OSError:
        return 0


def enforce_memory_cap(db_path: str, max_size_mb: int = 0) -> Dict[str, Any]:
    """Return a report of current size vs cap. Eviction is delegated to the DB layer."""
    cap = max_size_mb or settings.memory_max_size_mb
    cap_bytes = cap * 1024 * 1024
    size = memory_db_size_bytes(db_path)
    over = size > cap_bytes
    return {
        "db_path": db_path,
        "size_bytes": size,
        "cap_bytes": cap_bytes,
        "over_cap": over,
        "utilization": (size / cap_bytes) if cap_bytes else 0.0,
    }


# Re-export canonical manager (v2 is the enhanced one)
from .manager_v2 import memory_manager_v2 as canonical_memory_manager, MemoryManagerV2

# Backward-compat shims
from .manager import memory_manager, MemoryManager  # noqa: F401
