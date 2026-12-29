"""OOP BaseTool wrappers for vision tools (migration example)."""

from __future__ import annotations

from typing import Any, Dict

from .base import BaseTool
from ..vision.config import vision_registry


class VisionListProvidersTool(BaseTool):
    name = "vision_list_providers"
    description = "List configured vision providers, models, key presence, and status."
    input_schema = {"type": "object", "properties": {}, "required": []}
    timeout_s = 10.0

    async def validate_input(self, params):
        return params or {}

    async def execute(self, ctx, params):
        avail = vision_registry.available()
        out = []
        for pid, cfg in (avail or {}).items():
            out.append({
                "provider": pid,
                "base_url": getattr(vision_registry, "get_base_url", lambda x: None)(pid) or getattr(cfg, "base_url", ""),
                "default_model": getattr(cfg, "default_model", ""),
                "key_present": True,
            })
        return {"providers": out, "count": len(out)}
