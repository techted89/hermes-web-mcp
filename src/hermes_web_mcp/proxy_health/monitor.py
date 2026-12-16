"""Proxy Health Monitoring & Telemetry System.

Tracks per-proxy metrics (success_rate, avg_latency_ms, block_count),
deprioritizes degraded endpoints, and provides intelligent proxy selection.
"""

import asyncio
import json
import logging
import random
import time
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import aiosqlite

from ..personas.schema import ProxyConfig, ProxyType
from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class ProxyMetrics:
    """Detailed proxy metrics."""
    proxy_id: str
    proxy_url: str
    
    # Request metrics
    total_requests: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    blocked_requests: int = 0
    timeout_requests: int = 0
    
    # Latency metrics
    latencies_ms: List[float] = field(default_factory=list)
    avg_latency_ms: float = 0.0
    min_latency_ms: float = 0.0
    max_latency_ms: float = 0.0
    p50_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    p99_latency_ms: float = 0.0
    
    # Success rates
    success_rate: float = 1.0
    block_rate: float = 0.0
    timeout_rate: float = 0.0
    
    # Time windows
    window_start: datetime = field(default_factory=datetime.utcnow)
    last_request: Optional[datetime] = None
    last_success: Optional[datetime] = None
    last_failure: Optional[datetime] = None
    last_block: Optional[datetime] = None
    
    # Consecutive tracking
    consecutive_failures: int = 0
    consecutive_successes: int = 0
    consecutive_blocks: int = 0
    
    # Geo metadata
    country: str = ""
    region: str = ""
    city: str = ""
    isp: str = ""
    asn: str = ""
    
    # Health scoring
    health_score: float = 1.0
    status: str = "healthy"  # healthy, degraded, blocked, quarantined
    
    # Metadata
    first_seen: datetime = field(default_factory=datetime.utcnow)
    last_updated: datetime = field(default_factory=datetime.utcnow)
    tags: List[str] = field(default_factory=list)
    
    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["window_start"] = self.window_start.isoformat()
        d["last_request"] = self.last_request.isoformat() if self.last_request else None
        d["last_success"] = self.last_success.isoformat() if self.last_success else None
        d["last_failure"] = self.last_failure.isoformat() if self.last_failure else None
        d["last_block"] = self.last_block.isoformat() if self.last_block else None
        d["first_seen"] = self.first_seen.isoformat()
        d["last_updated"] = self.last_updated.isoformat()
        return d
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProxyMetrics":
        # Convert datetime strings back
        for key in ["window_start", "last_request", "last_success", "last_failure", 
                    "last_block", "first_seen", "last_updated"]:
            if key in data and data[key]:
                data[key] = datetime.fromisoformat(data[key])
        return cls(**data)


@dataclass
class ProxyHealthConfig:
    """Configuration for proxy health monitoring."""
    # Database
    db_path: str = ""
    
    # Health thresholds
    min_success_rate: float = 0.7
    max_block_rate: float = 0.3
    max_timeout_rate: float = 0.2
    max_avg_latency_ms: float = 10000
    
    # Consecutive failure thresholds
    max_consecutive_failures: int = 5
    max_consecutive_blocks: int = 3
    
    # Quarantine settings
    quarantine_duration_hours: int = 24
    auto_recovery: bool = True
    recovery_check_interval_minutes: int = 60
    
    # Latency percentiles window
    latency_window_size: int = 100
    
    # Scoring weights
    success_rate_weight: float = 0.4
    latency_weight: float = 0.3
    block_rate_weight: float = 0.2
    recency_weight: float = 0.1
    
    # Time windows
    metrics_window_hours: int = 24
    min_requests_for_scoring: int = 10


