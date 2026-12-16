"""Tiered Escalation Routing: curl_cffi → Camoucat → Camouwolf/Patchright.

Implements three-tier routing for optimal throughput and RAM usage:
- Tier 1: curl_cffi (TLS impersonation) for static content, APIs, sitemaps
- Tier 2: Camoucat (Firefox) for JS challenges, Cloudflare, Kasada
- Tier 3: Camouwolf/Patchright (Chromium) for Chrome-only APIs
"""

import asyncio
import logging
import os
import random
import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import httpx
from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from ..config import settings

logger = logging.getLogger(__name__)


class EngineTier(str, Enum):
    TIER1_CURL_CFFI = "tier1_curl_cffi"
    TIER2_CAMOUCAT = "tier2_camoucat"
    TIER3_CAMOUWOLF = "tier3_camouwolf"
    TIER3_PATCHRIGHT = "tier3_patchright"


class TargetClassification(str, Enum):
    STATIC_CONTENT = "static_content"
    JSON_API = "json_api"
    SITEMAP = "sitemap"
    AKAMAI_STATIC = "akamai_static"
    JS_REQUIRED = "js_required"
    CLOUDFLARE_CHALLENGE = "cloudflare_challenge"
    KASADA_SHAPE = "kasada_shape"
    DATADOME = "datadome"
    CHROME_ONLY_API = "chrome_only_api"
    WEBGPU_WEBCODECS = "webgpu_webcodecs"
    CHROME_EXTENSION = "chrome_extension"


@dataclass
class RouteDecision:
    tier: EngineTier
    reason: str
    confidence: float
    fallback_tiers: List[EngineTier] = field(default_factory=list)
    estimated_ram_mb: int = 0
    estimated_latency_ms: int = 0


@dataclass
class EscalationResult:
    success: bool
    tier_used: EngineTier
    result: Any
    error: Optional[str] = None
    escalation_path: List[EngineTier] = field(default_factory=list)
    total_time_ms: int = 0
    ram_used_mb: int = 0


class TargetClassifier:
    """Classifies target URLs to determine optimal routing tier."""
    
    # Patterns for each classification
    STATIC_PATTERNS = [
        r"\.(css|js|png|jpg|jpeg|gif|webp|svg|woff|woff2|ttf|eot|ico|pdf|xml|txt)(\?|$)",
        r"/(assets|static|media|images|css|js)/",
    ]
    
    API_PATTERNS = [
        r"/api/",
        r"\.json(\?|$)",
        r"/graphql",
        r"/rest/",
        r"/v\d+/",
    ]
    
    SITEMAP_PATTERNS = [
        r"/sitemap",
        r"sitemap\.xml",
    ]
    
    CLOUDFLARE_PATTERNS = [
        r"cloudflare",
        r"cf-ray",
        r"just a moment",
        r"cf-turnstile",
        r"challenge",
        r"checking your browser",
    ]
    
    KASADA_SHAPE_PATTERNS = [
        r"kasada",
        r"shape",
        r"f5",
        r"datadome",
        r"perimeterx",
    ]
    
    CHROME_ONLY_PATTERNS = [
        r"webgpu",
        r"webcodecs",
        r"webserial",
        r"webusb",
        r"webbluetooth",
        r"webxr",
        r"chrome\.extension",
        r"chrome\.runtime",
    ]
    
    def classify(self, url: str, headers: Optional[Dict[str, str]] = None, 
                 status_code: Optional[int] = None, content: Optional[str] = None) -> TargetClassification:
        """Classify target URL based on multiple signals."""
        url_lower = url.lower()
        
        # Check patterns
        if any(re.search(p, url_lower) for p in self.SITEMAP_PATTERNS):
            return TargetClassification.SITEMAP
        
        if any(re.search(p, url_lower) for p in self.API_PATTERNS):
            return TargetClassification.JSON_API
        
        if any(re.search(p, url_lower) for p in self.STATIC_PATTERNS):
            return TargetClassification.STATIC_CONTENT
        
        # Check status code
        if status_code:
            if status_code in (403, 429):
                return TargetClassification.CLOUDFLARE_CHALLENGE
            if status_code in (503, 509):
                return TargetClassification.KASADA_SHAPE
        
        # Check content if available
        if content:
            content_lower = content.lower()
            if any(p in content_lower for p in self.CLOUDFLARE_PATTERNS):
                return TargetClassification.CLOUDFLARE_CHALLENGE
            if any(p in content_lower for p in self.KASADA_SHAPE_PATTERNS):
                return TargetClassification.KASADA_SHAPE
            if any(p in content_lower for p in self.CHROME_ONLY_PATTERNS):
                return TargetClassification.CHROME_ONLY_API
        
        # Check headers
        if headers:
            headers_lower = {k.lower(): v.lower() for k, v in headers.items()}
            if "cf-ray" in headers_lower or "server" in headers_lower and "cloudflare" in headers_lower.get("server", ""):
                return TargetClassification.CLOUDFLARE_CHALLENGE
        
        # Default to JS required
        return TargetClassification.JS_REQUIRED


