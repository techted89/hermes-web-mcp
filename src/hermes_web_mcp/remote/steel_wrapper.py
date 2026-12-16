"""Steel / Browserless / Playwright MCP Server Wrapper.

Wraps Camoucat instances behind a persistent HTTP/WebSocket or MCP server
so multiple local or remote agents can share warm browser sessions.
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
    # Steel-specific
    steel_session_id: Optional[str] = None
    browserless_session_id: Optional[str] = None


class SteelMCPServer:
    """MCP Server wrapper with Steel/Browserless compatibility layer."""
    
    def __init__(
        self,
        server_name: str = "hermes-steel-mcp",
        host: str = "0.0.0.0",
        port: int = 8765,
        max_sessions: int = 10,
        session_ttl_minutes: int = 60,
        # Steel/Browserless compatibility
        steel_api_url: Optional[str] = None,
        steel_api_token: Optional[str] = None,
        browserless_url: Optional[str] = None,
        browserless_token: Optional[str] = None,
    ):
        self.server_name = server_name
        self.host = host
        self.port = port
        self.max_sessions = max_sessions
        self.session_ttl = timedelta(minutes=session_ttl_minutes)
        
        # Steel/Browserless integration
        self.steel_api_url = steel_api_url or os.getenv("STEEL_API_URL")
        self.steel_api_token = steel_api_token or os.getenv("STEEL_API_TOKEN")
        self.browserless_url = browserless_url or os.getenv("BROWSERLESS_URL")
        self.browserless_token = browserless_token or os.getenv("BROWSERLESS_TOKEN")
        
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
            return JSONResponse({
                "jsonrpc": "2.0",
                "id": body.get("id"),
                "result": {"tools": [t.name for t in TOOLS]}
            })
        
        # Steel/Browserless compatible endpoints
        @self.http_app.post("/session")
        async def steel_create_session(request: Request):
            """Steel-compatible session creation."""
            data = await request.json()
            session = await self.create_session(
                persona_id=data.get("personaId"),
                stealth_preset=data.get("stealthPreset", "balanced"),
            )
            return {
                "sessionId": session.session_id,
                "status": "created",
            }
        
        @self.http_app.get("/session/{session_id}")
        async def steel_get_session(session_id: str):
            """Steel-compatible session retrieval."""
            session = await self.get_session(session_id)
            if not session:
                raise HTTPException(404, "Session not found")
            return {
                "sessionId": session.session_id,
                "status": "active",
                "createdAt": session.created_at.isoformat(),
            }
        
        @self.http_app.delete("/session/{session_id}")
        async def steel_delete_session(session_id: str):
            """Steel-compatible session deletion."""
            success = await self.delete_session(session_id)
            return {"deleted": success}
        
        @self.http_app.post("/session/{session_id}/command")
        async def steel_command(session_id: str, request: Request):
            """Steel-compatible command execution."""
            data = await request.json()
            command = data.get("command")
            params = data.get("params", {})
            
            session = await self.get_session(session_id)
            if not session:
                raise HTTPException(404, "Session not found")
            
            # Map Steel commands to internal tools
            if command == "navigate":
                return await self.tool_navigate({"session_id": session_id, **params})
            elif command == "click":
                return await self.tool_interact({"session_id": session_id, "actions": [{"type": "click", **params}]})
            elif command == "type":
                return await self.tool_interact({"session_id": session_id, "actions": [{"type": "type", **params}]})
            elif command == "screenshot":
                return await self.tool_screenshot({"session_id": session_id, **params})
            elif command == "evaluate":
                result = await session.page.evaluate(params.get("script", ""))
                return {"result": result}
            elif command == "wait":
                await asyncio.sleep(params.get("ms", 1000) / 1000)
                return {"waited": True}
            
            raise HTTPException(400, f"Unknown command: {command}")
    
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


# ==================== Browserless Compatibility ====================

class BrowserlessCompat:
    """Browserless.io compatibility layer."""
    
    def __init__(self, server: 'SteelMCPServer'):
        self.server = server
    
    async def handle_browserless_request(self, request: Request) -> JSONResponse:
        """Handle Browserless-compatible requests."""
        path = request.url.path
        method = request.method
        
        if path == "/function" and method == "POST":
            return await self._handle_function(request)
        elif path == "/screenshot" and method == "POST":
            return await self._handle_screenshot(request)
        elif path == "/pdf" and method == "POST":
            return await self._handle_pdf(request)
        elif path == "/content" and method == "POST":
            return await self._handle_content(request)
        elif path == "/scrape" and method == "POST":
            return await self._handle_scrape(request)
        
        raise HTTPException(404, "Not found")
    
    async def _handle_function(self, request: Request) -> JSONResponse:
        """Execute arbitrary browser function."""
        data = await request.json()
        session_id = data.get("sessionId")
        code = data.get("code")
        args = data.get("args", [])
        
        session = await self.server.get_session(session_id)
        if not session:
            raise HTTPException(404, "Session not found")
        
        try:
            result = await session.page.evaluate(code, *args)
            return JSONResponse({"result": result})
        except Exception as e:
            raise HTTPException(500, str(e))
    
    async def _handle_screenshot(self, request: Request) -> JSONResponse:
        """Take screenshot (Browserless-compatible)."""
        data = await request.json()
        session_id = data.get("sessionId")
        options = data.get("options", {})
        
        session = await self.server.get_session(session_id)
        if not session:
            raise HTTPException(404, "Session not found")
        
        screenshot = await session.page.screenshot(
            full_page=options.get("fullPage", False),
            type=options.get("type", "png"),
            quality=options.get("quality", 80),
        )
        
        import base64
        encoded = base64.b64encode(screenshot).decode()
        return JSONResponse({"screenshot": encoded})
    
    async def _handle_pdf(self, request: Request) -> JSONResponse:
        """Generate PDF (Browserless-compatible)."""
        data = await request.json()
        session_id = data.get("sessionId")
        options = data.get("options", {})
        
        session = await self.server.get_session(session_id)
        if not session:
            raise HTTPException(404, "Session not found")
        
        pdf = await session.page.pdf(
            format=options.get("format", "A4"),
            print_background=options.get("printBackground", True),
            margin=options.get("margin", {}),
            landscape=options.get("landscape", False),
        )
        
        import base64
        encoded = base64.b64encode(pdf).decode()
        return JSONResponse({"pdf": encoded})
    
    async def _handle_content(self, request: Request) -> JSONResponse:
        """Get page content."""
        data = await request.json()
        session_id = data.get("sessionId")
        format = data.get("format", "html")
        
        session = await self.server.get_session(session_id)
        if not session:
            raise HTTPException(404, "Session not found")
        
        if format == "html":
            content = await session.page.content()
        elif format == "markdown":
            html = await session.page.content()
            content = trafilatura.extract(html, output_format="markdown") or ""
        elif format == "text":
            content = await session.page.evaluate("() => document.body.innerText")
        else:
            raise HTTPException(400, f"Unsupported format: {format}")
        
        return JSONResponse({"content": content})
    
    async def _handle_scrape(self, request: Request) -> JSONResponse:
        """Scrape structured data."""
        data = await request.json()
        session_id = data.get("sessionId")
        selectors = data.get("selectors", {})
        
        session = await self.server.get_session(session_id)
        if not session:
            raise HTTPException(404, "Session not found")
        
        result = {}
        for key, selector in selectors.items():
            elements = await session.page.query_selector_all(selector)
            if len(elements) == 1:
                result[key] = await elements[0].inner_text()
            else:
                result[key] = [await el.inner_text() for el in elements]
        
        return JSONResponse(result)


# Add Browserless compatibility to SteelMCPServer
def add_browserless_compat(server: 'SteelMCPServer'):
    """Add Browserless compatibility to server."""
    compat = BrowserlessCompat(server)
    
    @server.http_app.post("/function")
    async def browserless_function(request: Request):
        return await compat._handle_function(request)
    
    @server.http_app.post("/screenshot")
    async def browserless_screenshot(request: Request):
        return await compat._handle_screenshot(request)
    
    @server.http_app.post("/pdf")
    async def browserless_pdf(request: Request):
        return await compat._handle_pdf(request)
    
    @server.http_app.post("/content")
    async def browserless_content(request: Request):
        return await compat._handle_content(request)
    
    @server.http_app.post("/scrape")
    async def browserless_scrape(request: Request):
        return await compat._handle_scrape(request)
