"""Vision MCP tool definitions and handlers."""

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional

from mcp.types import Tool, TextContent, CallToolResult

from .config import vision_registry
from .schemas import ImageInput, VisionRequest, parse_vision_response, DEFAULT_VISUAL_COMPREHENSION_SCHEMA
from .capture import vision_capture
from .providers import vision_router
from .jobs import vision_job_manager

logger = logging.getLogger(__name__)


def _text_result(obj: Any) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(obj, indent=2, default=str))])


VISION_TOOLS: List[Tool] = [
    Tool(
        name="vision_list_providers",
        description="List configured vision providers, models, key presence, and status.",
        inputSchema={"type": "object", "properties": {}, "required": []},
    ),
    Tool(
        name="vision_analyze",
        description="Analyze one or more images with a vision model. Supports sync or async (background job) mode.",
        inputSchema={
            "type": "object",
            "properties": {
                "images": {"type": "array", "items": {"type": "object"}, "description": "List of ImageInput objects."},
                "context": {"type": "string"},
                "instructions": {"type": "string"},
                "output_schema": {"type": "object"},
                "provider": {"type": "string"},
                "model": {"type": "string"},
                "mode": {"type": "string", "enum": ["sync", "async"], "default": "sync"},
                "detail": {"type": "string", "enum": ["low", "high", "auto"], "default": "high"},
                "max_tokens": {"type": "integer", "default": 2048},
                "temperature": {"type": "number", "default": 0.1},
            },
            "required": ["images", "context", "instructions"],
        },
    ),
    Tool(
        name="vision_job_status",
        description="Check or wait on background vision jobs.",
        inputSchema={
            "type": "object",
            "properties": {
                "job_ids": {"type": "array", "items": {"type": "string"}},
                "wait": {"type": "boolean", "default": False},
                "timeout_seconds": {"type": "number", "default": 90.0},
            },
            "required": ["job_ids"],
        },
    ),
    Tool(
        name="vision_job_cancel",
        description="Cancel a pending/running background vision job.",
        inputSchema={
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
        },
    ),
]


async def tool_vision_list_providers(args: Dict[str, Any]) -> CallToolResult:
    avail = vision_registry.available()
    out = []
    for pid, cfg in avail.items():
        out.append({
            "provider": pid,
            "base_url": vision_registry.get_base_url(pid) or cfg.base_url,
            "default_model": vision_registry.get_model(pid),
            "key_present": bool(vision_registry.get_key(pid)),
            "status": "available",
        })
    # include all providers with key status
    allp = []
    for pid, cfg in vision_registry.available().items():
        allp.append(pid)
    for pid in vision_registry.VISION_PROVIDERS if False else []:
        pass
    # ensure all known providers listed
    full = []
    for pid, cfg in __import__("hermes_web_mcp.vision.config", fromlist=["VISION_PROVIDERS"]).VISION_PROVIDERS.items():
        full.append({
            "provider": pid,
            "base_url": vision_registry.get_base_url(pid) or cfg.base_url,
            "default_model": vision_registry.get_model(pid),
            "key_present": bool(vision_registry.get_key(pid)),
            "status": "available" if pid in avail else "no_key",
        })
    return _text_result(full)


async def tool_vision_analyze(args: Dict[str, Any]) -> CallToolResult:
    images_raw = args["images"]
    image_inputs = [ImageInput(**i) if isinstance(i, dict) else i for i in images_raw]
    req = VisionRequest(
        images=image_inputs,
        context=args["context"],
        instructions=args["instructions"],
        output_schema=args.get("output_schema"),
        provider=args.get("provider"),
        model=args.get("model"),
        mode=args.get("mode", "sync"),
        detail=args.get("detail", "high"),
        max_tokens=args.get("max_tokens", 2048),
        temperature=args.get("temperature", 0.1),
    )

    # We don't have a Camoufox page object here; capture handles url/file/base64.
    # For camoufox_* types, page must be supplied by caller; here we attempt without page.
    page = args.get("_page")

    async def _run():
        messages = await vision_capture.build_messages(req, page=page)
        result = await vision_router.analyze_with_fallback(
            messages=messages,
            provider_override=req.provider,
            model_override=req.model,
            max_tokens=req.max_tokens,
            temperature=req.temperature,
            detail=req.detail,
        )
        parsed = parse_vision_response(result["content"])
        parsed["_meta"] = {
            "provider": result.get("provider"),
            "model": result.get("model"),
            "latency_ms": result.get("latency_ms"),
        }
        return parsed

    if req.mode == "async":
        job_id = vision_job_manager.submit(_run, provider=req.provider, model=req.model)
        return _text_result({"job_id": job_id, "status": "pending", "provider": req.provider, "model": req.model, "submitted_at": __import__("time").time()})

    # sync
    parsed = await _run()
    return _text_result(parsed)


async def tool_vision_job_status(args: Dict[str, Any]) -> CallToolResult:
    job_ids = args["job_ids"]
    wait = args.get("wait", False)
    timeout = args.get("timeout_seconds", 90.0)
    if wait:
        await vision_job_manager.wait(job_ids, timeout=timeout)
    out = {}
    for jid in job_ids:
        job = vision_job_manager.status(jid)
        if job is None:
            out[jid] = {"status": "not_found"}
            continue
        out[jid] = {
            "status": job.status,
            "progress_note": job.progress_note,
            "result": job.result,
            "error": job.error,
            "elapsed_ms": job.elapsed_ms,
            "provider": job.provider,
            "model": job.model,
        }
    return _text_result(out)


async def tool_vision_job_cancel(args: Dict[str, Any]) -> CallToolResult:
    job_id = args["job_id"]
    ok = vision_job_manager.cancel(job_id)
    return _text_result({"job_id": job_id, "cancelled": ok})


async def dispatch_vision_tool(name: str, args: Dict[str, Any]) -> Optional[CallToolResult]:
    if name == "vision_list_providers":
        return await tool_vision_list_providers(args)
    if name == "vision_analyze":
        return await tool_vision_analyze(args)
    if name == "vision_job_status":
        return await tool_vision_job_status(args)
    if name == "vision_job_cancel":
        return await tool_vision_job_cancel(args)
    return None