class TierRouter:
    """Routes requests to appropriate engine tier with fallback logic."""
    
    TIER_CONFIGS = {
        EngineTier.TIER1_CURL_CFFI: {
            "ram_mb": 5,
            "latency_ms": 50,
            "max_concurrent": 100,
            "handles": [
                TargetClassification.STATIC_CONTENT,
                TargetClassification.JSON_API,
                TargetClassification.SITEMAP,
                TargetClassification.AKAMAI_STATIC,
            ],
        },
        EngineTier.TIER2_CAMOUCAT: {
            "ram_mb": 200,
            "latency_ms": 3000,
            "max_concurrent": 5,
            "handles": [
                TargetClassification.JS_REQUIRED,
                TargetClassification.CLOUDFLARE_CHALLENGE,
                TargetClassification.KASADA_SHAPE,
                TargetClassification.DATADOME,
            ],
        },
        EngineTier.TIER3_CAMOUWOLF: {
            "ram_mb": 300,
            "latency_ms": 5000,
            "max_concurrent": 3,
            "handles": [
                TargetClassification.CHROME_ONLY_API,
                TargetClassification.WEBGPU_WEBCODECS,
                TargetClassification.CHROME_EXTENSION,
            ],
        },
        EngineTier.TIER3_PATCHRIGHT: {
            "ram_mb": 250,
            "latency_ms": 4000,
            "max_concurrent": 3,
            "handles": [
                TargetClassification.CHROME_ONLY_API,
                TargetClassification.WEBGPU_WEBCODECS,
                TargetClassification.CHROME_EXTENSION,
            ],
        },
    }
    
    def __init__(self, ram_limit_mb: int = 2048):
        self.classifier = TargetClassifier()
        self.ram_limit_mb = ram_limit_mb
        self._active_workers: Dict[EngineTier, int] = {tier: 0 for tier in EngineTier}
        self._lock = asyncio.Lock()
    
    def classify_and_route(
        self, 
        url: str, 
        headers: Optional[Dict[str, str]] = None,
        status_code: Optional[int] = None,
        content: Optional[str] = None,
        force_tier: Optional[EngineTier] = None,
    ) -> RouteDecision:
        """Classify target and determine optimal routing tier."""
        
        if force_tier:
            config = self.TIER_CONFIGS[force_tier]
            return RouteDecision(
                tier=force_tier,
                reason=f"Forced to {force_tier.value}",
                confidence=1.0,
                fallback_tiers=self._get_fallback_tiers(force_tier),
                estimated_ram_mb=config["ram_mb"],
                estimated_latency_ms=config["latency_ms"],
            )
        
        classification = self.classifier.classify(url, None, None, None)
        
        # Find best matching tier
        best_tier = None
        best_score = 0
        
        for tier, config in self.TIER_CONFIGS.items():
            if classification in config["handles"]:
                # Check resource availability (synchronous check for sync method)
                current = self._active_workers[tier]
                if current >= config["max_concurrent"]:
                    continue
                
                # Score based on specificity and resource availability
                score = len(config["handles"]) * 10
                if score > best_score:
                    best_score = score
                    best_tier = tier
        
        if best_tier is None:
            best_tier = EngineTier.TIER2_CAMOUCAT  # Default fallback
        
        config = self.TIER_CONFIGS[best_tier]
        return RouteDecision(
            tier=best_tier,
            reason=f"Classified as {classification.value}, routed to {best_tier.value}",
            confidence=0.9,
            fallback_tiers=self._get_fallback_tiers(best_tier),
            estimated_ram_mb=config["ram_mb"],
            estimated_latency_ms=config["latency_ms"],
        )
    
    def _get_fallback_tiers(self, tier: EngineTier) -> List[EngineTier]:
        """Get ordered fallback tiers."""
        fallbacks = {
            EngineTier.TIER1_CURL_CFFI: [EngineTier.TIER2_CAMOUCAT],
            EngineTier.TIER2_CAMOUCAT: [EngineTier.TIER3_CAMOUWOLF, EngineTier.TIER3_PATCHRIGHT],
            EngineTier.TIER3_CAMOUWOLF: [EngineTier.TIER3_PATCHRIGHT, EngineTier.TIER2_CAMOUCAT],
            EngineTier.TIER3_PATCHRIGHT: [EngineTier.TIER3_CAMOUWOLF, EngineTier.TIER2_CAMOUCAT],
        }
        return fallbacks.get(tier, [])
    
    async def acquire_worker(self, tier: EngineTier) -> bool:
        """Acquire a worker slot for the tier."""
        async with self._lock:
            config = self.TIER_CONFIGS[tier]
            if self._active_workers[tier] >= config["max_concurrent"]:
                return False
            self._active_workers[tier] += 1
            return True
    
    async def release_worker(self, tier: EngineTier) -> None:
        """Release a worker slot."""
        async with self._lock:
            if self._active_workers[tier] > 0:
                self._active_workers[tier] -= 1
    
    async def get_stats(self) -> Dict[str, Any]:
        """Get current router statistics."""
        async with self._lock:
            stats = {}
            for tier, config in self.TIER_CONFIGS.items():
                stats[tier.value] = {
                    "active_workers": self._active_workers[tier],
                    "max_workers": config["max_concurrent"],
                    "ram_per_worker_mb": config["ram_mb"],
                    "total_ram_mb": self._active_workers[tier] * config["ram_mb"],
                    "utilization": self._active_workers[tier] / config["max_concurrent"],
                }
            total_ram = sum(s["total_ram_mb"] for s in stats.values())
            stats["total_ram_mb"] = total_ram
            stats["ram_limit_mb"] = self.ram_limit_mb
            stats["ram_utilization"] = total_ram / self.ram_limit_mb
            return stats


