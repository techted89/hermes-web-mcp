"""Application dependency container."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

import httpx


@dataclass
class AppContext:
    config: Any = None
    http_client: Optional[httpx.AsyncClient] = None
    rate_limiter: Any = None
    browser_pool: Any = None
    vision_router: Any = None
    memory_store: Any = None
    job_manager: Any = None
    skill_registry: Any = None
    correlation_id: str = ""

    async def close(self) -> None:
        if self.http_client is not None:
            await self.http_client.aclose()
