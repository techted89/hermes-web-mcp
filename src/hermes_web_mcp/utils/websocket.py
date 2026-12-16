"""WebSocket support for real-time browser interaction."""

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Set

from fastapi import WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

logger = logging.getLogger(__name__)


@dataclass
class WSMessage:
    """WebSocket message structure."""
    type: str
    payload: Dict[str, Any]
    request_id: Optional[str] = None


class WebSocketManager:
    """Manage WebSocket connections for real-time communication."""

    def __init__(self):
        self._connections: Dict[str, WebSocket] = {}
        self._subscriptions: Dict[str, Set[str]] = {}  # topic -> connection_ids
        self._handlers: Dict[str, Callable] = {}
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket, connection_id: str) -> None:
        """Accept and register a new connection."""
        await websocket.accept()
        async with self._lock:
            self._connections[connection_id] = websocket
        logger.info(f"WebSocket connected: {connection_id}")

    async def disconnect(self, connection_id: str) -> None:
        """Remove a connection."""
        async with self._lock:
            if connection_id in self._connections:
                ws = self._connections.pop(connection_id)
                if ws.client_state == WebSocketState.CONNECTED:
                    await ws.close()
            # Remove from subscriptions
            for topic, subs in self._subscriptions.items():
                subs.discard(connection_id)
        logger.info(f"WebSocket disconnected: {connection_id}")

    async def send(self, connection_id: str, message: WSMessage) -> bool:
        """Send message to specific connection."""
        async with self._lock:
            ws = self._connections.get(connection_id)
            if not ws or ws.client_state != WebSocketState.CONNECTED:
                return False

        try:
            await ws.send_json({
                "type": message.type,
                "payload": message.payload,
                "request_id": message.request_id,
            })
            return True
        except Exception as e:
            logger.warning(f"Failed to send to {connection_id}: {e}")
            await self.disconnect(connection_id)
            return False

    async def broadcast(self, topic: str, message: WSMessage) -> int:
        """Broadcast message to all subscribers of a topic."""
        async with self._lock:
            subscribers = self._subscriptions.get(topic, set()).copy()

        sent = 0
        for conn_id in subscribers:
            if await self.send(conn_id, message):
                sent += 1
        return sent

    async def subscribe(self, connection_id: str, topic: str) -> None:
        """Subscribe connection to topic."""
        async with self._lock:
            if topic not in self._subscriptions:
                self._subscriptions[topic] = set()
            self._subscriptions[topic].add(connection_id)

    async def unsubscribe(self, connection_id: str, topic: str) -> None:
        """Unsubscribe connection from topic."""
        async with self._lock:
            if topic in self._subscriptions:
                self._subscriptions[topic].discard(connection_id)

    def register_handler(self, message_type: str, handler: Callable) -> None:
        """Register handler for message type."""
        self._handlers[message_type] = handler

    async def handle_message(self, connection_id: str, data: Dict[str, Any]) -> None:
        """Route incoming message to handler."""
        msg_type = data.get("type")
        payload = data.get("payload", {})
        request_id = data.get("request_id")

        handler = self._handlers.get(msg_type)
        if handler:
            try:
                result = await handler(connection_id, payload)
                if request_id:
                    await self.send(connection_id, WSMessage(
                        type=f"{msg_type}_response",
                        payload=result or {},
                        request_id=request_id,
                    ))
            except Exception as e:
                logger.error(f"Handler error for {msg_type}: {e}")
                if request_id:
                    await self.send(connection_id, WSMessage(
                        type="error",
                        payload={"message": str(e)},
                        request_id=request_id,
                    ))
        else:
            logger.warning(f"No handler for message type: {msg_type}")


# Global WebSocket manager
ws_manager = WebSocketManager()


async def websocket_endpoint(websocket: WebSocket, connection_id: str):
    """FastAPI WebSocket endpoint handler."""
    await ws_manager.connect(websocket, connection_id)
    try:
        while True:
            data = await websocket.receive_json()
            await ws_manager.handle_message(connection_id, data)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
    finally:
        await ws_manager.disconnect(connection_id)


# Default handlers for browser interaction
async def setup_browser_handlers(browser_manager):
    """Set up default WebSocket handlers for browser automation."""

    async def handle_navigate(connection_id: str, payload: Dict) -> Dict:
        url = payload.get("url")
        wait_until = payload.get("wait_until", "networkidle")
        timeout = payload.get("timeout", 30000)

        async with browser_manager.get_page() as page:
            response = await page.goto(url, wait_until=wait_until, timeout=timeout)
            return {
                "url": page.url,
                "status": response.status if response else None,
                "title": await page.title(),
            }

    async def handle_interact(connection_id: str, payload: Dict) -> Dict:
        steps = payload.get("steps", [])
        session_id = payload.get("session_id")

        from ..browser.actions import BrowserAction, BrowserActionType, execute_browser_steps
        
        parsed_steps = [
            BrowserAction(
                action=BrowserActionType(s["action"]),
                selector=s.get("selector"),
                selector_type=s.get("selector_type", "css"),
                value=s.get("value"),
                timeout_ms=s.get("timeout_ms"),
                options=s.get("options", {}),
            )
            for s in steps
        ]

        async with browser_manager.get_page(session_id) as page:
            if parsed_steps and parsed_steps[0].action != BrowserActionType.CLICK:
                # First step might be navigate
                pass
            results = await execute_browser_steps(page, parsed_steps)
            return {
                "results": [
                    {
                        "action": r.action.action.value,
                        "success": r.success,
                        "error": r.error,
                        "data": r.data,
                        "duration_ms": r.duration_ms,
                    }
                    for r in results
                ],
            }

    async def handle_screenshot(connection_id: str, payload: Dict) -> Dict:
        url = payload.get("url")
        full_page = payload.get("full_page", False)
        session_id = payload.get("session_id")

        import base64
        async with browser_manager.get_page(session_id) as page:
            if page.url != url:
                await page.goto(url, wait_until="networkidle")
            screenshot = await page.screenshot(full_page=full_page)
            encoded = base64.b64encode(screenshot).decode()
            return {
                "image": encoded,
                "format": "png",
                "size": len(screenshot),
            }

    async def handle_extract(connection_id: str, payload: Dict) -> Dict:
        url = payload.get("url")
        method = payload.get("method", "auto")
        selectors = payload.get("selectors")
        session_id = payload.get("session_id")

        from ..extractors.content import content_extractor

        async with browser_manager.get_page(session_id) as page:
            await page.goto(url, wait_until="networkidle")
            result = await content_extractor.extract_from_page(
                page, url, method=method, extract_selectors=selectors
            )
            return {
                "title": result.title,
                "content": result.content[:100000],
                "markdown": result.markdown[:100000],
                "metadata": result.metadata,
                "links": result.links[:50],
                "images": result.images[:20],
            }

    async def handle_list_elements(connection_id: str, payload: Dict) -> Dict:
        url = payload.get("url")
        session_id = payload.get("session_id")

        from ..browser.actions import list_page_elements

        async with browser_manager.get_page(session_id) as page:
            await page.goto(url, wait_until="networkidle")
            elements = await list_page_elements(page)
            return {"elements": elements}

    ws_manager.register_handler("navigate", handle_navigate)
    ws_manager.register_handler("interact", handle_interact)
    ws_manager.register_handler("screenshot", handle_screenshot)
    ws_manager.register_handler("extract", handle_extract)
    ws_manager.register_handler("list_elements", handle_list_elements)
    ws_manager.register_handler("ping", lambda c, p: {"pong": True})
