"""Idempotency-key store with TTL and conflict detection."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, Optional


class IdempotencyRecord:
    def __init__(self, key: str, tool_name: str, request_hash: str, status: str = "pending",
                 payload: Any = None, expires_at: float = 0.0):
        self.key = key
        self.tool_name = tool_name
        self.request_hash = request_hash
        self.status = status
        self.payload = payload
        self.expires_at = expires_at

    def is_expired(self) -> bool:
        return self.expires_at > 0 and time.time() > self.expires_at


class IdempotencyStore:
    def __init__(self, ttl_seconds: float = 3600.0):
        self.ttl_seconds = ttl_seconds
        self._records: Dict[str, IdempotencyRecord] = {}

    def _hash(self, payload: Any) -> str:
        raw = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode()).hexdigest()

    def check(self, key: str, tool_name: str, payload: Any) -> Optional[IdempotencyRecord]:
        rec = self._records.get(key)
        if rec is None:
            return None
        if rec.is_expired():
            del self._records[key]
            return None
        if rec.tool_name != tool_name:
            return rec  # conflict: different tool
        if rec.request_hash != self._hash(payload):
            return rec  # conflict: different payload
        return rec

    def claim(self, key: str, tool_name: str, payload: Any) -> IdempotencyRecord:
        rec = IdempotencyRecord(
            key=key, tool_name=tool_name, request_hash=self._hash(payload),
            status="pending", expires_at=time.time() + self.ttl_seconds,
        )
        self._records[key] = rec
        return rec

    def complete(self, key: str, payload: Any) -> None:
        rec = self._records.get(key)
        if rec is not None:
            rec.status = "completed"
            rec.payload = payload

    def fail(self, key: str, error: str) -> None:
        rec = self._records.get(key)
        if rec is not None:
            rec.status = "failed"
            rec.payload = {"error": error}

    def cleanup(self) -> int:
        expired = [k for k, r in self._records.items() if r.is_expired()]
        for k in expired:
            del self._records[k]
        return len(expired)


idempotency_store = IdempotencyStore()