class TieredExecutor:
    """Executes requests with automatic tier escalation."""
    
    def __init__(self, router: Optional[TierRouter] = None, ram_limit_mb: int = 2048):
        self.router = router or TierRouter(ram_limit_mb)
        self.max_retries_per_tier = 2
        self.escalation_timeout_ms = 60000
    
    async def execute(
        self,
        url: str,
        operation: Callable[[EngineTier], Awaitable[Any]],
        headers: Optional[Dict[str, str]] = None,
        content: Optional[str] = None,
        status_code: Optional[int] = None,
    ) -> EscalationResult:
        """Execute operation with automatic tier escalation."""
        start_time = time.time()
        escalation_path = []
        
        # Get initial route decision
        decision = self.router.classify_and_route(url, None, None, None)
        tiers_to_try = [decision.tier] + decision.fallback_tiers
        
        last_error = None
        
        for tier in tiers_to_try:
            escalation_path.append(tier)
            
            # Try to acquire worker
            acquired = await self.router.acquire_worker(tier)
            if not acquired:
                logger.warning(f"Tier {tier.value} at capacity, trying fallback")
                continue
            
            try:
                tier_start = time.time()
                
                # Execute with timeout
                result = await asyncio.wait_for(
                    operation(tier),
                    timeout=self.escalation_timeout_ms / 1000,
                )
                
                tier_time = int((time.time() - tier_start) * 1000)
                total_time = int((time.time() - start_time) * 1000)
                
                await self.router.release_worker(tier)
                
                return EscalationResult(
                    success=True,
                    tier_used=tier,
                    result=result,
                    escalation_path=escalation_path,
                    total_time_ms=total_time,
                    ram_used_mb=self.router.TIER_CONFIGS[tier]["ram_mb"],
                )
                
            except asyncio.TimeoutError:
                logger.warning(f"Tier {tier.value} timed out after {self.escalation_timeout_ms}ms")
                await self.router.release_worker(tier)
                last_error = f"Timeout after {self.escalation_timeout_ms}ms"
                
            except Exception as e:
                logger.warning(f"Tier {tier.value} failed: {e}")
                await self.router.release_worker(tier)
                last_error = str(e)
                
                # Check if we should escalate based on error
                if self._should_escalate(e):
                    continue
                else:
                    break
        
        total_time = int((time.time() - start_time) * 1000)
        return EscalationResult(
            success=False,
            tier_used=escalation_path[-1] if escalation_path else EngineTier.TIER2_CAMOUCAT,
            result=None,
            error=last_error or "All tiers exhausted",
            escalation_path=escalation_path,
            total_time_ms=total_time,
        )
    
    def _should_escalate(self, error: Exception) -> bool:
        """Determine if error warrants tier escalation."""
        error_str = str(error).lower()
        escalation_triggers = [
            "timeout",
            "403", "403 forbidden",
            "429", "429 too many requests",
            "503", "503 service unavailable",
            "cloudflare", "cf-turnstile",
            "challenge", "captcha",
            "blocked", "access denied",
            "rate limit", "rate limited",
            "kasada", "datadome", "shape", "perimeterx",
            "firefox not supported", "chrome only",
            "webgl", "webgpu", "webcodecs",
        ]
        return any(trigger in error_str for trigger in escalation_triggers)
    
    async def get_stats(self) -> Dict[str, Any]:
        return await self.router.get_stats()


# ==================== Tier Implementations ====================

