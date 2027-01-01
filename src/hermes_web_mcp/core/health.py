"""Liveness (/healthz) and readiness (/readyz) probes."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, Optional


class HealthChecker:
    def __init__(self):
        self.shutting_down = False
        self._lock = asyncio.Lock()

    async def liveness(self) -> Dict[str, Any]:
        start = time.monotonic()
        return {"status": "ok", "checks": {"process": "alive"}, "latency_ms": int((time.monotonic() - start) * 1000)}

    async def readiness(self, checks: Optional[Dict[str, Callable]] = None) -> Dict[str, Any]:
        start = time.monotonic()
        results: Dict[str, Any] = {}
        for name, fn in (checks or {}).items():
            try:
                ok = await asyncio.wait_for(_run_check(fn), timeout=2.0)
                results[name] = {"ok": bool(ok)}
            except asyncio.TimeoutError:
                results[name] = {"ok": False, "error": "timeout"}
            except Exception as e:
                results[name] = {"ok": False, "error": str(e)}
        overall = "ready" if all(c.get("ok") for c in results.values()) else "not_ready"
        return {
            "status": overall,
            "shutting_down": self.shutting_down,
            "checks": results,
            "latency_ms": int((time.monotonic() - start) * 1000),
        }

    async def close(self):
        self.shutting_down = True


async def _run_check(fn: Callable):
    import inspect
    if inspect.iscoroutinefunction(fn):
        return await fn()
    return fn()


Callable = Any
