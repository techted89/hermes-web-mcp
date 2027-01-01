"""Tool registry with startup validation."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .base import BaseTool


class ToolRegistry:
    def __init__(self):
        self._tools: Dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool name: {tool.name}")
        if not tool.name:
            raise ValueError("Tool missing name")
        if not tool.input_schema:
            raise ValueError(f"Tool {tool.name} missing input_schema")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[BaseTool]:
        return self._tools.get(name)

    def list_tools(self) -> List[BaseTool]:
        return list(self._tools.values())

    def names(self) -> List[str]:
        return list(self._tools.keys())

    def __len__(self) -> int:
        return len(self._tools)

    def validate_count(self, expected: int = 52) -> None:
        if len(self._tools) != expected:
            raise RuntimeError(f"Expected {expected} tools, got {len(self._tools)}")


def build_default_registry() -> ToolRegistry:
    """Build registry from existing TOOLS list (bridge until full migration)."""
    from hermes_web_mcp.server import TOOLS
    reg = ToolRegistry()
    # Bridge: wrap each mcp.types.Tool as a lightweight adapter
    for t in TOOLS:
        adapter = _MCPToolAdapter(t)
        reg.register(adapter)
    return reg


class _MCPToolAdapter(BaseTool):
    def __init__(self, mcp_tool):
        self.name = mcp_tool.name
        self.description = mcp_tool.description or ""
        self.input_schema = mcp_tool.input_schema or {}
        self._mcp = mcp_tool

    async def validate_input(self, params):
        return params

    async def execute(self, ctx, params):
        raise NotImplementedError("Legacy tool - dispatch via server.handle_call_tool")


def build_legacy_registry() -> ToolRegistry:
    """Registry of every tool routed through BaseTool via LegacyToolAdapter.

    All 55 tools share the BaseTool template method (validate -> before_execute ->
    execute -> normalize -> on_error) with duration and correlation tracking.
    The execute step delegates to the existing server dispatcher.
    """
    from hermes_web_mcp.server import TOOLS, handle_call_tool
    from mcp.types import CallToolRequestParams
    from .legacy import LegacyToolAdapter

    reg = ToolRegistry()

    def _make_handler(name):
        async def handler(args, app_ctx=None):
            result = await handle_call_tool(None, CallToolRequestParams(name=name, arguments=args or {}), app_ctx=app_ctx)
            if result.content and hasattr(result.content[0], "text"):
                return result.content[0].text
            return result
        return handler

    for t in TOOLS:
        adapter = LegacyToolAdapter(
            name=t.name,
            description=t.description or "",
            input_schema=t.input_schema or {},
            handler=_make_handler(t.name),
            timeout_s=60.0,
        )
        reg.register(adapter)

    return reg
