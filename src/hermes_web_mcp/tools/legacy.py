"""Generic adapter wrapping legacy tool handlers into BaseTool."""

from __future__ import annotations

from typing import Any, Dict

from .base import BaseTool


class LegacyToolAdapter(BaseTool):
    """Wraps a legacy (name, schema, handler) so it routes through the OOP pipeline."""

    def __init__(self, name: str, description: str, input_schema: Dict[str, Any],
                 handler, timeout_s: float = 60.0):
        self.name = name
        self.description = description
        self.input_schema = input_schema
        self.output_schema = {"type": "object"}
        self.timeout_s = timeout_s
        self._handler = handler

    async def validate_input(self, params):
        return params or {}

    async def execute(self, ctx, params):
        if ctx is None:
            from ..core.container import build_container
            ctx = build_container()
        result = await self._handler(params, app_ctx=ctx)
        if isinstance(result, str):
            try:
                import json
                parsed = json.loads(result)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
            return {"result": result}
        return result
