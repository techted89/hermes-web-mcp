"""MCP Tool Server Wrapper for Camoucat.

Exposes Camoucat browser automation as MCP tools over stdio or HTTP/SSE.
Allows multiple agents to share warm browser sessions with stateful tools.
"""

import asyncio
import base64
import json
import logging
import os
import signal
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Callable, Awaitable

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.server.context import ServerRequestContext
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    Tool,
    TextContent,
    ImageContent,
    EmbeddedResource,
    PaginatedRequestParams,
)
import mcp.types as types
from pydantic import BaseModel, Field

from ..config import settings
from ..browser.manager import browser_manager
from ..browser.actions import BrowserAction, BrowserActionType, execute_browser_steps
from ..stealth import StealthKit, HumanizerConfig, STEALTH_PRESETS
from ..personas import persona_manager, PersonaProfile
from ..challenges import challenge_handler, PageState
from ..audit import audit_orchestrator, run_pre_flight_audit
from ..personas import PersonaProfile, ProxyConfig, BrowserFingerprint, ProxyType
from ..extraction import extract_markdown, extract_structured
from ..challenges import navigate_with_challenge_handling
from ..escalation import (
    TieredExecutor,
    EngineTier,
    RouteDecision,
    EscalationResult,
    tiered_executor,
    route_and_execute,
    classify_target,
    get_routing_decision,
    Tier1CurlCffi,
    Tier2Camoucat,
    Tier3Camouwolf,
    Tier3Patchright,
)
from ..addons import extension_manager, load_extensions
from ..preflight import preflight_vetter, run_preflight_check
from ..audit import audit_orchestrator, run_pre_flight_audit
from ..personas import PersonaProfile, ProxyConfig, BrowserFingerprint, ProxyType
from ..extraction import extract_markdown, extract_structured
from ..challenges import navigate_with_challenge_handling
from ..scrapling import ElementTracker, create_element_tracker

logger = logging.getLogger(__name__)


@dataclass
class SessionState:
    """State for a persistent browser session."""
    session_id: str
    persona_id: Optional[str]
    context: Any  # Camoucat context
    page: Any  # Playwright page
    created_at: datetime
    last_used: datetime
    stealth_preset: str = "balanced"
    cookies: List[Dict[str, Any]] = field(default_factory=list)
    local_storage: Dict[str, str] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)


