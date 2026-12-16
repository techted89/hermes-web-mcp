"""Browser resource management and context search."""

import asyncio
import logging
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from playwright.async_api import BrowserContext, Page, CDPSession

from ..browser.manager import browser_manager
from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class BrowserResource:
    """A browser resource (context, page, worker, etc.)."""
    resource_id: str
    resource_type: str  # context, page, worker, shared_worker, service_worker
    parent_id: Optional[str] = None
    url: str = ""
    title: str = ""
    created_at: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)
    is_active: bool = True


@dataclass
class NetworkRequest:
    """Captured network request."""
    request_id: str
    url: str
    method: str
    headers: Dict[str, str]
    post_data: Optional[str] = None
    timestamp: datetime = field(default_factory=datetime.now)
    resource_id: str = ""
    response: Optional[Dict[str, Any]] = None


@dataclass
class ConsoleMessage:
    """Browser console message."""
    type: str  # log, error, warning, info, debug
    text: str
    location: Optional[Dict[str, Any]] = None
    timestamp: datetime = field(default_factory=datetime.now)
    resource_id: str = ""


class BrowserResourceManager:
    """Manage browser contexts, pages, and capture network/console activity."""

    def __init__(self):
        self._resources: Dict[str, BrowserResource] = {}
        self._network_requests: List[NetworkRequest] = []
        self._console_messages: List[ConsoleMessage] = []
        self._cdp_sessions: Dict[str, CDPSession] = {}
        self._request_callbacks: List[Callable] = []
        self._response_callbacks: List[Callable] = []
        self._console_callbacks: List[Callable] = []
        self._lock = asyncio.Lock()
        self._max_requests = 1000
        self._max_console = 500

    async def create_context(
        self,
        session_id: str,
        context_options: Optional[Dict[str, Any]] = None,
    ) -> BrowserResource:
        """Create a new browser context."""
        session = await browser_manager.get_session(session_id)
        if not session:
            session = await browser_manager.create_session(session_id)

        options = {
            "viewport": {"width": 1920, "height": 1080},
            "user_agent": settings.browser_user_agent,
            "ignore_https_errors": True,
            **(context_options or {}),
        }

        context = await session.context.browser.new_context(**options)
        resource_id = f"ctx_{uuid.uuid4().hex[:12]}"
        
        resource = BrowserResource(
            resource_id=resource_id,
            resource_type="context",
            metadata={"session_id": session_id, "options": options},
        )
        
        async with self._lock:
            self._resources[resource_id] = resource

        # Set up CDP session for network monitoring
        cdp = await context.new_cdp_session()
        self._cdp_sessions[resource_id] = cdp
        await self._setup_network_monitoring(cdp, resource_id)

        return resource

    async def create_page(
        self,
        context_id: str,
        url: str = "about:blank",
    ) -> BrowserResource:
        """Create a new page in a context."""
        context_resource = self._resources.get(context_id)
        if not context_resource or context_resource.resource_type != "context":
            raise ValueError(f"Invalid context: {context_id}")

        # Get the actual context from browser manager
        session_id = context_resource.metadata.get("session_id")
        session = await browser_manager.get_session(session_id)
        if not session:
            raise ValueError("Session not found")

        # Create page in the existing context
        page = await session.context.new_page()
        
        if url != "about:blank":
            await page.goto(url, wait_until="domcontentloaded")

        resource_id = f"page_{uuid.uuid4().hex[:12]}"
        resource = BrowserResource(
            resource_id=resource_id,
            resource_type="page",
            parent_id=context_id,
            url=page.url,
            title=await page.title(),
        )

        async with self._lock:
            self._resources[resource_id] = resource

        # Set up listeners
        await self._setup_page_listeners(page, resource_id)

        return resource

    async def _setup_network_monitoring(self, cdp: CDPSession, resource_id: str):
        """Set up CDP network monitoring."""
        await cdp.send("Network.enable")

        async def on_request(params):
            request = NetworkRequest(
                request_id=params["requestId"],
                url=params["request"]["url"],
                method=params["request"]["method"],
                headers=params["request"].get("headers", {}),
                post_data=params["request"].get("postData"),
                resource_id=resource_id,
            )
            async with self._lock:
                self._network_requests.append(request)
                if len(self._network_requests) > self._max_requests:
                    self._network_requests.pop(0)
            for cb in self._request_callbacks:
                await cb(request)

        async def on_response(params):
            async with self._lock:
                for req in self._network_requests:
                    if req.request_id == params["requestId"]:
                        req.response = {
                            "status": params["response"]["status"],
                            "headers": params["response"].get("headers", {}),
                            "mime_type": params["response"].get("mimeType"),
                            "url": params["response"]["url"],
                        }
                        break
            for cb in self._response_callbacks:
                await cb(params)

        cdp.on("Network.requestWillBeSent", on_request)
        cdp.on("Network.responseReceived", on_response)

    async def _setup_page_listeners(self, page: Page, resource_id: str):
        """Set up page event listeners."""
        page.on("console", lambda msg: asyncio.create_task(self._on_console(msg, resource_id)))
        page.on("pageerror", lambda err: asyncio.create_task(self._on_error(err, resource_id)))

    async def _on_console(self, msg, resource_id: str):
        """Handle console message."""
        console_msg = ConsoleMessage(
            type=msg.type,
            text=msg.text,
            location=msg.location,
            resource_id=resource_id,
        )
        async with self._lock:
            self._console_messages.append(console_msg)
            if len(self._console_messages) > self._max_console:
                self._console_messages.pop(0)
        for cb in self._console_callbacks:
            await cb(console_msg)

    async def _on_error(self, error, resource_id: str):
        """Handle page error."""
        console_msg = ConsoleMessage(
            type="error",
            text=str(error),
            resource_id=resource_id,
        )
        async with self._lock:
            self._console_messages.append(console_msg)

    def on_request(self, callback):
        """Register request callback."""
        self._request_callbacks.append(callback)

    def on_response(self, callback):
        """Register response callback."""
        self._response_callbacks.append(callback)

    def on_console(self, callback):
        """Register console callback."""
        self._console_callbacks.append(callback)

    async def get_resources(
        self,
        resource_type: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> List[BrowserResource]:
        """Get all resources, optionally filtered."""
        async with self._lock:
            resources = list(self._resources.values())
        
        if resource_type:
            resources = [r for r in resources if r.resource_type == resource_type]
        if session_id:
            resources = [
                r for r in resources 
                if r.metadata.get("session_id") == session_id
            ]
        return resources

    async def get_resource(self, resource_id: str) -> Optional[BrowserResource]:
        """Get a specific resource."""
        async with self._lock:
            return self._resources.get(resource_id)

    async def close_resource(self, resource_id: str) -> bool:
        """Close a resource."""
        resource = self._resources.get(resource_id)
        if not resource:
            return False

        try:
            if resource.resource_type == "context" and resource_id in self._cdp_sessions:
                cdp = self._cdp_sessions.pop(resource_id)
                await cdp.detach()
            
            resource.is_active = False
            return True
        except Exception as e:
            logger.error(f"Error closing resource {resource_id}: {e}")
            return False

    async def get_network_requests(
        self,
        resource_id: Optional[str] = None,
        url_filter: Optional[str] = None,
        method_filter: Optional[str] = None,
        limit: int = 100,
    ) -> List[NetworkRequest]:
        """Get captured network requests."""
        async with self._lock:
            requests = list(self._network_requests)

        if resource_id:
            requests = [r for r in requests if r.resource_id == resource_id]
        if url_filter:
            requests = [r for r in requests if url_filter in r.url]
        if method_filter:
            requests = [r for r in requests if r.method == method_filter.upper()]

        return requests[-limit:]

    async def get_console_messages(
        self,
        resource_id: Optional[str] = None,
        msg_type: Optional[str] = None,
        limit: int = 100,
    ) -> List[ConsoleMessage]:
        """Get captured console messages."""
        async with self._lock:
            messages = list(self._console_messages)

        if resource_id:
            messages = [m for m in messages if m.resource_id == resource_id]
        if msg_type:
            messages = [m for m in messages if m.type == msg_type]

        return messages[-limit:]

    async def clear_network_requests(self, resource_id: Optional[str] = None):
        """Clear captured network requests."""
        async with self._lock:
            if resource_id:
                self._network_requests = [
                    r for r in self._network_requests
                    if r.resource_id != resource_id
                ]
            else:
                self._network_requests.clear()

    async def clear_console_messages(self, resource_id: Optional[str] = None):
        """Clear captured console messages."""
        async with self._lock:
            if resource_id:
                self._console_messages = [
                    m for m in self._console_messages
                    if m.resource_id != resource_id
                ]
            else:
                self._console_messages.clear()


class ContextSearch:
    """Search within browser contexts and pages."""

    def __init__(self, resource_manager: BrowserResourceManager):
        self.resource_manager = resource_manager

    async def search_in_pages(
        self,
        query: str,
        context_id: Optional[str] = None,
        case_sensitive: bool = False,
        use_regex: bool = False,
    ) -> List[Dict[str, Any]]:
        """Search for text across all pages in a context."""
        resources = await self.resource_manager.get_resources(
            resource_type="page",
        )
        
        if context_id:
            resources = [r for r in resources if r.parent_id == context_id]

        results = []
        flags = 0 if case_sensitive else re.IGNORECASE
        
        for resource in resources:
            if not resource.is_active:
                continue
                
            # Get page from browser manager
            session_id = resource.metadata.get("session_id")
            if not session_id:
                continue

            async with browser_manager.get_page(session_id) as page:
                # Check if this is the right page
                if page.url != resource.url:
                    continue

                try:
                    if use_regex:
                        pattern = re.compile(query, flags)
                        matches = await page.evaluate(f"""
                            () => {{
                                const walker = document.createTreeWalker(
                                    document.body,
                                    NodeFilter.SHOW_TEXT,
                                    null,
                                    false
                                );
                                const matches = [];
                                let node;
                                while (node = walker.nextNode()) {{
                                    if (/{query}/{flags if flags else ''}.test(node.textContent)) {{
                                        matches.push({{
                                            text: node.textContent.trim().slice(0, 500),
                                            tagName: node.parentElement?.tagName,
                                            xpath: getXPath(node.parentElement)
                                        }});
                                    }}
                                }}
                                return matches.slice(0, 20);
                                
                                function getXPath(element) {{
                                    if (!element) return '';
                                    if (element.id) return '//*[@id="' + element.id + '"]';
                                    if (element === document.body) return '/html/body';
                                    var ix = 0;
                                    var siblings = element.parentNode?.childNodes;
                                    for (var i = 0; i < siblings?.length; i++) {{
                                        var sibling = siblings[i];
                                        if (sibling === element) return getXPath(element.parentNode) + '/' + element.tagName.toLowerCase() + '[' + (ix + 1) + ']';
                                        if (sibling.nodeType === 1 && sibling.tagName === element.tagName) ix++;
                                    }}
                                    return '';
                                }}
                            }}
                        """)
                    else:
                        # Simple text search
                        matches = await page.evaluate(f"""
                            () => {{
                                const text = document.body.innerText;
                                const index = text.toLowerCase().indexOf('{query.lower()}');
                                if (index === -1) return [];
                                const start = Math.max(0, index - 200);
                                const end = Math.min(text.length, index + 500);
                                return [{{
                                    text: text.slice(start, end),
                                    index: index
                                }}];
                            }}
                        """)

                    if matches:
                        results.append({
                            "resource_id": resource.resource_id,
                            "url": resource.url,
                            "title": resource.title,
                            "matches": matches,
                        })
                except Exception as e:
                    logger.warning(f"Search failed for {resource.url}: {e}")

        return results

    async def search_in_network(
        self,
        query: str,
        resource_id: Optional[str] = None,
        search_in: str = "all",  # url, headers, body, response, all
    ) -> List[NetworkRequest]:
        """Search in captured network requests."""
        requests = await self.resource_manager.get_network_requests(
            resource_id=resource_id,
            limit=1000,
        )

        query_lower = query.lower()
        results = []

        for req in requests:
            match = False
            
            if search_in in ("url", "all") and query_lower in req.url.lower():
                match = True
            if search_in in ("headers", "all"):
                for k, v in req.headers.items():
                    if query_lower in k.lower() or query_lower in str(v).lower():
                        match = True
                        break
            if search_in in ("body", "all") and req.post_data:
                if query_lower in req.post_data.lower():
                    match = True
            if search_in in ("response", "all") and req.response:
                resp = req.response
                if query_lower in str(resp.get("headers", {})).lower():
                    match = True
                if query_lower in resp.get("mime_type", "").lower():
                    match = True

            if match:
                results.append(req)

        return results

    async def search_in_console(
        self,
        query: str,
        resource_id: Optional[str] = None,
        msg_type: Optional[str] = None,
    ) -> List[ConsoleMessage]:
        """Search in captured console messages."""
        messages = await self.resource_manager.get_console_messages(
            resource_id=resource_id,
            limit=500,
        )

        query_lower = query.lower()
        results = []

        for msg in messages:
            if msg_type and msg.type != msg_type:
                continue
            if query_lower in msg.text.lower():
                results.append(msg)

        return results


# Global instances
browser_resource_manager = BrowserResourceManager()
context_search = ContextSearch(browser_resource_manager)


# Utility functions
async def get_page_resources(session_id: str) -> List[Dict[str, Any]]:
    """Get all pages for a session."""
    resources = await browser_resource_manager.get_resources(
        resource_type="page",
    )
    return [
        {
            "resource_id": r.resource_id,
            "context_id": r.parent_id,
            "url": r.url,
            "title": r.title,
            "created_at": r.created_at.isoformat(),
            "is_active": r.is_active,
        }
        for r in resources if r.metadata.get("session_id") == session_id
    ]


async def capture_network_for_url(
    session_id: str,
    url: str,
    wait_for: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Navigate to URL and capture all network requests."""
    # Create a new context for clean capture
    context_resource = await browser_resource_manager.create_context(session_id)
    context_id = context_resource.resource_id
    
    # Create page
    page_resource = await browser_resource_manager.create_page(context_id, url)
    
    if wait_for:
        async with browser_manager.get_page(session_id) as page:
            await page.wait_for_selector(wait_for)

    # Give time for requests to complete
    await asyncio.sleep(2)

    # Get captured requests
    requests = await browser_resource_manager.get_network_requests(
        resource_id=context_id,
        limit=500,
    )

    # Clean up
    await browser_resource_manager.close_resource(page_resource.resource_id)
    await browser_resource_manager.close_resource(context_id)

    return [
        {
            "request_id": r.request_id,
            "url": r.url,
            "method": r.method,
            "headers": r.headers,
            "post_data": r.post_data,
            "response": r.response,
            "timestamp": r.timestamp.isoformat(),
        }
        for r in requests
    ]


async def capture_console_for_url(
    session_id: str,
    url: str,
    wait_for: Optional[str] = None,
    execute_js: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Navigate to URL and capture console messages."""
    context_resource = await browser_resource_manager.create_context(session_id)
    context_id = context_resource.resource_id
    
    page_resource = await browser_resource_manager.create_page(context_id, url)
    
    if wait_for:
        async with browser_manager.get_page(session_id) as page:
            await page.wait_for_selector(wait_for)

    if execute_js:
        async with browser_manager.get_page(session_id) as page:
            await page.evaluate(execute_js)

    await asyncio.sleep(1)

    messages = await browser_resource_manager.get_console_messages(
        resource_id=context_id,
        limit=200,
    )

    await browser_resource_manager.close_resource(page_resource.resource_id)
    await browser_resource_manager.close_resource(context_id)

    return [
        {
            "type": m.type,
            "text": m.text,
            "location": m.location,
            "timestamp": m.timestamp.isoformat(),
        }
        for m in messages
    ]
