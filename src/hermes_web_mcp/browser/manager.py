"""Core browser management using Camoufox stealth browser."""

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, AsyncGenerator
from pathlib import Path

from camoufox.async_api import AsyncCamoufox
from playwright.async_api import Browser, BrowserContext, Page, Playwright

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class BrowserSession:
    """Represents a persistent browser session with context and cookies."""
    session_id: str
    context: BrowserContext
    page: Page
    created_at: float = field(default_factory=lambda: __import__('time').time())
    last_used: float = field(default_factory=lambda: __import__('time').time())
    cookies: List[Dict[str, Any]] = field(default_factory=list)
    storage_state: Optional[Dict[str, Any]] = None


class BrowserManager:
    """Manages Camoufox browser instances and persistent sessions."""

    def __init__(self):
        self._browser: Optional[Browser] = None
        self._playwright: Optional[Playwright] = None
        self._camoufox: Optional[AsyncCamoufox] = None
        self._sessions: Dict[str, BrowserSession] = {}
        self._lock = asyncio.Lock()
        self._initialized = False

    async def initialize(self) -> None:
        """Initialize the browser manager."""
        if self._initialized:
            return

        async with self._lock:
            if self._initialized:
                return

            logger.info("Initializing Camoufox browser...")
            self._camoufox = AsyncCamoufox(
                headless=settings.browser_headless,
                humanize=settings.camoufox_humanize,
                geoip=settings.browser_geoip,
                proxy=settings.browser_proxy,
            )
            await self._camoufox.__aenter__()
            self._browser = self._camoufox.browser
            self._initialized = True
            logger.info("Camoufox browser initialized successfully")

    async def shutdown(self) -> None:
        """Shutdown the browser manager and clean up all sessions."""
        async with self._lock:
            # Close all sessions
            for session in self._sessions.values():
                try:
                    await session.context.close()
                except Exception as e:
                    logger.warning(f"Error closing session {session.session_id}: {e}")

            self._sessions.clear()

            # Close browser
            if self._camoufox:
                try:
                    await self._camoufox.__aexit__(None, None, None)
                except Exception as e:
                    logger.warning(f"Error closing Camoufox: {e}")

            self._browser = None
            self._camoufox = None
            self._initialized = False
            logger.info("Browser manager shut down")

    @asynccontextmanager
    async def get_page(self, session_id: Optional[str] = None) -> AsyncGenerator[Page, None]:
        """Get a page for a session, creating session if needed."""
        await self.initialize()

        if session_id and session_id in self._sessions:
            session = self._sessions[session_id]
            session.last_used = __import__('time').time()
            yield session.page
        else:
            # Create new context and page
            context = await self._browser.new_context(
                viewport={
                    "width": settings.browser_viewport_width,
                    "height": settings.browser_viewport_height,
                },
                user_agent=settings.browser_user_agent,
            )
            page = await context.new_page()
            page.set_default_timeout(settings.browser_timeout_ms)

            if session_id:
                session = BrowserSession(
                    session_id=session_id,
                    context=context,
                    page=page,
                )
                self._sessions[session_id] = session

            try:
                yield page
            finally:
                if session_id and session_id in self._sessions:
                    # Keep session for reuse
                    pass
                else:
                    # Clean up temporary context
                    await context.close()

    async def create_session(self, session_id: str) -> BrowserSession:
        """Create a new persistent browser session."""
        await self.initialize()

        if session_id in self._sessions:
            raise ValueError(f"Session {session_id} already exists")

        context = await self._browser.new_context(
            viewport={
                "width": settings.browser_viewport_width,
                "height": settings.browser_viewport_height,
            },
            user_agent=settings.browser_user_agent,
        )
        page = await context.new_page()
        page.set_default_timeout(settings.browser_timeout_ms)

        session = BrowserSession(
            session_id=session_id,
            context=context,
            page=page,
        )
        self._sessions[session_id] = session
        logger.info(f"Created browser session: {session_id}")
        return session

    async def get_session(self, session_id: str) -> Optional[BrowserSession]:
        """Get an existing session by ID."""
        return self._sessions.get(session_id)

    async def delete_session(self, session_id: str) -> bool:
        """Delete a session and clean up resources."""
        if session_id not in self._sessions:
            return False

        session = self._sessions[session_id]
        try:
            await session.context.close()
        except Exception as e:
            logger.warning(f"Error closing session {session_id}: {e}")

        del self._sessions[session_id]
        logger.info(f"Deleted browser session: {session_id}")
        return True

    async def save_session_state(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Save session storage state (cookies, localStorage, etc.)."""
        session = self._sessions.get(session_id)
        if not session:
            return None

        try:
            state = await session.context.storage_state()
            session.storage_state = state
            session.cookies = state.get("cookies", [])
            return state
        except Exception as e:
            logger.warning(f"Error saving session state for {session_id}: {e}")
            return None

    async def load_session_state(self, session_id: str, state: Dict[str, Any]) -> bool:
        """Load session storage state."""
        session = self._sessions.get(session_id)
        if not session:
            return False

        try:
            # Create new context with loaded state
            await session.context.close()
            context = await self._browser.new_context(
                viewport={
                    "width": settings.browser_viewport_width,
                    "height": settings.browser_viewport_height,
                },
                user_agent=settings.browser_user_agent,
                storage_state=state,
            )
            page = await context.new_page()
            page.set_default_timeout(settings.browser_timeout_ms)

            session.context = context
            session.page = page
            session.storage_state = state
            session.cookies = state.get("cookies", [])
            return True
        except Exception as e:
            logger.warning(f"Error loading session state for {session_id}: {e}")
            return False

    async def list_sessions(self) -> List[Dict[str, Any]]:
        """List all active sessions."""
        return [
            {
                "session_id": s.session_id,
                "created_at": s.created_at,
                "last_used": s.last_used,
                "cookie_count": len(s.cookies),
                "has_storage_state": s.storage_state is not None,
            }
            for s in self._sessions.values()
        ]

    async def cleanup_expired_sessions(self, ttl_seconds: Optional[int] = None) -> int:
        """Clean up sessions older than TTL."""
        ttl = ttl_seconds or settings.session_ttl_seconds
        now = __import__('time').time()
        expired = [
            sid for sid, session in self._sessions.items()
            if now - session.last_used > ttl
        ]

        for sid in expired:
            await self.delete_session(sid)

        return len(expired)


# Global browser manager instance
browser_manager = BrowserManager()