class ProxyHealthMonitor:
    """Monitors and manages proxy health with SQLite persistence."""
    
    def __init__(self, config: Optional[ProxyHealthConfig] = None):
        self.config = config or ProxyHealthConfig()
        self.config.db_path = self.config.db_path or str(
            str(Path(settings.skills_output_dir) / "proxy_health" / "proxy_metrics.db")
        )
        
        self.db_path = Path(self.config.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        
        self._pool: Optional[aiosqlite.Connection] = None
        self._initialized = False
        self._cache: Dict[str, ProxyMetrics] = {}
        self._lock = asyncio.Lock()
    
    async def initialize(self) -> None:
        if self._initialized:
            return
        
        async with self._lock:
            if self._initialized:
                return
            
            self._pool = await aiosqlite.connect(
                self.config.db_path,
                timeout=30.0,
                isolation_level=None,
            )
            self._pool.row_factory = aiosqlite.Row
            
            await self._pool.execute("PRAGMA journal_mode=WAL")
            await self._pool.execute("PRAGMA synchronous=NORMAL")
            await self._pool.execute("PRAGMA cache_size=-32768")
            
            await self._create_schema()
            await self._load_cache()
            
            self._initialized = True
            logger.info(f"Proxy health monitor initialized at {self.config.db_path}")
    
    async def _create_schema(self) -> None:
        schema = """
        CREATE TABLE IF NOT EXISTS proxy_metrics (
            proxy_id TEXT PRIMARY KEY,
            proxy_url TEXT NOT NULL,
            total_requests INTEGER DEFAULT 0,
            successful_requests INTEGER DEFAULT 0,
            failed_requests INTEGER DEFAULT 0,
            blocked_requests INTEGER DEFAULT 0,
            timeout_requests INTEGER DEFAULT 0,
            latencies_ms TEXT DEFAULT '[]',
            avg_latency_ms REAL DEFAULT 0.0,
            min_latency_ms REAL DEFAULT 0.0,
            max_latency_ms REAL DEFAULT 0.0,
            p50_latency_ms REAL DEFAULT 0.0,
            p95_latency_ms REAL DEFAULT 0.0,
            p99_latency_ms REAL DEFAULT 0.0,
            success_rate REAL DEFAULT 1.0,
            block_rate REAL DEFAULT 0.0,
            timeout_rate REAL DEFAULT 0.0,
            window_start TEXT NOT NULL,
            last_request TEXT,
            last_success TEXT,
            last_failure TEXT,
            last_block TEXT,
            consecutive_failures INTEGER DEFAULT 0,
            consecutive_successes INTEGER DEFAULT 0,
            consecutive_blocks INTEGER DEFAULT 0,
            country TEXT DEFAULT '',
            region TEXT DEFAULT '',
            city TEXT DEFAULT '',
            isp TEXT DEFAULT '',
            asn TEXT DEFAULT '',
            health_score REAL DEFAULT 1.0,
            status TEXT DEFAULT 'healthy',
            first_seen TEXT NOT NULL,
            last_updated TEXT NOT NULL,
            tags TEXT DEFAULT '[]'
        );
        
        CREATE INDEX IF NOT EXISTS idx_metrics_status ON proxy_metrics(status);
        CREATE INDEX IF NOT EXISTS idx_metrics_health ON proxy_metrics(health_score);
        CREATE INDEX IF NOT EXISTS idx_metrics_last_req ON proxy_metrics(last_request);
        """
        await self._pool.executescript(schema)
        await self._pool.commit()
    
    async def _load_cache(self) -> None:
        cursor = await self._pool.execute("SELECT * FROM proxy_metrics")
        rows = await cursor.fetchall()
        
        for row in rows:
            data = dict(row)
            # Parse JSON fields
            data["latencies_ms"] = json.loads(data["latencies_ms"] or "[]")
            data["tags"] = json.loads(data["tags"] or "[]")
            
            # Convert datetime strings
            for key in ["window_start", "last_request", "last_success", "last_failure", 
                       "last_block", "first_seen", "last_updated"]:
                if data.get(key):
                    data[key] = datetime.fromisoformat(data[key])
            
            metrics = ProxyMetrics(**data)
            self._cache[metrics.proxy_id] = metrics
        
        logger.info(f"Loaded {len(self._cache)} proxy metrics from database")
    
    async def close(self) -> None:
        if self._pool:
            await self._pool.close()
            self._pool = None
            self._initialized = False
    
    def _generate_proxy_id(self, proxy_url: str) -> str:
        import hashlib
        return hashlib.sha256(proxy_url.encode()).hexdigest()[:16]
    
    async def record_request(
        self,
        proxy_url: str,
        success: bool,
        latency_ms: float,
        blocked: bool = False,
        timeout: bool = False,
        proxy_config: Optional[Dict[str, Any]] = None,
    ) -> ProxyMetrics:
        """Record a request result for a proxy."""
        if not self._initialized:
            await self.initialize()
        
        proxy_id = self._generate_proxy_id(proxy_url)
        
        async with self._lock:
            # Get or create metrics
            if proxy_id in self._cache:
                metrics = self._cache[proxy_id]
            else:
                metrics = ProxyMetrics(
                    proxy_id=proxy_id,
                    proxy_url=proxy_url,
                    country=proxy_config.get("country", "") if proxy_config else "",
                    region=proxy_config.get("region", "") if proxy_config else "",
                    city=proxy_config.get("city", "") if proxy_config else "",
                    isp=proxy_config.get("isp", "") if proxy_config else "",
                    asn=proxy_config.get("asn", "") if proxy_config else "",
                )
                self._cache[proxy_id] = metrics
            
            now = datetime.utcnow()
            
            # Update metrics
            metrics.total_requests += 1
            metrics.last_request = now
            metrics.last_updated = now
            
            # Update latency tracking
            metrics.latencies_ms.append(latency_ms)
            if len(metrics.latencies_ms) > self.config.latency_window_size:
                metrics.latencies_ms = metrics.latencies_ms[-self.config.latency_window_size:]
            
            self._recalculate_latency_percentiles(metrics)
            
            if success:
                metrics.successful_requests += 1
                metrics.consecutive_successes += 1
                metrics.consecutive_failures = 0
                metrics.consecutive_blocks = 0
                metrics.last_success = now
            else:
                metrics.failed_requests += 1
                metrics.consecutive_failures += 1
                metrics.consecutive_successes = 0
                metrics.last_failure = now
            
            if blocked:
                metrics.blocked_requests += 1
                metrics.consecutive_blocks += 1
                metrics.consecutive_successes = 0
                metrics.last_block = now
            else:
                metrics.consecutive_blocks = 0
            
            if timeout:
                metrics.timeout_requests += 1
            
            # Recalculate rates
            self._recalculate_rates(metrics)
            
            # Update health score and status
            self._recalculate_health(metrics)
            
            # Persist
            await self._persist_metrics(metrics)
            
            return metrics
    
    def _recalculate_latency_percentiles(self, metrics: ProxyMetrics) -> None:
        """Recalculate latency percentiles."""
        if not metrics.latencies_ms:
            metrics.avg_latency_ms = 0.0
            metrics.min_latency_ms = 0.0
            metrics.max_latency_ms = 0.0
            metrics.p50_latency_ms = 0.0
            metrics.p95_latency_ms = 0.0
            metrics.p99_latency_ms = 0.0
            return
        
        sorted_latencies = sorted(metrics.latencies_ms)
        n = len(sorted_latencies)
        
        metrics.min_latency_ms = sorted_latencies[0]
        metrics.max_latency_ms = sorted_latencies[-1]
        metrics.avg_latency_ms = sum(sorted_latencies) / n
        
        # Percentiles
        def percentile(p: float) -> float:
            idx = int(n * p)
            return sorted_latencies[min(idx, n - 1)]
        
        metrics.p50_latency_ms = percentile(0.50)
        metrics.p95_latency_ms = percentile(0.95)
        metrics.p99_latency_ms = percentile(0.99)
    
    def _recalculate_rates(self, metrics: ProxyMetrics) -> None:
        """Recalculate success/block/timeout rates."""
        if metrics.total_requests > 0:
            metrics.success_rate = metrics.successful_requests / metrics.total_requests
            metrics.block_rate = metrics.blocked_requests / metrics.total_requests
            metrics.timeout_rate = metrics.timeout_requests / metrics.total_requests
        else:
            metrics.success_rate = 1.0
            metrics.block_rate = 0.0
            metrics.timeout_rate = 0.0
    
    def _recalculate_health(self, metrics: ProxyMetrics) -> None:
        """Recalculate health score and status."""
        config = self.config
        
        # Check if we have enough data
        if metrics.total_requests < config.min_requests_for_scoring:
            metrics.health_score = 1.0
            metrics.status = "healthy"
            return
        
        # Calculate component scores
        success_score = metrics.success_rate * config.success_rate_weight
        
        # Latency score (inverse, normalized)
        latency_score = 0.0
        if metrics.avg_latency_ms > 0:
            latency_score = max(0, 1 - (metrics.avg_latency_ms / config.max_avg_latency_ms))
        latency_score *= config.latency_weight
        
        block_score = (1 - metrics.block_rate) * config.block_rate_weight
        
        # Recency score (recent activity)
        recency_score = 0.0
        if metrics.last_request:
            hours_since = (datetime.utcnow() - metrics.last_request).total_seconds() / 3600
            recency_score = max(0, 1 - (hours_since / config.metrics_window_hours))
        recency_score *= config.recency_weight
        
        metrics.health_score = success_score + latency_score + block_score + recency_score
        metrics.health_score = max(0.0, min(1.0, metrics.health_score))
        
        # Determine status
        if metrics.health_score >= 0.8 and metrics.consecutive_blocks == 0:
            metrics.status = "healthy"
        elif metrics.health_score >= 0.5 and metrics.consecutive_blocks < config.max_consecutive_blocks:
            metrics.status = "degraded"
        elif metrics.health_score < 0.3 or metrics.consecutive_blocks >= config.max_consecutive_blocks:
            metrics.status = "blocked"
        else:
            metrics.status = "degraded"
    
    async def _persist_metrics(self, metrics: ProxyMetrics) -> None:
        """Persist metrics to database."""
        if not self._pool:
            return
        
        await self._pool.execute(
            """INSERT OR REPLACE INTO proxy_metrics 
               (proxy_id, proxy_url, total_requests, successful_requests, failed_requests,
                blocked_requests, timeout_requests, latencies_ms, avg_latency_ms,
                min_latency_ms, max_latency_ms, p50_latency_ms, p95_latency_ms, p99_latency_ms,
                success_rate, block_rate, timeout_rate, window_start, last_request,
                last_success, last_failure, last_block, consecutive_failures,
                consecutive_successes, consecutive_blocks, country, region, city,
                isp, asn, health_score, status, first_seen, last_updated, tags)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                metrics.proxy_id, metrics.proxy_url, metrics.total_requests,
                metrics.successful_requests, metrics.failed_requests, metrics.blocked_requests,
                metrics.timeout_requests, json.dumps(metrics.latencies_ms),
                metrics.avg_latency_ms, metrics.min_latency_ms, metrics.max_latency_ms,
                metrics.p50_latency_ms, metrics.p95_latency_ms, metrics.p99_latency_ms,
                metrics.success_rate, metrics.block_rate, metrics.timeout_rate,
                metrics.window_start.isoformat(),
                metrics.last_request.isoformat() if metrics.last_request else None,
                metrics.last_success.isoformat() if metrics.last_success else None,
                metrics.last_failure.isoformat() if metrics.last_failure else None,
                metrics.last_block.isoformat() if metrics.last_block else None,
                metrics.consecutive_failures, metrics.consecutive_successes,
                metrics.consecutive_blocks, metrics.country, metrics.region,
                metrics.city, metrics.isp, metrics.asn, metrics.health_score,
                metrics.status, metrics.first_seen.isoformat(),
                metrics.last_updated.isoformat(), json.dumps(metrics.tags),
            )
        )
        await self._pool.commit()
    
    # ==================== Query Methods ====================
    
    async def get_metrics(self, proxy_url: str) -> Optional[Dict[str, Any]]:
        """Get metrics for a proxy."""
        proxy_id = self._generate_proxy_id(proxy_url)
        metrics = self._cache.get(proxy_id)
        return metrics.to_dict() if metrics else None
    
    async def get_best_proxies(
        self,
        min_health: float = 0.5,
        max_latency_ms: Optional[float] = None,
        countries: Optional[List[str]] = None,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Get best proxies based on health score."""
        if not self._initialized:
            await self.initialize()
        
        async with self._lock:
            candidates = []
            for metrics in self._cache.values():
                if metrics.health_score < min_health:
                    continue
                if metrics.status == "blocked":
                    continue
                if max_latency_ms and metrics.avg_latency_ms > max_latency_ms:
                    continue
                if countries and metrics.country.upper() not in [c.upper() for c in countries]:
                    continue
                
                candidates.append(metrics)
            
            # Sort by health score descending
            candidates.sort(key=lambda m: m.health_score, reverse=True)
            
            return [m.to_dict() for m in candidates[:limit]]
    
    async def get_degraded_proxies(self) -> List[Dict[str, Any]]:
        """Get proxies that need attention."""
        if not self._initialized:
            await self.initialize()
        
        async with self._lock:
            degraded = [
                m.to_dict() for m in self._cache.values()
                if m.status in ("degraded", "blocked") or m.health_score < 0.5
            ]
            return sorted(degraded, key=lambda m: m["health_score"])
    
    async def quarantine_proxy(self, proxy_url: str, duration_hours: Optional[int] = None) -> bool:
        """Manually quarantine a proxy."""
        proxy_id = self._generate_proxy_id(proxy_url)
        metrics = self._cache.get(proxy_id)
        
        if not metrics:
            return False
        
        duration = duration_hours or self.config.quarantine_duration_hours
        metrics.status = "quarantined"
        metrics.last_updated = datetime.utcnow()
        metrics.tags.append(f"quarantined:{datetime.utcnow().isoformat()}:{duration}h")
        
        await self._persist_metrics(metrics)
        logger.warning(f"Quarantined proxy {proxy_url} for {duration} hours")
        return True
    
    async def recover_proxy(self, proxy_url: str) -> bool:
        """Attempt to recover a quarantined/blocked proxy."""
        proxy_id = self._generate_proxy_id(proxy_url)
        metrics = self._cache.get(proxy_id)
        
        if not metrics:
            return False
        
        # Reset consecutive counters
        metrics.consecutive_failures = 0
        metrics.consecutive_blocks = 0
        metrics.status = "healthy"
        metrics.health_score = 1.0
        metrics.last_updated = datetime.utcnow()
        
        await self._persist_metrics(metrics)
        logger.info(f"Recovered proxy {proxy_url}")
        return True
    
    async def run_maintenance(self) -> Dict[str, int]:
        """Run maintenance tasks."""
        if not self._initialized:
            await self.initialize()
        
        results = {"quarantined": 0, "recovered": 0, "degraded": 0}
        
        async with self._lock:
            for metrics in self._cache.values():
                # Auto-quarantine blocked proxies
                if metrics.status == "blocked" and "quarantined" not in str(metrics.tags):
                    await self.quarantine_proxy(metrics.proxy_url)
                    results["quarantined"] += 1
                
                # Check for auto-recovery
                if self.config.auto_recovery and metrics.status == "quarantined":
                    if metrics.last_block:
                        hours_quarantined = (datetime.utcnow() - metrics.last_block).total_seconds() / 3600
                        if hours_quarantined >= self.config.quarantine_duration_hours:
                            await self.recover_proxy(metrics.proxy_url)
                            results["recovered"] += 1
                
                # Count degraded
                if metrics.status == "degraded":
                    results["degraded"] += 1
        
        logger.info(f"Proxy maintenance completed: {results}")
        return results
    
    async def get_stats(self) -> Dict[str, Any]:
        """Get overall proxy pool statistics."""
        if not self._initialized:
            await self.initialize()
        
        async with self._lock:
            total = len(self._cache)
            healthy = sum(1 for m in self._cache.values() if m.status == "healthy")
            degraded = sum(1 for m in self._cache.values() if m.status == "degraded")
            blocked = sum(1 for m in self._cache.values() if m.status == "blocked")
            quarantined = sum(1 for m in self._cache.values() if m.status == "quarantined")
            
            avg_health = sum(m.health_score for m in self._cache.values()) / max(1, len(self._cache))
            avg_latency = sum(m.avg_latency_ms for m in self._cache.values()) / max(1, len(self._cache))
            total_requests = sum(m.total_requests for m in self._cache.values())
            total_success = sum(m.successful_requests for m in self._cache.values())
            
            return {
                "total_proxies": total,
                "healthy": healthy,
                "degraded": degraded,
                "blocked": blocked,
                "quarantined": quarantined,
                "avg_health_score": round(avg_health, 3),
                "avg_latency_ms": round(avg_latency, 1),
                "total_requests": total_requests,
                "success_rate": round(total_success / max(1, total_requests), 3) if total_requests else 0,
            }


# Global proxy health monitor
proxy_health_monitor = ProxyHealthMonitor()


async def record_proxy_result(
    proxy_url: str,
    success: bool,
    latency_ms: float,
    blocked: bool = False,
    timeout: bool = False,
    proxy_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Record a proxy request result."""
    metrics = await proxy_health_monitor.record_request(
        proxy_url, success, latency_ms, blocked, timeout, proxy_config
    )
    return metrics.to_dict()


async def get_healthy_proxies(
    limit: int = 10,
    min_health: float = 0.7,
    countries: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Get best healthy proxies."""
    return await proxy_health_monitor.get_best_proxies(
        limit=limit, min_health=min_health, countries=countries
    )


async def run_proxy_maintenance() -> Dict[str, int]:
    """Run proxy maintenance tasks."""
    return await proxy_health_monitor.run_maintenance()


async def get_proxy_stats() -> Dict[str, Any]:
    """Get proxy pool statistics."""
    return await proxy_health_monitor.get_stats()
