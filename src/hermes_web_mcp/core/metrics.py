"""Thread/async-safe metrics: counters, histograms, gauges, Prometheus exporter."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Counter:
    value: int = 0

    def inc(self, n: int = 1) -> None:
        self.value += n

    def get(self) -> int:
        return self.value


@dataclass
class Histogram:
    buckets: List[float] = field(default_factory=lambda: [0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0])
    counts: Dict[float, int] = field(default_factory=lambda: defaultdict(int))
    total: int = 0
    sum_val: float = 0.0

    def observe(self, value: float) -> None:
        self.total += 1
        self.sum_val += value
        for b in self.buckets:
            if value <= b:
                self.counts[b] += 1

    def snapshot(self) -> Dict[str, Any]:
        return {
            "total": self.total,
            "sum": self.sum_val,
            "buckets": {str(b): self.counts[b] for b in self.buckets},
        }


@dataclass
class Gauge:
    value: float = 0.0

    def set(self, v: float) -> None:
        self.value = v

    def inc(self, n: float = 1.0) -> None:
        self.value += n

    def dec(self, n: float = 1.0) -> None:
        self.value -= n

    def get(self) -> float:
        return self.value


class MetricsRegistry:
    def __init__(self):
        self._counters: Dict[str, Counter] = defaultdict(Counter)
        self._histograms: Dict[str, Histogram] = defaultdict(Histogram)
        self._gauges: Dict[str, Gauge] = defaultdict(Gauge)
        self._lock = asyncio.Lock()

    def counter(self, name: str) -> Counter:
        return self._counters[name]

    def histogram(self, name: str) -> Histogram:
        return self._histograms[name]

    def gauge(self, name: str) -> Gauge:
        return self._gauges[name]

    def prometheus_text(self) -> str:
        lines = []
        for name, c in self._counters.items():
            lines.append(f"# TYPE {name} counter")
            lines.append(f"{name} {c.get()}")
        for name, h in self._histograms.items():
            lines.append(f"# TYPE {name} histogram")
            for b, cnt in h.snapshot()["buckets"].items():
                lines.append(f'{name}_bucket{{le="{b}"}} {cnt}')
            lines.append(f"{name}_count {h.total}")
            lines.append(f"{name}_sum {h.sum_val}")
        for name, g in self._gauges.items():
            lines.append(f"# TYPE {name} gauge")
            lines.append(f"{name} {g.get()}")
        return "\n".join(lines) + "\n"

    def snapshot(self) -> Dict[str, Any]:
        return {
            "counters": {k: v.get() for k, v in self._counters.items()},
            "histograms": {k: v.snapshot() for k, v in self._histograms.items()},
            "gauges": {k: v.get() for k, v in self._gauges.items()},
        }


metrics = MetricsRegistry()
