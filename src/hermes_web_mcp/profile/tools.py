"""Profile MCP tool definitions and handlers."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from mcp.types import Tool, TextContent, CallToolResult

from .manager import ProfileManager

logger = logging.getLogger(__name__)
_manager = ProfileManager()


def _text_result(obj: Any) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(obj, indent=2, default=str))])


PROFILE_TOOLS: List[Tool] = [
    Tool(
        name="profile_get",
        description="Load a profile config from a file path. Returns current profile fields.",
        inputSchema={
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Path to profile JSON file."}},
            "required": ["path"],
        },
    ),
    Tool(
        name="profile_update",
        description="Update a profile from extracted fields. Never overwrites existing non-empty fields unless overwrite=true.",
        inputSchema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "fields": {"type": "object", "description": "Key-value fields to merge into profile."},
                "overwrite": {"type": "boolean", "default": False},
            },
            "required": ["path", "fields"],
        },
    ),
    Tool(
        name="profile_merge_sources",
        description="Merge extracted data from multiple sources (web, images, text) into a profile without overwriting existing info.",
        inputSchema={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "extracted": {"type": "object", "description": "Extracted fields including _sources list."},
                "overwrite": {"type": "boolean", "default": False},
            },
            "required": ["path", "extracted"],
        },
    ),
]


async def tool_profile_get(args: Dict[str, Any]) -> CallToolResult:
    path = args["path"]
    prof = _manager.get_profile(path)
    return _text_result(prof)


async def tool_profile_update(args: Dict[str, Any]) -> CallToolResult:
    path = args["path"]
    fields = args["fields"]
    overwrite = args.get("overwrite", False)
    # Idempotency
    from ..core.idempotency import idempotency_store
    idem_key = args.get("idempotency_key")
    if idem_key:
        rec = idempotency_store.check(idem_key, "profile_update", fields)
        if rec is not None:
            if rec.status == "completed" and rec.payload:
                return _text_result({"idempotent_replay": True, "result": rec.payload})
            if rec.tool_name != "profile_update" or (rec.request_hash != idempotency_store._hash(fields)):
                from ..tools.base import ToolError
                raise ToolError("IDEMPOTENCY_CONFLICT", "conflicting payload for idempotency key", retriable=False)
        else:
            idempotency_store.claim(idem_key, "profile_update", fields)
    added = {}
    for k, v in fields.items():
        ok = _manager.update_field(path, k, v, overwrite=overwrite)
        if ok:
            added[k] = v
    result = {"added": added, "path": path}
    if idem_key:
        idempotency_store.complete(idem_key, result)
    return _text_result(result)


async def tool_profile_merge_sources(args: Dict[str, Any]) -> CallToolResult:
    path = args["path"]
    extracted = args["extracted"]
    overwrite = args.get("overwrite", False)
    from ..core.idempotency import idempotency_store
    idem_key = args.get("idempotency_key")
    if idem_key:
        rec = idempotency_store.check(idem_key, "profile_merge_sources", extracted)
        if rec is not None:
            if rec.status == "completed" and rec.payload:
                return _text_result({"idempotent_replay": True, "result": rec.payload})
            if rec.tool_name != "profile_merge_sources" or (rec.request_hash != idempotency_store._hash(extracted)):
                from ..tools.base import ToolError
                raise ToolError("IDEMPOTENCY_CONFLICT", "conflicting payload for idempotency key", retriable=False)
        else:
            idempotency_store.claim(idem_key, "profile_merge_sources", extracted)
    result = _manager.merge_sources(path, extracted, overwrite=overwrite)
    if idem_key:
        idempotency_store.complete(idem_key, result)
    return _text_result(result)


async def dispatch_profile_tool(name: str, args: Dict[str, Any]) -> Optional[CallToolResult]:
    if name == "profile_get":
        return await tool_profile_get(args)
    elif name == "profile_update":
        return await tool_profile_update(args)
    elif name == "profile_merge_sources":
        return await tool_profile_merge_sources(args)
    return None