class CamoucatMCPServer:
    """MCP Server wrapper for Camoucat browser automation."""
    
    def __init__(
        self,
        server_name: str = "camoucat-mcp",
        host: str = "0.0.0.0",
        port: int = 8765,
        max_sessions: int = 10,
        session_ttl_minutes: int = 60,
    ):
        self.server_name = server_name
        self.host = host
        self.port = port
        self.max_sessions = max_sessions
        self.session_ttl = timedelta(minutes=session_ttl_minutes)
        
        # Session management
        self.sessions: Dict[str, SessionState] = {}
        self._session_lock = asyncio.Lock()
        
        # MCP Server
        self.mcp_server = Server(server_name)
        self._setup_mcp_handlers()
        
        # FastAPI for HTTP transport
        self.http_app = FastAPI(title=f"{server_name} HTTP Transport")
        self._setup_http_routes()
        
        # WebSocket for real-time
        self._ws_connections: Dict[str, WebSocket] = {}
        
        # Tiered executor
        from ..escalation import tiered_executor
        self.tiered_executor = tiered_executor
    
    def _setup_mcp_handlers(self):
        """Set up MCP protocol handlers."""
        self.mcp_server.on_list_tools = self._handle_list_tools
        self.mcp_server.on_call_tool = self._handle_call_tool
    
    def _setup_http_routes(self):
        """Set up FastAPI routes for HTTP transport."""
        
        @self.http_app.get("/health")
        async def health():
            return {"status": "ok", "server": self.server_name}
        
        @self.http_app.get("/sessions")
        async def list_sessions():
            async with self._session_lock:
                return {
                    "sessions": [
                        {
                            "session_id": s.session_id,
                            "persona_id": s.persona_id,
                            "created_at": s.created_at.isoformat(),
                            "last_used": s.last_used.isoformat(),
                            "stealth_preset": s.stealth_preset,
                        }
                        for s in self.sessions.values()
                    ]
                }
        
        @self.http_app.post("/sessions")
        async def create_session(request: Request):
            data = await request.json()
            session = await self.create_session(
                persona_id=data.get("persona_id"),
                stealth_preset=data.get("stealth_preset", "balanced"),
            )
            return {"session_id": session.session_id}
        
        @self.http_app.delete("/sessions/{session_id}")
        async def delete_session(session_id: str):
            success = await self.delete_session(session_id)
            return {"deleted": success}
        
        @self.http_app.websocket("/ws/{session_id}")
        async def websocket_endpoint(websocket: WebSocket, session_id: str):
            await self._handle_websocket(websocket, session_id)
        
        @self.http_app.post("/mcp")
        async def mcp_endpoint(request: Request):
            """MCP Streamable HTTP endpoint."""
            body = await request.json()
            # This would need proper MCP protocol handling
            return JSONResponse({
                "jsonrpc": "2.0",
                "id": body.get("id"),
                "result": {"tools": [t.name for t in TOOLS]}
            })
    
    async def _handle_list_tools(
        self,
        context: ServerRequestContext,
        params: Optional[PaginatedRequestParams] = None,
    ) -> ListToolsResult:
        return ListToolsResult(tools=TOOLS)
    
    async def _handle_call_tool(
        self,
        context: ServerRequestContext,
        params: CallToolRequestParams,
    ) -> CallToolResult:
        name = params.name
        args = params.arguments or {}
        
        try:
            if name == "camoucat_navigate":
                return await self.tool_navigate(args)
            elif name == "camoucat_extract":
                return await self.tool_extract(args)
            elif name == "camoucat_interact":
                return await self.tool_interact(args)
            elif name == "camoucat_screenshot":
                return await self.tool_screenshot(args)
            elif name == "camoucat_session":
                return await self.tool_session(args)
            elif name == "camoucat_extract_markdown":
                return await self.tool_extract_markdown(args)
            elif name == "camoucat_save_session":
                return await self.tool_save_session(args)
            elif name == "camoucat_load_session":
                return await self.tool_load_session(args)
            elif name == "camoucat_audit":
                return await self.tool_audit(args)
            elif name == "camoucat_tiered_execute":
                return await self.tool_tiered_execute(args)
            elif name == "camoucat_route_decision":
                return await self.tool_route_decision(args)
            else:
                raise ValueError(f"Unknown tool: {name}")
        except Exception as e:
            logger.error(f"Tool {name} failed: {e}")
            return CallToolResult(
                content=[TextContent(type="text", text=f"Error: {str(e)}")],
                isError=True,
            )
    
    # ==================== Session Management ====================
    
    async def create_session(
        self,
        persona_id: Optional[str] = None,
        stealth_preset: str = "balanced",
        proxy: Optional[Dict] = None,
    ) -> SessionState:
        """Create a new browser session."""
        async with self._session_lock:
            if len(self.sessions) >= self.max_sessions:
                # Clean up oldest expired session
                await self._cleanup_expired()
                if len(self.sessions) >= self.max_sessions:
                    raise HTTPException(503, "Max sessions reached")
            
            session_id = uuid.uuid4().hex[:16]
            
            # Import here to avoid circular imports
            from camoucat.async_api import AsyncCamoucat
            from ..personas import persona_manager
            from ..stealth import STEALTH_PRESETS
            
            # Get persona if provided
            profile = None
            if persona_id:
                profile = persona_manager.get(persona_id)
            
            # Create Camoucat context
            context = AsyncCamoucat(
                os="windows",
                headless=True,
                humanize=True,
                geoip=True,
                proxy=proxy,
                persistent_context=True,
                user_data_dir=f"./sessions/{session_id}",
            )
            await context.__aenter__()
            
            # Get page
            page = context.browser.contexts[0].pages[0] if context.browser.contexts else await context.new_page()
            
            # Apply persona if provided
            if profile:
                # Apply persona fingerprint to context
                pass  # Would apply via CDP
            
            session = SessionState(
                session_id=session_id,
                persona_id=persona_id,
                context=context,
                page=page,
                created_at=datetime.utcnow(),
                last_used=datetime.utcnow(),
                stealth_preset=stealth_preset,
            )
            
            self.sessions[session_id] = session
            logger.info(f"Created session {session_id} with persona {persona_id}")
            
            return session
    
    async def get_session(self, session_id: str) -> Optional[SessionState]:
        async with self._session_lock:
            session = self.sessions.get(session_id)
            if session:
                session.last_used = datetime.utcnow()
            return session
    
    async def delete_session(self, session_id: str) -> bool:
        async with self._session_lock:
            session = self.sessions.pop(session_id, None)
            if session:
                await session.context.__aexit__(None, None, None)
                return True
            return False
    
    async def _cleanup_expired(self) -> None:
        now = datetime.utcnow()
        expired = [
            sid for sid, session in self.sessions.items()
            if now - session.last_used > self.session_ttl
        ]
        for sid in expired:
            await self.delete_session(sid)
    
    # ==================== MCP Tool Handlers ====================
    
    async def tool_navigate(self, args: Dict[str, Any]) -> CallToolResult:
        """Navigate to URL with stealth."""
        session_id = args.get("session_id")
        url = args.get("url")
        wait_until = args.get("wait_until", "networkidle")
        timeout = args.get("timeout_ms", 30000)
        
        session = await self.get_session(session_id) if session_id else await self.create_session()
        if not session:
            raise ValueError("Invalid session")
        
        session.last_used = datetime.utcnow()
        
        try:
            response = await session.page.goto(url, wait_until=wait_until, timeout=timeout)
            await session.page.wait_for_timeout(1000)
            
            return CallToolResult(
                content=[TextContent(type="text", text=json.dumps({
                    "url": session.page.url,
                    "title": await session.page.title(),
                    "status": response.status if response else None,
                    "state": "OK",
                }))],
            )
        except Exception as e:
            return CallToolResult(
                content=[TextContent(type="text", text=f"Navigation failed: {e}")],
                isError=True,
            )
    
    async def tool_extract(self, args: Dict[str, Any]) -> CallToolResult:
        """Extract page content."""
        session_id = args.get("session_id")
        method = args.get("method", "markdown")
        selector = args.get("selector")
        
        session = await self.get_session(session_id)
        if not session:
            raise ValueError("Invalid session")
        
        session.last_used = datetime.utcnow()
        
        if selector:
            content = await session.page.locator(selector).inner_html()
        else:
            content = await session.page.content()
        
        if method == "markdown":
            from ..extraction import extract_markdown
            result = extract_markdown(content, session.page.url)
        else:
            result = {"html": content, "url": session.page.url}
        
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(result))],
        )
    
    async def tool_interact(self, args: Dict[str, Any]) -> CallToolResult:
        """Execute human-like interaction sequence."""
        session_id = args.get("session_id")
        actions = args.get("actions", [])
        stealth_preset = args.get("stealth_preset", "balanced")
        
        session = await self.get_session(session_id)
        if not session:
            raise ValueError("Invalid session")
        
        from ..stealth import STEALTH_PRESETS, StealthKit
        
        config = STEALTH_PRESETS.get(args.get("stealth_preset", "balanced"))
        stealth_kit = StealthKit(session.page, config)
        
        results = await stealth_kit.interact_humanlike(actions)
        
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps({
                "results": results,
            }))],
        )
    
    async def tool_screenshot(self, args: Dict[str, Any]) -> CallToolResult:
        """Take screenshot."""
        session_id = args.get("session_id")
        full_page = args.get("full_page", False)
        
        session = await self.get_session(session_id)
        if not session:
            raise ValueError("Invalid session")
        
        screenshot = await session.page.screenshot(full_page=full_page)
        import base64
        encoded = base64.b64encode(screenshot).decode()
        
        return CallToolResult(
            content=[
                ImageContent(type="image", data=encoded, mimeType="image/png"),
                TextContent(type="text", text=f"Screenshot: {len(screenshot)} bytes"),
            ],
        )
    
    async def tool_session(self, args: Dict[str, Any]) -> CallToolResult:
        """Manage browser sessions."""
        action = args.get("action")
        session_id = args.get("session_id")
        
        if action == "create":
            session = await self.create_session(
                persona_id=args.get("persona_id"),
                stealth_preset=args.get("stealth_preset", "balanced"),
            )
            return CallToolResult(content=[TextContent(type="text", text=json.dumps({
                "session_id": session.session_id,
                "created": True,
            }))])
        
        elif action == "delete":
            success = await self.delete_session(session_id)
            return CallToolResult(content=[TextContent(type="text", text=json.dumps({
                "deleted": success,
            }))])
        
        elif action == "list":
            sessions = []
            async with self._session_lock:
                for s in self.sessions.values():
                    sessions.append({
                        "session_id": s.session_id,
                        "persona_id": s.persona_id,
                        "created_at": s.created_at.isoformat(),
                        "last_used": s.last_used.isoformat(),
                    })
            return CallToolResult(content=[TextContent(type="text", text=json.dumps({
                "sessions": sessions,
            }))])
        
        elif action == "save_state":
            session = await self.get_session(session_id)
            if not session:
                raise ValueError("Invalid session")
            
            cookies = await session.context.cookies()
            storage = await session.page.evaluate("() => ({localStorage: {...localStorage}, sessionStorage: {...sessionStorage}})")
            
            return CallToolResult(content=[TextContent(type="text", text=json.dumps({
                "cookies": cookies,
                "local_storage": storage.get("localStorage", {}),
                "session_storage": storage.get("sessionStorage", {}),
            }))])
        
        elif action == "load_state":
            session = await self.get_session(session_id)
            if not session:
                raise ValueError("Invalid session")
            
            state = args.get("state", {})
            if state.get("cookies"):
                await session.context.add_cookies(state["cookies"])
            if state.get("local_storage"):
                await session.page.evaluate(
                    f"Object.assign(localStorage, {json.dumps(state['local_storage'])})"
                )
            if state.get("session_storage"):
                await session.page.evaluate(
                    f"Object.assign(sessionStorage, {json.dumps(state['session_storage'])})"
                )
            
            return CallToolResult(content=[TextContent(type="text", text=json.dumps({
                "loaded": True,
            }))])
        
        raise ValueError(f"Unknown session action: {action}")
    
    async def tool_extract_markdown(self, args: Dict[str, Any]) -> CallToolResult:
        """Extract page as clean Markdown."""
        session_id = args.get("session_id")
        selector = args.get("selector")
        
        session = await self.get_session(session_id)
        if not session:
            raise ValueError("Invalid session")
        
        if selector:
            html = await session.page.locator(selector).inner_html()
        else:
            html = await session.page.content()
        
        markdown = trafilatura.extract(
            html,
            output_format="markdown",
            include_links=True,
            include_images=True,
            include_tables=True,
            include_images=True,
        ) or ""
        
        return CallToolResult(content=[TextContent(type="text", text=markdown)])
    
    async def tool_save_session(self, args: Dict[str, Any]) -> CallToolResult:
        """Save session state to disk."""
        session_id = args.get("session_id")
        path = args.get("path", f"./sessions/{session_id}_state.json")
        
        session = await self.get_session(session_id)
        if not session:
            raise ValueError("Invalid session")
        
        cookies = await session.context.cookies()
        storage = await session.page.evaluate("() => ({localStorage: {...localStorage}, sessionStorage: {...sessionStorage}})")
        
        state = {
            "session_id": session.session_id,
            "persona_id": session.persona_id,
            "cookies": cookies,
            "local_storage": storage.get("localStorage", {}),
            "session_storage": storage.get("sessionStorage", {}),
            "saved_at": datetime.utcnow().isoformat(),
        }
        
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            json.dump(state, f, indent=2)
        
        return CallToolResult(content=[TextContent(type="text", text=json.dumps({
            "saved": True,
            "path": path,
        }))])
    
    async def tool_load_session(self, args: Dict[str, Any]) -> CallToolResult:
        """Load session state from disk."""
        path = args.get("path")
        session_id = args.get("session_id")
        
        if not path:
            raise ValueError("path is required")
        
        with open(path) as f:
            state = json.load(f)
        
        session = await self.get_session(session_id)
        if not session:
            session = await self.create_session(persona_id=state.get("persona_id"))
        
        if state.get("cookies"):
            await session.context.add_cookies(state["cookies"])
        if state.get("local_storage"):
            await session.page.evaluate(f"Object.assign(localStorage, {json.dumps(state['local_storage'])})")
        if state.get("session_storage"):
            await session.page.evaluate(f"Object.assign(sessionStorage, {json.dumps(state['session_storage'])})")
        
        return CallToolResult(content=[TextContent(type="text", text=json.dumps({
            "loaded": True,
            "session_id": session.session_id,
        }))])
    
    async def tool_audit(self, args: Dict[str, Any]) -> CallToolResult:
        """Run full audit suite."""
        from ..audit import run_pre_flight_audit
        from ..personas import persona_manager
        
        session_id = args.get("session_id")
        persona_id = args.get("persona_id")
        url = args.get("url")
        capture_baseline = args.get("capture_baseline", False)
        
        if not session_id:
            raise ValueError("session_id required")
        
        session = await self.get_session(session_id)
        if not session:
            raise ValueError("Invalid session")
        
        profile = persona_manager.get(args.get("persona_id")) if args.get("persona_id") else None
        
        result = await audit_orchestrator.run_full_audit(
            session.page,
            profile,
            args.get("url", session.page.url),
            capture_baseline=capture_baseline,
        )
        
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(result))])
    
    async def tool_tiered_execute(self, args: Dict[str, Any]) -> CallToolResult:
        """Execute with automatic tier escalation."""
        url = args.get("url")
        operation = args.get("operation")  # Would need to be serialized
        
        if not url:
            raise ValueError("url is required")
        
        # For now, return routing decision
        from ..escalation import route_and_execute, classify_target, get_routing_decision
        
        decision = await get_routing_decision(url)
        
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps({
                "routing_decision": {
                    "tier": decision.tier.value,
                    "reason": decision.reason,
                    "confidence": decision.confidence,
                    "fallback_tiers": [t.value for t in decision.fallback_tiers],
                    "estimated_ram_mb": decision.estimated_ram_mb,
                    "estimated_latency_ms": decision.estimated_latency_ms,
                }
            }))],
        )
    
    async def tool_route_decision(self, args: Dict[str, Any]) -> CallToolResult:
        """Get routing decision for a URL."""
        from ..escalation import get_routing_decision
        
        url = args.get("url")
        if not url:
            raise ValueError("url is required")
        
        decision = await get_routing_decision(url)
        
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps({
                "tier": decision.tier.value,
                "reason": decision.reason,
                "confidence": decision.confidence,
                "fallback_tiers": [t.value for t in decision.fallback_tiers],
                "estimated_ram_mb": decision.estimated_ram_mb,
                "estimated_latency_ms": decision.estimated_latency_ms,
            }))],
        )
    
    async def _handle_websocket(self, websocket: WebSocket, session_id: str):
        await websocket.accept()
        self._ws_connections[session_id] = websocket
        try:
            while True:
                data = await websocket.receive_json()
                # Handle real-time commands
                await websocket.send_json({"ack": True})
        except WebSocketDisconnect:
            pass
        finally:
            self._ws_connections.pop(session_id, None)


