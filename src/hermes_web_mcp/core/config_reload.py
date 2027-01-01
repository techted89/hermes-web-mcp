"""Atomic config hot-reload with validation and rollback."""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from pydantic import BaseModel


class ConfigHolder:
    def __init__(self, initial: Any):
        self._current = initial
        self._lock = threading.RLock()
        self._listeners: list = []

    @property
    def current(self) -> Any:
        with self._lock:
            return self._current

    def add_listener(self, fn: Callable[[Any, Any], None]) -> None:
        self._listeners.append(fn)

    def reload(self, candidate: Any, validator: Optional[Callable[[Any], bool]] = None) -> bool:
        with self._lock:
            previous = self._current
            try:
                if validator is not None and not validator(candidate):
                    return False
                self._current = candidate
                for fn in self._listeners:
                    try:
                        fn(previous, candidate)
                    except Exception:
                        pass
                return True
            except Exception:
                self._current = previous
                return False
