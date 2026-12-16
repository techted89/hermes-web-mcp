"""Pre-Flight Proxy & Fingerprint Health Vetting.

Validates proxy health, IP reputation, and fingerprint coherence before launching
Camoucat workers to prevent wasting sessions on flagged IPs or mismatched fingerprints.
"""

import asyncio
import hashlib
import json
import logging
import os
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ..config import settings
from ..personas.schema import PersonaProfile, ProxyConfig, ProxyType

logger = logging.getLogger(__name__)


class ProxyHealthStatus(str, Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    BLOCKED = "blocked"
    QUARANTINED = "quarantined"
    UNKNOWN = "unknown"


class FingerprintCheck(str, Enum):
    TIMEZONE = "timezone"
    LOCALE = "locale"
    USER_AGENT = "user_agent"
    VIEWPORT = "viewport"
    SCREEN = "screen"
    NAVIGATOR = "navigator"
    WEBGL = "webgl"
    CANVAS = "canvas"
    AUDIO = "audio"
    FONTS = "fonts"
    PERMISSIONS = "permissions"
    WEBRTC = "webrtc"
    BATTERY = "battery"
    MEDIA_DEVICES = "media_devices"
    WEBDRIVER = "webdriver"
    AUTOMATION_FLAGS = "automation_flags"
    PROXY_CONSISTENCY = "proxy_consistency"


@dataclass
class ProxyHealthCheck:
    """Result of proxy health check."""
    proxy_url: str
    status: ProxyHealthStatus
    latency_ms: float
    ip: str = ""
    country: str = ""
    region: str = ""
    city: str = ""
    isp: str = ""
    asn: str = ""
    fraud_score: float = 0.0
    is_datacenter: bool = False
    is_vpn: bool = False
    is_proxy: bool = False
    is_tor: bool = False
    latency_p50: float = 0.0
    latency_p95: float = 0.0
    success_rate: float = 1.0
    block_count: int = 0
    last_checked: datetime = field(default_factory=datetime.utcnow)
    details: Dict[str, Any] = field(default_factory=dict)
    error: str = ""


@dataclass
class FingerprintAuditResult:
    """Result of fingerprint audit."""
    profile_id: str
    timestamp: datetime
    overall_passed: bool
    checks: Dict[str, Dict[str, Any]]
    mismatches: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    score: float = 1.0


@dataclass
class PreflightResult:
    """Complete pre-flight check result."""
    proxy_health: ProxyHealthCheck
    fingerprint_audit: Optional[FingerprintAuditResult] = None
    ready: bool = False
    blockers: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    recommended_actions: List[str] = field(default_factory=list)
    timestamp: datetime = field(default_factory=datetime.utcnow)


class ProxyHealthVetter:
    """Validates proxy health and IP reputation before use."""
    
    # Free IP intelligence APIs
    IP_API_ENDPOINTS = [
        "http://ip-api.com/json/{ip}?fields=status,country,region,city,isp,as,proxy,hosting,vpn,tor,fraud",
        "https://ipapi.co/{ip}/json/",
        "https://ipinfo.io/{ip}/json",
    ]
    
    # Known bad IP ranges (datacenter/VPN ASNs)
    BAD_ASNS = {
        "AS16276", "AS14618", "AS13335", "AS13335",  # Cloudflare, etc.
        "AS396982", "AS40065", "AS20473",  # Known hosting
    }
    
    # Known bad IP ranges (CIDR)
    BAD_CIDRS = [
        "104.16.0.0/12",    # Cloudflare
        "172.64.0.0/13",    # Cloudflare
        "104.24.0.0/14",    # Cloudflare
        "104.31.0.0/16",    # Cloudflare
        "141.101.64.0/18",  # Cloudflare
        "108.162.192.0/18", # Cloudflare
        "190.93.240.0/20",  # Cloudflare
        "188.114.96.0/20",  # Cloudflare
        "197.234.240.0/22", # Cloudflare
        "198.41.128.0/17",  # Cloudflare
        "162.158.0.0/15",   # Cloudflare
        "104.16.0.0/13",    # Cloudflare
    }
    
    def __init__(
        self,
        timeout: float = 10.0,
        max_concurrent: int = 5,
        cache_ttl: int = 3600,
    ):
        self.timeout = timeout
        self.max_concurrent = max_concurrent
        self.cache_ttl = cache_ttl
        self._cache: Dict[str, Tuple[ProxyHealthCheck, datetime]] = {}
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._client = httpx.AsyncClient(timeout=timeout, follow_redirects=True)
    
    async def close(self):
        await self._client.aclose()
    
    def _get_cache_key(self, proxy_url: str) -> str:
        return hashlib.sha256(proxy_url.encode()).hexdigest()[:16]
    
    def _is_cached(self, key: str) -> bool:
        if key not in self._cache:
            return False
        _, cached_time = self._cache[key]
        return (datetime.utcnow() - cached_time).total_seconds() < self.cache_ttl
    
    def _get_cached(self, key: str) -> Optional[ProxyHealthCheck]:
        if self._is_cached(key):
            return self._cache[key][0]
        return None
    
    def _set_cache(self, key: str, result: ProxyHealthCheck) -> None:
        self._cache[key] = (result, datetime.utcnow())
    
    def _is_ip_in_cidr(self, ip: str, cidr: str) -> bool:
        """Check if IP is in CIDR range."""
        try:
            import ipaddress
            ip_addr = ipaddress.ip_address(ip)
            network = ipaddress.ip_network(cidr)
            return ip_addr in network
        except Exception:
            return False
    
    def _check_bad_cidrs(self, ip: str) -> bool:
        """Check if IP is in known bad CIDR ranges."""
        for cidr in self.BAD_CIDRS:
            if self._is_ip_in_cidr(ip, cidr):
                return True
        return False
    
    async def check_proxy(
        self,
        proxy_url: str,
        force_refresh: bool = False,
    ) -> ProxyHealthCheck:
        """Comprehensive proxy health check."""
        cache_key = self._get_cache_key(proxy_url)
        
        if not force_refresh:
            cached = self._get_cached(proxy_url)
            if cached:
                return cached
        
        async with self._semaphore:
            return await self._perform_check(proxy_url)
    
    async def _perform_check(self, proxy_url: str) -> ProxyHealthCheck:
        """Perform comprehensive proxy health check."""
        result = ProxyHealthCheck(proxy_url=proxy_url)
        start_time = time.time()
        
        # Parse proxy
        parsed = None
        try:
            from urllib.parse import urlparse
            parsed = urlparse(proxy_url)
        except Exception:
            result.status = ProxyHealthStatus.BLOCKED
            result.error = "Invalid proxy URL format"
            return result
        
        # Test connectivity and measure latency
        latencies = []
        success_count = 0
        test_urls = [
            "http://httpbin.org/ip",
            "http://ip-api.com/json",
            "https://httpbin.org/headers",
        ]
        
        for test_url in test_urls:
            try:
                async with httpx.AsyncClient(
                    proxy=proxy_url,
                    timeout=10.0,
                    follow_redirects=True,
                ) as client:
                    start = time.time()
                    resp = await client.get(test_url)
                    latency = (time.time() - start) * 1000
                    latencies.append(latency)
                    
                    if resp.status_code == 200:
                        success_count += 1
                        
                        # Parse IP info
                        if test_url == "http://ip-api.com/json" or test_url == "http://ip-api.com/json":
                            try:
                                data = resp.json()
                                result.ip = data.get("query", "")
                                result.country = data.get("countryCode", "")
                                result.region = data.get("region", "")
                                result.city = data.get("city", "")
                                result.isp = data.get("isp", "")
                                result.asn = data.get("as", "")
                                result.fraud_score = data.get("fraud", 0.0) if "fraud" in data else 0.0
                                result.is_datacenter = data.get("hosting", False)
                                result.is_vpn = data.get("vpn", False)
                                result.is_proxy = data.get("proxy", False)
                                result.is_tor = data.get("tor", False)
                            except Exception:
                                pass
                        
            except Exception as e:
                logger.debug(f"Proxy test failed for {test_url}: {e}")
        
        # Calculate metrics
        result.latency_ms = sum(latencies) / len(latencies) if latencies else 0.0
        
        if latencies:
            sorted_lat = sorted(latencies)
            n = len(sorted_lat)
            result.latency_p50 = sorted_lat[n // 2]
            result.latency_p95 = sorted_lat[int(n * 0.95)]
        
        result.success_rate = success_count / len(test_urls) if test_urls else 0.0
        
        # Check IP reputation
        if result.ip:
            result.is_datacenter = self._check_bad_cidrs(result.ip)
            
            # Additional IP reputation checks could be added here
            # e.g., check against AbuseIPDB, IPQualityScore, etc.
        
        # Determine health status
        if result.success_rate == 0:
            result.status = ProxyHealthStatus.BLOCKED
            result.error = "All connectivity tests failed"
        elif result.success_rate < 0.5:
            result.status = ProxyHealthStatus.DEGRADED
        elif result.success_rate < 0.8:
            result.status = ProxyHealthStatus.DEGRADED
        elif result.fraud_score > 0.5:
            result.status = ProxyHealthStatus.BLOCKED
            result.error = f"High fraud score: {result.fraud_score}"
        elif result.is_datacenter or result.is_vpn or result.is_proxy or result.is_tor:
            result.status = ProxyHealthStatus.DEGRADED
        elif result.latency_ms > 10000:
            result.status = ProxyHealthStatus.DEGRADED
        else:
            result.status = ProxyHealthStatus.HEALTHY
        
        result.last_checked = datetime.utcnow()
        result.details = {
            "latencies": latencies,
            "test_count": len(test_urls),
            "success_count": success_count,
        }
        
        return result
    
    async def check_multiple(
        self,
        proxy_urls: List[str],
        force_refresh: bool = False,
    ) -> List[ProxyHealthCheck]:
        """Check multiple proxies concurrently."""
        tasks = [self.check_proxy(url, force_refresh) for url in proxy_urls]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        results_list = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                logger.error(f"Proxy check failed for {proxy_urls[i]}: {result}")
                ch = ProxyHealthCheck(proxy_url=proxy_urls[i])
                ch.status = ProxyHealthStatus.UNKNOWN
                ch.error = str(result)
                results_list.append(ch)
            else:
                results_list.append(result)
        
        return results_list
    
    async def get_best_proxies(
        self,
        proxy_urls: List[str],
        min_health: ProxyHealthStatus = ProxyHealthStatus.HEALTHY,
        limit: int = 10,
    ) -> List[ProxyHealthCheck]:
        """Get best proxies from a list."""
        checks = await self.check_multiple(proxy_urls)
        
        # Filter by health
        healthy = [c for c in checks if c.status == min_health]
        
        # Sort by latency and success rate
        healthy.sort(key=lambda c: (c.latency_ms, -c.success_rate))
        
        return healthy[:limit]


class FingerprintAuditor:
    """Audits browser fingerprint coherence with proxy geolocation."""
    
    def __init__(self):
        self.audit_history: List[FingerprintAuditResult] = []
    
    async def audit(
        self,
        page: Any,  # Playwright Page
        profile: Any,  # PersonaProfile
    ) -> FingerprintAuditResult:
        """Run comprehensive fingerprint audit."""
        checks = {}
        mismatches = []
        warnings = []
        
        # Run all checks
        checks["timezone"] = await self._check_timezone(page)
        checks["locale"] = await self._check_locale(page)
        checks["user_agent"] = await self._check_user_agent(page)
        checks["viewport"] = await self._check_viewport(page)
        checks["screen"] = await self._check_screen(page)
        checks["navigator"] = await self._check_navigator(page)
        checks["webgl"] = await self._check_webgl(page)
        checks["canvas"] = await self._check_canvas(page)
        checks["audio"] = await self._check_audio(page)
        checks["fonts"] = await self._check_fonts(page)
        checks["permissions"] = await self._check_permissions(page)
        checks["webrtc"] = await self._check_webrtc(page)
        checks["battery"] = await self._check_battery(page)
        checks["media_devices"] = await self._check_media_devices(page)
        checks["webdriver"] = await self._check_webdriver(page)
        checks["automation_flags"] = await self._check_automation_flags(page)
        
        # Proxy consistency check
        if hasattr(profile, 'proxy') and hasattr(profile, 'fingerprint'):
            checks["proxy_consistency"] = await self._check_proxy_consistency(page, profile)
        
        # Collect mismatches and warnings
        for name, check in checks.items():
            if not check.get("passed", True):
                if check.get("severity") == "error":
                    mismatches.append(f"{name}: {check.get('details', 'Failed')}")
                else:
                    warnings.append(f"{name}: {check.get('details', 'Warning')}")
        
        # Calculate score
        passed = sum(1 for c in checks.values() if c.get("passed", False))
        total = len(checks)
        score = passed / total if total > 0 else 0.0
        
        result = FingerprintAuditResult(
            profile_id=getattr(profile, 'id', 'unknown'),
            timestamp=datetime.utcnow(),
            overall_passed=len(mismatches) == 0,
            checks=checks,
            mismatches=mismatches,
            warnings=warnings,
            score=score,
        )
        
        return result
    
    # ==================== Individual Checks ====================
    
    async def _check_timezone(self, page) -> Dict[str, Any]:
        try:
            tz = await page.evaluate("Intl.DateTimeFormat().resolvedOptions().timeZone")
            offset = await page.evaluate("new Date().getTimezoneOffset()")
            return {
                "passed": True,
                "actual": f"timezone={tz}, offset={offset}",
                "details": f"Timezone: {tz}, Offset: {offset} minutes",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "error"}
    
    async def _check_locale(self, page) -> Dict[str, Any]:
        try:
            locale = await page.evaluate("navigator.language")
            languages = await page.evaluate("navigator.languages")
            return {
                "passed": True,
                "actual": f"language={locale}, languages={languages}",
                "details": f"Primary: {locale}, All: {languages}",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "error"}
    
    async def _check_user_agent(self, page) -> Dict[str, Any]:
        try:
            ua = await page.evaluate("navigator.userAgent")
            ua_lower = ua.lower()
            automation_indicators = [
                "headless", "phantom", "selenium", "webdriver",
                "puppeteer", "playwright", "automation",
            ]
            automation_detected = any(ind in ua_lower for ind in automation_indicators)
            
            return {
                "passed": not automation_detected,
                "actual": ua[:200],
                "details": "Automation detected in UA" if automation_detected else "Clean UA",
                "severity": "error" if automation_detected else "info",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "error"}
    
    async def _check_viewport(self, page) -> Dict[str, Any]:
        try:
            viewport = page.viewport_size
            if not viewport:
                return {"passed": False, "error": "Viewport not set", "severity": "error"}
            return {
                "passed": True,
                "actual": f"{viewport['width']}x{viewport['height']}",
                "details": f"Viewport: {viewport['width']}x{viewport['height']}",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "error"}
    
    async def _check_screen(self, page) -> Dict[str, Any]:
        try:
            screen = await page.evaluate("""
                () => ({
                    width: screen.width,
                    height: screen.height,
                    availWidth: screen.availWidth,
                    availHeight: screen.availHeight,
                    colorDepth: screen.colorDepth,
                    pixelDepth: screen.pixelDepth,
                })
            """)
            return {
                "passed": True,
                "actual": f"{screen['width']}x{screen['height']}, depth={screen['colorDepth']}",
                "details": f"Screen: {screen['width']}x{screen['height']}, Depth: {screen['colorDepth']}",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "warning"}
    
    async def _check_navigator(self, page) -> Dict[str, Any]:
        try:
            nav = await page.evaluate("""
                () => ({
                    platform: navigator.platform,
                    vendor: navigator.vendor,
                    vendorSub: navigator.vendorSub,
                    product: navigator.product,
                    productSub: navigator.productSub,
                    hardwareConcurrency: navigator.hardwareConcurrency,
                    deviceMemory: navigator.deviceMemory,
                    maxTouchPoints: navigator.maxTouchPoints,
                    cookieEnabled: navigator.cookieEnabled,
                    doNotTrack: navigator.doNotTrack,
                    webdriver: navigator.webdriver,
                })
            """)
            
            webdriver_detected = nav.get("webdriver", False)
            
            return {
                "passed": not webdriver_detected,
                "actual": f"webdriver={nav.get('webdriver')}, platform={nav.get('platform')}",
                "details": "webdriver flag detected" if webdriver_detected else "Clean navigator",
                "severity": "error" if webdriver_detected else "info",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "error"}
    
    async def _check_webgl(self, page) -> Dict[str, Any]:
        try:
            webgl = await page.evaluate("""
                () => {
                    const canvas = document.createElement('canvas');
                    const gl = canvas.getContext('webgl') || canvas.getContext('experimental-webgl');
                    if (!gl) return { supported: false };
                    const debugInfo = gl.getExtension('WEBGL_debug_renderer_info');
                    return {
                        vendor: debugInfo ? gl.getParameter(debugInfo.UNMASKED_VENDOR_WEBGL) : 'unknown',
                        renderer: debugInfo ? gl.getParameter(debugInfo.UNMASKED_RENDERER_WEBGL) : 'unknown',
                        version: gl.getParameter(gl.VERSION),
                        shadingLanguage: gl.getParameter(gl.SHADING_LANGUAGE_VERSION),
                    };
                }
            """)
            
            return {
                "passed": True,
                "actual": f"vendor={webgl.get('vendor')}, renderer={webgl.get('renderer')}",
                "details": f"Vendor: {webgl.get('vendor')}, Renderer: {webgl.get('renderer')}",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "warning"}
    
    async def _check_canvas(self, page) -> Dict[str, Any]:
        try:
            canvas_hash = await page.evaluate("""
                () => {
                    const canvas = document.createElement('canvas');
                    const ctx = canvas.getContext('2d');
                    ctx.textBaseline = 'top';
                    ctx.font = '14px Arial';
                    ctx.fillStyle = '#f60';
                    ctx.fillRect(125, 1, 62, 20);
                    ctx.fillStyle = '#069';
                    ctx.font = '14px Arial';
                    ctx.fillText('Fingerprint', 2, 15);
                    ctx.fillStyle = 'rgba(102, 204, 0, 0.7)';
                    ctx.fillRect(110, 5, 60, 30);
                    return canvas.toDataURL();
                }
            """)
            
            canvas_hash = hashlib.sha256(canvas_hash.encode()).hexdigest()[:16]
            
            return {
                "passed": True,
                "actual": canvas_hash,
                "details": f"Canvas hash: {canvas_hash}",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "warning"}
    
    async def _check_audio(self, page) -> Dict[str, Any]:
        try:
            audio_hash = await page.evaluate("""
                () => {
                    try {
                        const ctx = new (window.AudioContext || window.webkitAudioContext)();
                        const oscillator = ctx.createOscillator();
                        const analyser = ctx.createAnalyser();
                        const gainNode = ctx.createGain();
                        oscillator.connect(analyser);
                        analyser.connect(gainNode);
                        gainNode.connect(ctx.destination);
                        oscillator.frequency.value = 10000;
                        gainNode.gain.value = 0;
                        oscillator.start(0);
                        const buffer = new Float32Array(1024);
                        analyser.getFloatFrequencyData(buffer);
                        oscillator.stop(0);
                        const hash = Array.from(buffer).reduce((h, v) => {
                            return ((h << 5) - h) + Math.abs(Math.round(v * 10000));
                        }, 0);
                        return hash.toString();
                    } catch (e) {
                        return 'error:' + e.message;
                    }
                }
            """)
            
            return {
                "passed": True,
                "actual": audio_hash,
                "details": f"Audio hash: {audio_hash}",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "warning"}
    
    async def _check_fonts(self, page) -> Dict[str, Any]:
        try:
            fonts = await page.evaluate("""
                () => {
                    const baseFonts = ['monospace', 'sans-serif', 'serif'];
                    const testFonts = [
                        'Arial', 'Arial Black', 'Arial Narrow', 'Arial Rounded MT Bold',
                        'Calibri', 'Cambria', 'Comic Sans MS', 'Consolas', 'Courier New',
                        'Georgia', 'Helvetica', 'Impact', 'Times New Roman', 'Trebuchet MS',
                        'Verdana', 'Tahoma', 'Lucida Console', 'Lucida Sans Unicode',
                        'Palatino Linotype', 'Segoe UI', 'Symbol', 'Webdings', 'Wingdings'
                    ];
                    const detected = [];
                    const testString = 'mmmmmmmmmmlli';
                    const testSize = '72px';
                    const context = document.createElement('canvas').getContext('2d');
                    context.font = testSize + ' monospace';
                    const baseWidth = context.measureText(testString).width;
                    context.font = testSize + ' sans-serif';
                    const sansWidth = context.measureText(testString).width;
                    context.font = testSize + ' serif';
                    const serifWidth = context.measureText(testString).width;
                    
                    for (const font of testFonts) {
                        context.font = testSize + ' ' + font;
                        const width = context.measureText(testString).width;
                        if (width !== baseWidth && width !== sansWidth && width !== serifWidth) {
                            detected.push(font);
                        }
                    }
                    return detected;
                }
            """)
            
            return {
                "passed": True,
                "actual": f"{len(fonts)} fonts detected",
                "details": f"Detected fonts: {', '.join(fonts[:10])}{'...' if len(fonts) > 10 else ''}",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "warning"}
    
    async def _check_permissions(self, page) -> Dict[str, Any]:
        try:
            perms = await page.evaluate("""
                () => {
                    const perms = ['geolocation', 'notifications', 'camera', 'microphone', 'clipboard-read', 'clipboard-write'];
                    return Promise.all(perms.map(p => navigator.permissions.query({name: p}).then(r => r.state))).then(states => {
                        return Object.fromEntries(perms.map((p, i) => [p, states[i]]));
                    });
                }
            """)
            
            return {
                "passed": True,
                "actual": str(perms),
                "details": f"Permissions: {perms}",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "warning"}
    
    async def _check_webrtc(self, page) -> Dict[str, Any]:
        try:
            local_ips = await page.evaluate("""
                () => {
                    return new Promise((resolve) => {
                        const ips = new Set();
                        const pc = new RTCPeerConnection({iceServers: [{urls: 'stun:stun.l.google.com:19302'}]});
                        pc.createDataChannel('');
                        pc.createOffer().then(offer => pc.setLocalDescription(offer));
                        pc.onicecandidate = (ice) => {
                            if (!ice.candidate) {
                                resolve(Array.from(ips));
                            }
                            const match = ice.candidate.candidate.match(/(\\d+\\.\\d+\\.\\d+\\.\\d+)/);
                            if (match) ips.add(match[1]);
                        };
                    });
                }
            """)
            
            return {
                "passed": len(local_ips) == 0,
                "actual": f"local IPs: {local_ips}",
                "details": f"Local IPs exposed: {local_ips}" if local_ips else "No WebRTC leak",
                "severity": "error" if local_ips else "info",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "warning"}
    
    async def _check_battery(self, page) -> Dict[str, Any]:
        try:
            battery = await page.evaluate("""
                () => navigator.getBattery ? navigator.getBattery().then(b => ({
                    charging: b.charging,
                    level: b.level,
                    chargingTime: b.chargingTime,
                    dischargingTime: b.dischargingTime,
                }) : { unsupported: true }
            """)
            
            return {
                "passed": True,
                "actual": str(battery),
                "details": f"Battery: {battery}",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "warning"}
    
    async def _check_media_devices(self, page) -> Dict[str, Any]:
        try:
            devices = await page.evaluate("""
                () => navigator.mediaDevices.enumerateDevices().then(devices => 
                    devices.reduce((acc, d) => {
                        acc[d.kind] = (acc[d.kind] || 0) + 1;
                        return acc;
                    }, {})
            """)
            
            return {
                "passed": True,
                "actual": str(devices),
                "details": f"Devices: {devices}",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "warning"}
    
    async def _check_webdriver(self, page) -> Dict[str, Any]:
        try:
            webdriver = await page.evaluate("navigator.webdriver")
            return {
                "passed": not webdriver,
                "actual": webdriver,
                "details": "webdriver flag detected" if webdriver else "Clean",
                "severity": "error" if webdriver else "info",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "error"}
    
    async def _check_automation_flags(self, page) -> Dict[str, Any]:
        try:
            automation = await page.evaluate("""
                () => {
                    const indicators = {};
                    indicators.webdriver = navigator.webdriver;
                    indicators.chrome = window.chrome ? 'present' : 'absent';
                    indicators.callPhantom = window.callPhantom ? 'present' : 'absent';
                    indicators.phantom = window._phantom ? 'present' : 'absent';
                    indicators.buff = window.Buffer ? 'present' : 'absent';
                    indicators.emitter = window.emit ? 'present' : 'absent';
                    indicators.spawn = window.spawn ? 'present' : 'absent';
                    indicators.domAutomation = window.domAutomation ? 'present' : 'absent';
                    indicators.domAutomationController = window.domAutomationController ? 'present' : 'absent';
                    return indicators;
                }
            """)
            
            detected = [k for k, v in webdriver.items() if v and v != 'absent' and v !== False]
            
            return {
                "passed": len(detected) == 0,
                "actual": str(webdriver),
                "details": f"Detected: {detected}" if detected else "Clean",
                "severity": "error" if detected else "info",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "error"}
    
    async def _check_proxy_consistency(self, page, profile) -> Dict[str, Any]:
        """Check proxy/geolocation consistency."""
        try:
            # Get IP and geolocation
            geo = await page.evaluate("""
                () => fetch('https://ipapi.co/json/').then(r => r.json()).catch(() => ({}))
            """)
            
            # Check timezone match
            tz = await page.evaluate("Intl.DateTimeFormat().resolvedOptions().timeZone")
            
            # Check if proxy country matches fingerprint timezone
            proxy_country = profile.proxy.country if hasattr(profile, 'proxy') else ""
            fingerprint_tz = profile.fingerprint.timezone if hasattr(profile, 'fingerprint') else ""
            
            tz_match = True
            if proxy_country and fingerprint_tz:
                # Simple country to timezone mapping check
                country_tz_map = {
                    "US": "America/", "GB": "Europe/London", "DE": "Europe/Berlin",
                    "FR": "Europe/Paris", "JP": "Asia/Tokyo", "CN": "Asia/Shanghai",
                    "RU": "Europe/Moscow", "BR": "America/Sao_Paulo",
                }
                expected_prefix = country_tz_map.get(proxy_country.upper(), "")
                if expected_prefix and not tz.startswith(expected_prefix):
                    tz_match = False
            
            return {
                "passed": True,
                "actual": f"geo={geo}, tz={tz}",
                "details": f"Geo: {geo}, Timezone: {tz}, Match: {tz_match}",
            }
        except Exception as e:
            return {"passed": False, "error": str(e), "severity": "warning"}


class PreflightVetter:
    """Complete pre-flight vetting system."""
    
    def __init__(
        self,
        proxy_vetter: Optional[Any] = None,
        fingerprint_auditor: Optional[FingerprintAuditor] = None,
    ):
        self.proxy_vetter = proxy_vetter or ProxyHealthVetter()
        self.fingerprint_auditor = fingerprint_auditor or FingerprintAuditor()
    
    async def run_preflight(
        self,
        page: Any,  # Playwright Page
        profile: Any,  # PersonaProfile
        proxy_url: Optional[str] = None,
    ) -> PreflightResult:
        """Run complete pre-flight checks."""
        
        # Use proxy from profile if not provided
        proxy_url = proxy_url or (profile.proxy.proxy_url if hasattr(profile, 'proxy') else None)
        
        # Check proxy health
        proxy_health = None
        if proxy_url:
            proxy_health = await self.proxy_vetter.check_proxy(proxy_url)
        else:
            # Create a default "no proxy" health check
            proxy_health = ProxyHealthCheck(
                proxy_url="direct",
                status=ProxyHealthStatus.HEALTHY,
                latency_ms=0.0,
            )
        
        # Run fingerprint audit
        fingerprint_audit = await self.fingerprint_auditor.audit(page, profile)
        
        # Determine overall readiness
        blockers = []
        warnings = []
        recommended_actions = []
        
        # Check proxy health
        if proxy_health.status == ProxyHealthStatus.BLOCKED:
            blockers.append(f"Proxy blocked: {proxy_health.error}")
            recommended_actions.append("Rotate proxy or use direct connection")
        elif proxy_health.status == ProxyHealthStatus.DEGRADED:
            warnings.append(f"Proxy degraded: {proxy_health.error}")
            recommended_actions.append("Consider proxy rotation")
        elif proxy_health.status == ProxyHealthStatus.QUARANTINED:
            blockers.append("Proxy quarantined")
            recommended_actions.append("Wait for quarantine to expire or use different proxy")
        
        # Check fingerprint
        if not fingerprint_audit.overall_passed:
            blockers.append(f"Fingerprint audit failed: {len(fingerprint_audit.mismatches)} mismatches")
            recommended_actions.append("Review fingerprint configuration or recreate persona")
        
        if fingerprint_audit.warnings:
            warnings.extend(fingerprint_audit.warnings)
            recommended_actions.append("Review fingerprint warnings")
        
        # Check proxy consistency
        proxy_consistency = fingerprint_audit.checks.get("proxy_consistency", {})
        if not proxy_consistency.get("passed", True):
            warnings.append("Proxy/fingerprint inconsistency detected")
            recommended_actions.append("Ensure proxy geolocation matches fingerprint timezone/locale")
        
        ready = len(blockers) == 0
        
        return PreflightResult(
            proxy_health=proxy_health,
            fingerprint_audit=fingerprint_audit,
            ready=ready,
            blockers=blockers,
            warnings=warnings,
            recommended_actions=recommended_actions,
        )


# Global instances
proxy_health_vetter = ProxyHealthVetter()
fingerprint_auditor = FingerprintAuditor()
preflight_vetter = PreflightVetter()


async def run_preflight_check(
    page: Any,
    profile: Any,
    proxy_url: Optional[str] = None,
) -> PreflightResult:
    """Run complete pre-flight checks."""
    return await preflight_vetter.run_preflight(page, profile, proxy_url)


async def quick_proxy_check(proxy_url: str) -> ProxyHealthCheck:
    """Quick proxy health check."""
    return await proxy_health_vetter.check_proxy(proxy_url)


async def quick_fingerprint_audit(page, profile) -> FingerprintAuditResult:
    """Quick fingerprint audit."""
    return await fingerprint_auditor.audit(page, profile)


async def get_best_available_proxies(
    proxy_urls: List[str],
    limit: int = 5,
) -> List[ProxyHealthCheck]:
    """Get best proxies from a list."""
    return await proxy_health_vetter.get_best_proxies(proxy_urls)