# ==================== MCP Tools Definition ====================

TOOLS = [
    Tool(
        name="camoucat_navigate",
        description="Navigate to URL with stealth browser automation",
        inputSchema={
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session ID (optional, creates new if omitted)"},
                "url": {"type": "string", "description": "URL to navigate to"},
                "wait_until": {"type": "string", "enum": ["load", "domcontentloaded", "networkidle"], "default": "networkidle"},
                "timeout_ms": {"type": "integer", "default": 30000},
            },
            "required": ["url"],
        },
    ),
    Tool(
        name="camoucat_extract",
        description="Extract page content as HTML or structured data",
        inputSchema={
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session ID"},
                "method": {"type": "string", "enum": ["html", "markdown", "text"], "default": "markdown"},
                "selector": {"type": "string", "description": "CSS selector for specific element"},
            },
            "required": ["session_id"],
        },
    ),
    Tool(
        name="camoucat_interact",
        description="Execute human-like interaction sequence",
        inputSchema={
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session ID"},
                "actions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "type": {"type": "string", "enum": ["click", "type", "hover", "scroll", "wait", "delay"]},
                            "x": {"type": "number"},
                            "y": {"type": "number"},
                            "text": {"type": "string"},
                            "selector": {"type": "string"},
                            "direction": {"type": "string", "enum": ["up", "down"], "default": "down"},
                            "steps": {"type": "integer", "default": 3},
                            "duration_ms": {"type": "integer", "default": 1000},
                        },
                        "required": ["type"],
                    },
                },
                "stealth_preset": {"type": "string", "enum": ["strict", "balanced", "fast"], "default": "balanced"},
            },
            "required": ["session_id", "actions"],
        },
    ),
    Tool(
        name="camoucat_screenshot",
        description="Take screenshot of current page",
        inputSchema={
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session ID"},
                "full_page": {"type": "boolean", "default": False},
            },
            "required": ["session_id"],
        },
    ),
    Tool(
        name="camoucat_session",
        description="Manage browser sessions",
        inputSchema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "delete", "list", "save_state", "load_state"]},
                "session_id": {"type": "string"},
                "persona_id": {"type": "string"},
                "stealth_preset": {"type": "string", "enum": ["strict", "balanced", "fast"], "default": "balanced"},
                "state": {"type": "object"},
            },
            "required": ["action"],
        },
    ),
    Tool(
        name="camoucat_extract_markdown",
        description="Extract page as clean Markdown",
        inputSchema={
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session ID"},
                "selector": {"type": "string", "description": "CSS selector for specific element"},
            },
            "required": ["session_id"],
        },
    ),
    Tool(
        name="camoucat_save_session",
        description="Save session state to disk",
        inputSchema={
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session ID"},
                "path": {"type": "string", "description": "Save path"},
            },
            "required": ["session_id"],
        },
    ),
    Tool(
        name="camoucat_load_session",
        description="Load session state from disk",
        inputSchema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "State file path"},
                "session_id": {"type": "string"},
            },
            "required": ["path"],
        },
    ),
    Tool(
        name="camoucat_audit",
        description="Run full audit suite (fingerprint, DOM diff, proxy health)",
        inputSchema={
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session ID"},
                "persona_id": {"type": "string"},
                "url": {"type": "string"},
                "capture_baseline": {"type": "boolean", "default": False},
            },
            "required": ["session_id", "url"],
        },
    ),
    Tool(
        name="camoucat_tiered_execute",
        description="Execute with automatic tier escalation (curl_cffi -> Camoucat -> Camouwolf/Patchright)",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "URL to target"},
                "operation": {"type": "string", "description": "Operation to perform (serialized)"},
            },
            "required": ["url"],
        },
    ),
    Tool(
        name="camoucat_route_decision",
        description="Get routing decision for a URL (which tier to use)",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "URL to classify"},
            },
            "required": ["url"],
        },
    ),
]


# ==================== Server Entry Points ====================

def create_mcp_server(
    server_name: str = "camoucat-mcp",
    host: str = "0.0.0.0",
    port: int = 8765,
) -> CamoucatMCPServer:
    """Create and configure MCP server."""
    return CamoucatMCPServer(server_name, host, port)


async def run_stdio_server(server: CamoucatMCPServer):
    """Run MCP server over stdio."""
    async with stdio_server() as (read_stream, write_stream):
        await server.mcp_server.run(
            read_stream,
            write_stream,
            server.mcp_server.create_initialization_options(),
        )


async def run_http_server(server: CamoucatMCPServer):
    """Run HTTP server."""
    import uvicorn
    config = uvicorn.Config(
        server.http_app,
        host=server.host,
        port=server.port,
        log_level="info",
    )
    server_instance = uvicorn.Server(config)
    await server_instance.serve()


async def main():
    """Main entry point."""
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "http":
        server = create_mcp_server()
        await run_http_server(server)
    else:
        server = create_mcp_server()
        await run_stdio_server(server)


if __name__ == "__main__":
    asyncio.run(main())
