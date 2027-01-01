"""Unified async OpenAI-compatible vision client with multi-provider routing."""

import asyncio
import base64
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

import httpx

from .config import vision_registry, VisionProviderConfig

logger = logging.getLogger(__name__)


class VisionProviderClient:
    def __init__(self, provider_id: str, api_key: str, base_url: str, model: str, extra_headers: Optional[Dict[str, str]] = None):
        self.provider_id = provider_id
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.extra_headers = extra_headers or {}
        self._client: Optional[httpx.AsyncClient] = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=120.0)
        return self._client

    async def close(self):
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    def _build_headers(self) -> Dict[str, str]:
        h = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        h.update(self.extra_headers)
        return h

    async def analyze(
        self,
        messages: List[Dict[str, Any]],
        max_tokens: int = 2048,
        temperature: float = 0.1,
        detail: str = "high",
    ) -> Dict[str, Any]:
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        client = await self._get_client()
        t0 = time.time()
        resp = await client.post(url, json=payload, headers=self._build_headers())
        elapsed = int((time.time() - t0) * 1000)
        logger.info(
            "vision request provider=%s model=%s status=%s latency_ms=%s",
            self.provider_id, self.model, resp.status_code, elapsed,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Provider {self.provider_id} returned {resp.status_code}: {resp.text[:500]}")
        data = resp.json()
        content = ""
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            content = str(data)
        return {"content": content, "raw": data, "latency_ms": elapsed, "provider": self.provider_id, "model": self.model}


class VisionProviderRouter:
    _cbs: dict = {}
    def __init__(self):
        self.registry = vision_registry

    def build_client(self, provider_id: str, model: Optional[str] = None) -> Optional[VisionProviderClient]:
        cfg = self.registry.available().get(provider_id)
        if not cfg:
            return None
        key = self.registry.get_key(provider_id)
        if not key:
            return None
        base = self.registry.get_base_url(provider_id) or cfg.base_url
        mdl = model or self.registry.get_model(provider_id)
        return VisionProviderClient(
            provider_id=provider_id,
            api_key=key,
            base_url=base,
            model=mdl,
            extra_headers=dict(cfg.extra_headers),
        )

    async def analyze_with_fallback(
        self,
        messages: List[Dict[str, Any]],
        provider_override: Optional[str] = None,
        model_override: Optional[str] = None,
        max_tokens: int = 2048,
        temperature: float = 0.1,
        detail: str = "high",
    ) -> Dict[str, Any]:
        order = []
        if provider_override and provider_override != "auto":
            order = [provider_override]
        else:
            sel = self.registry.select_provider()
            if sel:
                order.append(sel)
            for p in self.registry.fallback_order():
                if p not in order:
                    order.append(p)
        # filter to available
        avail = self.registry.available()
        order = [p for p in order if p in avail]

        last_error = None
        from ..core.circuit_breaker import CircuitBreaker
        from ..core.retry import RetryPolicy
        retry = RetryPolicy(max_attempts=2)
        for pid in order:
            client = self.build_client(pid, model_override if (provider_override == pid or provider_override is None) else None)
            if client is None:
                continue
            cb = getattr(self, "_cbs", None) or {}
            breaker = cb.setdefault(pid, CircuitBreaker(failure_threshold=3, recovery_timeout=30.0))
            try:
                if breaker.is_open:
                    logger.warning("vision provider %s circuit OPEN, skipping", pid)
                    last_error = RuntimeError(f"circuit open for {pid}")
                    continue
                result = await retry.execute(
                    client.analyze, messages, max_tokens=max_tokens, temperature=temperature, detail=detail
                )
                breaker._on_success()
                await client.close()
                return result
            except Exception as e:
                breaker._on_failure()
                last_error = e
                logger.warning("vision provider %s failed (retry exhausted/circuit): %s", pid, e)
                await client.close()
                continue
        raise RuntimeError(f"All vision providers failed. Last error: {last_error}")


vision_router = VisionProviderRouter()
