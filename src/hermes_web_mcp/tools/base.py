"""Base tool hierarchy and error taxonomy for hermes-web-mcp."""

from __future__ import annotations

import time
from typing import Any, Dict, Generic, TypeVar

from pydantic import BaseModel

TIn = TypeVar("TIn", bound=BaseModel)
TOut = TypeVar("TOut", bound=BaseModel)


class ToolError(Exception):
    """Base typed failure for all tool execution."""

    def __init__(self, code: str, detail: str, retriable: bool = False,
                 provider: str = "", correlation_id: str = ""):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.retriable = retriable
        self.provider = provider
        self.correlation_id = correlation_id

    def to_mcp_payload(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "detail": self.detail,
            "retriable": self.retriable,
            "provider": self.provider,
            "correlation_id": self.correlation_id,
        }


class ValidationError(ToolError):
    def __init__(self, detail: str, **kw):
        super().__init__("VALIDATION_ERROR", detail, retriable=False, **kw)


class RateLimitError(ToolError):
    def __init__(self, detail: str, **kw):
        super().__init__("RATE_LIMIT", detail, retriable=True, **kw)


class ProviderAuthError(ToolError):
    def __init__(self, detail: str, **kw):
        super().__init__("PROVIDER_AUTH", detail, retriable=False, **kw)


class ProviderTimeoutError(ToolError):
    def __init__(self, detail: str, **kw):
        super().__init__("PROVIDER_TIMEOUT", detail, retriable=True, **kw)


class BrowserNavigationError(ToolError):
    def __init__(self, detail: str, **kw):
        super().__init__("BROWSER_NAVIGATION", detail, retriable=True, **kw)


class SelectorNotFoundError(ToolError):
    def __init__(self, detail: str, **kw):
        super().__init__("SELECTOR_NOT_FOUND", detail, retriable=False, **kw)


class VisionParseError(ToolError):
    def __init__(self, detail: str, **kw):
        super().__init__("VISION_PARSE", detail, retriable=True, **kw)


class JobNotFoundError(ToolError):
    def __init__(self, detail: str, **kw):
        super().__init__("JOB_NOT_FOUND", detail, retriable=False, **kw)


class BaseTool(Generic[TIn, TOut]):
    """Template-method base for all MCP tools."""

    name: str = ""
    description: str = ""
    input_schema: Dict[str, Any] = {}
    output_schema: Dict[str, Any] = {}
    timeout_s: float = 30.0

    async def validate_input(self, params: Dict[str, Any]) -> TIn:
        raise NotImplementedError

    async def before_execute(self, ctx: "AppContext", params: TIn) -> None:
        try:
            from ..utils import rate_limit_manager
            ok = await rate_limit_manager.wait_for(self.name, timeout=5.0)
            if not ok:
                raise RateLimitError(f"Rate limit exceeded for {self.name}", retriable=True)
        except RateLimitError:
            raise
        except Exception:
            pass

    async def execute(self, ctx: "AppContext", params: TIn) -> TOut:
        raise NotImplementedError

    async def normalize_output(self, result: TOut) -> Dict[str, Any]:
        return result.model_dump() if hasattr(result, "model_dump") else result

    async def on_error(self, ctx: "AppContext", error: Exception) -> Dict[str, Any]:
        if isinstance(error, ToolError):
            return error.to_mcp_payload()
        return {"code": "INTERNAL_ERROR", "detail": str(error), "retriable": False}

    async def run(self, ctx: "AppContext", raw_params: Dict[str, Any],
                  correlation_id: str = "") -> Dict[str, Any]:
        if not correlation_id:
            try:
                from ..core.correlation import get_correlation_id
                correlation_id = get_correlation_id()
            except Exception:
                pass
        start = time.monotonic()
        try:
            from ..core.metrics import metrics
            metrics.counter(f"tool_calls_total").inc()
            params = await self.validate_input(raw_params)
            await self.before_execute(ctx, params)
            result = await self.execute(ctx, params)
            out = await self.normalize_output(result)
            dur = int((time.monotonic() - start) * 1000)
            out["_duration_ms"] = dur
            try:
                from ..core.metrics import metrics
                metrics.histogram("tool_duration_ms").observe(dur / 1000.0)
            except Exception:
                pass
            out["_correlation_id"] = correlation_id
            return out
        except Exception as e:
            try:
                from ..core.metrics import metrics
                metrics.counter("tool_errors_total").inc()
            except Exception:
                pass
            err = await self.on_error(ctx, e)
            err["_duration_ms"] = int((time.monotonic() - start) * 1000)
            err["_correlation_id"] = correlation_id
            return err