class Tier1CurlCffi:
    """Tier 1: curl_cffi for fast static/API requests."""
    
    def __init__(self):
        self.client = None
        self._init_client()
    
    def _init_client(self):
        try:
            import curl_cffi
            self.client = curl_cffi.AsyncSession(
                impersonate="chrome120",
                timeout=30,
            )
        except ImportError:
            logger.warning("curl_cffi not available, falling back to httpx")
            self.client = httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
            )
    
    async def request(
        self,
        method: str,
        url: str,
        **kwargs,
    ) -> httpx.Response:
        if self.client is None:
            self._init_client()
        return await self.client.request(method, url, **kwargs)
    
    async def get(self, url: str, **kwargs) -> httpx.Response:
        return await self.request("GET", url, **kwargs)
    
    async def post(self, url: str, **kwargs) -> httpx.Response:
        return await self.request("POST", url, **kwargs)
    
    async def close(self):
        if self.client:
            await self.client.aclose()


class Tier2Camoucat:
    """Tier 2: Camoucat (Firefox) for JS challenges."""
    
    def __init__(self, profile_dir: Optional[str] = None, proxy: Optional[Dict] = None):
        self.profile_dir = profile_dir
        self.proxy = proxy
        self.browser = None
        self.context = None
    
    async def initialize(self):
        from camoucat.async_api import AsyncCamoucat
        
        self.browser = AsyncCamoucat(
            os="windows",
            headless=True,
            humanize=True,
            geoip=True,
            proxy=self.proxy,
            persistent_context=True,
            user_data_dir=self.profile_dir,
        )
        await self.browser.__aenter__()
    
    async def get_page(self) -> Page:
        if self.context is None:
            self.context = self.browser.browser.contexts[0] if self.browser.browser.contexts else await self.browser.browser.new_context()
        return self.context.pages[0] if self.context.pages else await self.context.new_page()
    
    async def navigate(self, url: str, wait_until: str = "networkidle") -> Dict[str, Any]:
        page = await self.get_page()
        response = await page.goto(url, wait_until=wait_until, timeout=60000)
        await page.wait_for_timeout(1000)
        return {
            "url": page.url,
            "title": await page.title(),
            "status": response.status if response else None,
            "content": await page.content(),
        }
    
    async def close(self):
        if self.browser:
            await self.browser.__aexit__(None, None, None)


class Tier3Camouwolf:
    """Tier 3: Camouwolf (CamouBrowser Chromium preview)."""
    
    def __init__(self, profile_dir: Optional[str] = None):
        self.profile_dir = profile_dir
        self.browser = None
    
    async def initialize(self):
        # Camouwolf uses same API as Camoucat but with Chromium
        try:
            from camouwolf.async_api import AsyncCamouwolf
            self.browser = AsyncCamouwolf(
                os="windows",
                headless=True,
                humanize=True,
                persistent_context=True,
                user_data_dir=self.profile_dir,
            )
            await self.browser.__aenter__()
        except ImportError:
            raise RuntimeError("Camouwolf not available. Install with: pip install camouwolf")
    
    async def get_page(self) -> Page:
        if self.browser is None:
            await self.initialize()
        return self.browser.browser.contexts[0].pages[0]
    
    async def close(self):
        if self.browser:
            await self.browser.__aexit__(None, None, None)


class Tier3Patchright:
    """Tier 3: Patchright (patched Playwright for Chromium stealth)."""
    
    def __init__(self, profile_dir: Optional[str] = None):
        self.profile_dir = profile_dir
        self.browser = None
        self.context = None
    
    async def initialize(self):
        try:
            import patchright.async_api as patchright
            self.playwright = await patchright.async_playwright().start()
            self.browser = await self.playwright.chromium.launch_persistent_context(
                user_data_dir=self.profile_dir,
                headless=True,
                args=["--disable-blink-features=AutomationControlled"],
            )
        except ImportError:
            raise RuntimeError("Patchright not available. Install with: pip install patchright")
    
    async def get_page(self) -> Page:
        if self.context is None:
            self.context = self.browser.contexts[0] if self.browser.contexts else await self.browser.new_context()
        return self.context.pages[0] if self.context.pages else await self.context.new_page()
    
    async def close(self):
        if self.browser:
            await self.browser.close()
        if hasattr(self, 'playwright'):
            await self.playwright.stop()


# ==================== Global Instances ====================

tier_router = TierRouter()
tiered_executor = TieredExecutor()

tier1_client = Tier1CurlCffi()

async def get_tiered_executor() -> TieredExecutor:
    return tiered_executor

async def route_and_execute(
    url: str,
    operation: Callable[[EngineTier], Awaitable[Any]],
    **kwargs,
) -> EscalationResult:
    """Convenience function for tiered execution."""
    return await tiered_executor.execute(url, operation)

async def classify_target(url: str) -> TargetClassification:
    classifier = TargetClassifier()
    return classifier.classify(url)

async def get_routing_decision(url: str) -> RouteDecision:
    return tier_router.classify_and_route(url)
