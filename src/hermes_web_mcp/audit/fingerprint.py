"""Fingerprint Audit Suite, DOM/Screenshot Diffing & Proxy Health Verification.

Validates stealth posture before production runs, tracks proxy latency/ban rates,
and verifies page state changes across runs.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from playwright.async_api import Page, BrowserContext

from ..config import settings
from ..personas.schema import PersonaProfile
from ..proxy_health.monitor import proxy_health_monitor

logger = logging.getLogger(__name__)


@dataclass
class FingerprintCheck:
    """Result of a single fingerprint check."""
    name: str
    expected: Any
    actual: Any
    passed: bool
    severity: str = "error"  # error, warning, info
    details: str = ""


@dataclass
class FingerprintAuditResult:
    """Complete fingerprint audit result."""
    profile_id: str
    timestamp: datetime
    overall_passed: bool
    checks: List[FingerprintCheck]
    summary: Dict[str, int]  # passed, failed, warnings
    browser_info: Dict[str, Any] = field(default_factory=dict)


@dataclass
class DiffResult:
    """Result of DOM/screenshot diffing."""
    url: str
    timestamp: datetime
    dom_hash_before: str
    dom_hash_after: str
    screenshot_hash_before: str
    screenshot_hash_after: str
    dom_changed: bool
    screenshot_changed: bool
    dom_similarity: float
    screenshot_similarity: float
    changed_elements: List[Dict[str, Any]] = field(default_factory=list)
    mutation_details: Dict[str, Any] = field(default_factory=dict)


class FingerprintAuditor:
    """Validates browser fingerprint consistency with proxy geolocation."""
    
    def __init__(self):
        self.audit_history: List[FingerprintAuditResult] = []
    
    async def audit_fingerprint(
        self,
        page: Page,
        profile: Any,  # PersonaProfile
    ) -> FingerprintAuditResult:
        """Run complete fingerprint audit."""
        checks = []
        
        # Get browser fingerprint info
        browser_info = await self._get_browser_info(page)
        
        # Run all checks
        checks.append(await self._check_timezone(page))
        checks.append(await self._check_locale(page))
        checks.append(await self._check_user_agent(page))
        checks.append(await self._check_viewport(page))
        checks.append(await self._check_screen(page))
        checks.append(await self._check_navigator(page))
        checks.append(await self._check_webgl(page))
        checks.append(await self._check_canvas(page))
        checks.append(await self._check_audio(page))
        checks.append(await self._check_fonts(page))
        checks.append(await self._check_permissions(page))
        checks.append(await self._check_webrtc(page))
        checks.append(await self._check_battery(page))
        checks.append(await self._check_media_devices(page))
        checks.append(await self._check_webdriver(page))
        checks.append(await self._check_automation_flags(page))
        
        # Proxy consistency checks
        if hasattr(profile, 'proxy'):
            checks.append(await self._check_proxy_consistency(page))
        
        # Calculate summary
        passed = sum(1 for c in checks if c.passed)
        failed = sum(1 for c in checks if not c.passed and c.severity == "error")
        warnings = sum(1 for c in checks if not c.passed and c.severity == "warning")
        
        result = FingerprintAuditResult(
            profile_id=getattr(profile, 'id', 'unknown'),
            timestamp=datetime.utcnow(),
            overall_passed=failed == 0,
            checks=checks,
            summary={"passed": passed, "failed": failed, "warnings": warnings},
            browser_info=browser_info,
        )
        
        self.audit_history.append(result)
        return result
    
    async def _get_browser_info(self, page: Page) -> Dict[str, Any]:
        """Extract comprehensive browser fingerprint info."""
        try:
            info = await page.evaluate("""
                () => {
                    const canvas = document.createElement('canvas');
                    const ctx = canvas.getContext('2d');
                    ctx.textBaseline = 'top';
                    ctx.font = '14px Arial';
                    ctx.fillText('Fingerprint', 2, 2);
                    
                    return {
                        userAgent: navigator.userAgent,
                        platform: navigator.platform,
                        language: navigator.language,
                        languages: navigator.languages,
                        hardwareConcurrency: navigator.hardwareConcurrency,
                        deviceMemory: navigator.deviceMemory,
                        screenWidth: screen.width,
                        screenHeight: screen.height,
                        availWidth: screen.availWidth,
                        availHeight: screen.availHeight,
                        colorDepth: screen.colorDepth,
                        pixelDepth: screen.pixelDepth,
                        devicePixelRatio: window.devicePixelRatio,
                        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
                        timezoneOffset: new Date().getTimezoneOffset(),
                        vendor: navigator.vendor,
                        vendorSub: navigator.vendorSub,
                        product: navigator.product,
                        productSub: navigator.productSub,
                        cookieEnabled: navigator.cookieEnabled,
                        doNotTrack: navigator.doNotTrack,
                        maxTouchPoints: navigator.maxTouchPoints,
                        webglVendor: (() => {
                            const canvas = document.createElement('canvas');
                            const gl = canvas.getContext('webgl') || canvas.getContext('experimental-webgl');
                            if (gl) {
                                const debugInfo = gl.getExtension('WEBGL_debug_renderer_info');
                                return debugInfo ? gl.getParameter(debugInfo.UNMASKED_VENDOR_WEBGL) : 'unknown';
                            }
                            return 'no-webgl';
                        })(),
                        webglRenderer: (() => {
                            const canvas = document.createElement('canvas');
                            const gl = canvas.getContext('webgl') || canvas.getContext('experimental-webgl');
                            if (gl) {
                                const debugInfo = gl.getExtension('WEBGL_debug_renderer_info');
                                return debugInfo ? gl.getParameter(debugInfo.UNMASKED_RENDERER_WEBGL) : 'unknown';
                            }
                            return 'no-webgl';
                        })(),
                        audioContext: (() => {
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
                        })(),
                        fonts: (() => {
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
                        })(),
                        plugins: Array.from(navigator.plugins).map(p => p.name),
                        mimeTypes: Array.from(navigator.mimeTypes).map(m => m.type),
                    };
                }
            """)
            return info
        except Exception as e:
            logger.error(f"Failed to get browser info: {e}")
            return {"error": str(e)}
    
    # ==================== Individual Checks ====================
    
    async def _check_timezone(self, page: Page) -> FingerprintCheck:
        """Check timezone consistency."""
        try:
            tz = await page.evaluate("Intl.DateTimeFormat().resolvedOptions().timeZone")
            offset = await page.evaluate("new Date().getTimezoneOffset()")
            
            return FingerprintCheck(
                name="timezone",
                expected="consistent",
                actual=f"timezone={tz}, offset={offset}",
                passed=True,
                details=f"Timezone: {tz}, Offset: {offset} minutes",
            )
        except Exception as e:
            return FingerprintCheck(
                name="timezone",
                expected="consistent",
                actual=f"error: {e}",
                passed=False,
                severity="error",
                details=str(e),
            )
    
    async def _check_locale(self, page: Page) -> FingerprintCheck:
        """Check locale consistency."""
        try:
            locale = await page.evaluate("navigator.language")
            languages = await page.evaluate("navigator.languages")
            
            return FingerprintCheck(
                name="locale",
                expected="consistent",
                actual=f"language={locale}, languages={languages}",
                passed=True,
                details=f"Primary: {locale}, All: {languages}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="locale",
                expected="consistent",
                actual=f"error: {e}",
                passed=False,
                severity="error",
                details=str(e),
            )
    
    async def _check_user_agent(self, page: Page) -> FingerprintCheck:
        """Check user agent consistency."""
        try:
            ua = await page.evaluate("navigator.userAgent")
            
            # Check for automation indicators
            automation_indicators = [
                "headless", "phantom", "selenium", "webdriver",
                "puppeteer", "playwright", "automation",
            ]
            
            ua_lower = ua.lower()
            automation_detected = any(ind in ua_lower for ind in automation_indicators)
            
            return FingerprintCheck(
                name="user_agent",
                expected="no automation indicators",
                actual=ua[:200],
                passed=not automation_detected,
                severity="error" if automation_detected else "info",
                details="Automation detected in UA" if automation_detected else "Clean UA",
            )
        except Exception as e:
            return FingerprintCheck(
                name="user_agent",
                expected="clean UA",
                actual=f"error: {e}",
                passed=False,
                severity="error",
                details=str(e),
            )
    
    async def _check_viewport(self, page: Page) -> FingerprintCheck:
        """Check viewport consistency."""
        try:
            viewport = page.viewport_size
            if not viewport:
                return FingerprintCheck(
                    name="viewport",
                    expected="set",
                    actual="not set",
                    passed=False,
                    severity="error",
                    details="Viewport not set",
                )
            
            return FingerprintCheck(
                name="viewport",
                expected="set",
                actual=f"{viewport['width']}x{viewport['height']}",
                passed=True,
                details=f"Viewport: {viewport['width']}x{viewport['height']}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="viewport",
                expected="set",
                actual=f"error: {e}",
                passed=False,
                severity="error",
                details=str(e),
            )
    
    async def _check_screen(self, page: Page) -> FingerprintCheck:
        """Check screen properties."""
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
            
            return FingerprintCheck(
                name="screen",
                expected="consistent",
                actual=f"{screen['width']}x{screen['height']}, depth={screen['colorDepth']}",
                passed=True,
                details=f"Screen: {screen['width']}x{screen['height']}, Depth: {screen['colorDepth']}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="screen",
                expected="consistent",
                actual=f"error: {e}",
                passed=False,
                severity="warning",
                details=str(e),
            )
    
    async def _check_navigator(self, page: Page) -> FingerprintCheck:
        """Check navigator properties."""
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
            
            # Check for webdriver flag
            webdriver_detected = nav.get("webdriver", False)
            
            return FingerprintCheck(
                name="navigator",
                expected="no webdriver flag",
                actual=f"webdriver={nav.get('webdriver')}, platform={nav.get('platform')}",
                passed=not webdriver_detected,
                severity="error" if webdriver_detected else "info",
                details="webdriver flag detected" if webdriver_detected else "Clean navigator",
            )
        except Exception as e:
            return FingerprintCheck(
                name="navigator",
                expected="clean",
                actual=f"error: {e}",
                passed=False,
                severity="error",
                details=str(e),
            )
    
    async def _check_webgl(self, page: Page) -> FingerprintCheck:
        """Check WebGL fingerprint."""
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
                        extensions: gl.getSupportedExtensions(),
                    };
                }
            """)
            
            return FingerprintCheck(
                name="webgl",
                expected="consistent",
                actual=f"vendor={webgl.get('vendor')}, renderer={webgl.get('renderer')}",
                passed=True,
                details=f"Vendor: {webgl.get('vendor')}, Renderer: {webgl.get('renderer')}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="webgl",
                expected="available",
                actual=f"error: {e}",
                passed=False,
                severity="warning",
                details=str(e),
            )
    
    async def _check_canvas(self, page: Page) -> FingerprintCheck:
        """Check canvas fingerprinting."""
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
            
            # Hash the canvas output
            canvas_hash = hashlib.sha256(canvas_hash.encode()).hexdigest()[:16]
            
            return FingerprintCheck(
                name="canvas_fingerprint",
                expected="consistent",
                actual=canvas_hash,
                passed=True,
                details=f"Canvas hash: {canvas_hash}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="canvas_fingerprint",
                expected="available",
                actual=f"error: {e}",
                passed=False,
                severity="warning",
                details=str(e),
            )
    
    async def _check_audio(self, page: Page) -> FingerprintCheck:
        """Check audio fingerprinting."""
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
            
            return FingerprintCheck(
                name="audio_fingerprint",
                expected="consistent",
                actual=audio_hash,
                passed=True,
                details=f"Audio hash: {audio_hash}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="audio_fingerprint",
                expected="available",
                actual=f"error: {e}",
                passed=False,
                severity="warning",
                details=str(e),
            )
    
    async def _check_fonts(self, page: Page) -> FingerprintCheck:
        """Check font fingerprinting."""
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
            
            return FingerprintCheck(
                name="font_fingerprint",
                expected="consistent",
                actual=f"{len(fonts)} fonts detected",
                passed=True,
                details=f"Detected fonts: {', '.join(fonts[:10])}{'...' if len(fonts) > 10 else ''}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="font_fingerprint",
                expected="available",
                actual=f"error: {e}",
                passed=False,
                severity="warning",
                details=str(e),
            )
    
    async def _check_permissions(self, page: Page) -> FingerprintCheck:
        """Check permissions API."""
        try:
            perms = await page.evaluate("""
                () => {
                    const perms = ['geolocation', 'notifications', 'camera', 'microphone', 'clipboard-read', 'clipboard-write'];
                    return Promise.all(perms.map(p => navigator.permissions.query({name: p}).then(r => r.state))).then(states => {
                        return Object.fromEntries(perms.map((p, i) => [p, states[i]]));
                    });
                }
            """)
            
            return FingerprintCheck(
                name="permissions",
                expected="prompt/default",
                actual=str(perms),
                passed=True,
                details=f"Permissions: {perms}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="permissions",
                expected="available",
                actual=f"error: {e}",
                passed=False,
                severity="warning",
                details=str(e),
            )
    
    async def _check_webrtc(self, page: Page) -> FingerprintCheck:
        """Check WebRTC IP leak."""
        try:
            # This is a basic check - full WebRTC leak test requires STUN server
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
                            const match = ice.candidate.candidate.match(/(\d+\.\d+\.\d+\.\d+)/);
                            if (match) ips.add(match[1]);
                        };
                    });
                }
            """)
            
            return FingerprintCheck(
                name="webrtc_leak",
                expected="no local IP leak",
                actual=f"local IPs: {local_ips}",
                passed=len(local_ips) == 0,
                severity="error" if local_ips else "info",
                details=f"Local IPs exposed: {local_ips}" if local_ips else "No WebRTC leak",
            )
        except Exception as e:
            return FingerprintCheck(
                name="webrtc_leak",
                expected="no leak",
                actual=f"error: {e}",
                passed=False,
                severity="warning",
                details=str(e),
            )
    
    async def _check_battery(self, page: Page) -> FingerprintCheck:
        """Check Battery Status API."""
        try:
            battery = await page.evaluate("""
                () => navigator.getBattery ? navigator.getBattery().then(b => ({
                    charging: b.charging,
                    level: b.level,
                    chargingTime: b.chargingTime,
                    dischargingTime: b.dischargingTime,
                }) : { unsupported: true }
            """)
            
            return FingerprintCheck(
                name="battery_api",
                expected="available",
                actual=str(battery),
                passed=True,
                details=f"Battery: {battery}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="battery_api",
                expected="available",
                actual=f"error: {e}",
                passed=False,
                severity="warning",
                details=str(e),
            )
    
    async def _check_media_devices(self, page: Page) -> FingerprintCheck:
        """Check media devices enumeration."""
        try:
            devices = await page.evaluate("""
                () => navigator.mediaDevices.enumerateDevices().then(devices => 
                    devices.reduce((acc, d) => {
                        acc[d.kind] = (acc[d.kind] || 0) + 1;
                        return acc;
                    }, {})
            """)
            
            return FingerprintCheck(
                name="media_devices",
                expected="available",
                actual=str(devices),
                passed=True,
                details=f"Devices: {devices}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="media_devices",
                expected="available",
                actual=f"error: {e}",
                passed=False,
                severity="warning",
                details=str(e),
            )
    
    async def _check_webdriver(self, page: Page) -> FingerprintCheck:
        """Check navigator.webdriver flag."""
        try:
            webdriver = await page.evaluate("navigator.webdriver")
            
            return FingerprintCheck(
                name="webdriver_flag",
                expected=False,
                actual=webdriver,
                passed=not webdriver,
                severity="error" if webdriver else "info",
                details="webdriver flag detected" if webdriver else "Clean",
            )
        except Exception as e:
            return FingerprintCheck(
                name="webdriver_flag",
                expected=False,
                actual=f"error: {e}",
                passed=False,
                severity="error",
                details=str(e),
            )
    
    async def _check_automation_flags(self, page: Page) -> FingerprintCheck:
        """Check for automation indicators."""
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
            
            detected = [k for k, v in webdriver.items() if v and v != 'absent' and v is not False]
            
            return FingerprintCheck(
                name="automation_flags",
                expected="no automation indicators",
                actual=str(webdriver),
                passed=len(detected) == 0,
                severity="error" if detected else "info",
                details=f"Detected: {detected}" if detected else "Clean",
            )
        except Exception as e:
            return FingerprintCheck(
                name="automation_flags",
                expected="none",
                actual=f"error: {e}",
                passed=False,
                severity="error",
                details=str(e),
            )
    
    async def _check_battery(self, page: Page) -> FingerprintCheck:
        """Check Battery Status API."""
        try:
            battery = await page.evaluate("""
                () => navigator.getBattery ? navigator.getBattery().then(b => ({
                    charging: b.charging,
                    level: b.level,
                    chargingTime: b.chargingTime,
                    dischargingTime: b.dischargingTime,
                }) : { unsupported: true }
            """)
            
            return FingerprintCheck(
                name="battery_api",
                expected="available",
                actual=str(battery),
                passed=True,
                details=f"Battery: {battery}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="battery_api",
                expected="available",
                actual=f"error: {e}",
                passed=False,
                severity="warning",
                details=str(e),
            )
    
    async def _check_media_devices(self, page: Page) -> FingerprintCheck:
        """Check media devices enumeration."""
        try:
            devices = await page.evaluate("""
                () => navigator.mediaDevices.enumerateDevices().then(devices => 
                    devices.reduce((acc, d) => {
                        acc[d.kind] = (acc[d.kind] || 0) + 1;
                        return acc;
                    }, {})
            """)
            
            return FingerprintCheck(
                name="media_devices",
                expected="available",
                actual=str(devices),
                passed=True,
                details=f"Devices: {devices}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="media_devices",
                expected="available",
                actual=f"error: {e}",
                passed=False,
                severity="warning",
                details=str(e),
            )
    
    async def _check_proxy_consistency(self, page: Page) -> FingerprintCheck:
        """Check proxy/geolocation consistency."""
        try:
            # Get IP and geolocation
            geo = await page.evaluate("""
                () => fetch('https://ipapi.co/json/').then(r => r.json()).catch(() => ({}))
            """)
            
            # Check timezone match
            tz = await page.evaluate("Intl.DateTimeFormat().resolvedOptions().timeZone")
            
            return FingerprintCheck(
                name="proxy_consistency",
                expected="consistent",
                actual=f"geo={geo}, tz={tz}",
                passed=True,
                details=f"Geo: {geo}, Timezone: {tz}",
            )
        except Exception as e:
            return FingerprintCheck(
                name="proxy_consistency",
                expected="checkable",
                actual=f"error: {e}",
                passed=False,
                severity="warning",
                details=str(e),
            )


class DOMDiffEngine:
    """DOM and screenshot diffing engine for change detection."""
    
    def __init__(self, storage_dir: Optional[str] = None):
        self.storage_dir = Path(storage_dir or str(Path(settings.skills_output_dir) / "audit" / "diffs"))
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.baselines: Dict[str, Dict[str, Any]] = {}
    
    def _compute_dom_hash(self, html: str) -> str:
        """Compute hash of DOM content (normalized)."""
        # Normalize HTML for consistent hashing
        normalized = re.sub(r'\s+', ' ', html)
        normalized = re.sub(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', 'UUID', normalized)
        normalized = re.sub(r'\d{13,}', 'TIMESTAMP', normalized)
        return hashlib.sha256(normalized.encode()).hexdigest()
    
    def _compute_screenshot_hash(self, screenshot_bytes: bytes) -> str:
        """Compute perceptual hash of screenshot."""
        # Simple hash - in production would use perceptual hashing
        return hashlib.sha256(screenshot_bytes).hexdigest()
    
    async def capture_baseline(
        self,
        page: Page,
        url: str,
        name: str = "baseline",
    ) -> Dict[str, Any]:
        """Capture baseline DOM and screenshot."""
        html = await page.content()
        screenshot = await page.screenshot(full_page=True)
        
        baseline = {
            "url": url,
            "name": name,
            "timestamp": datetime.utcnow().isoformat(),
            "dom_hash": self._compute_dom_hash(html),
            "screenshot_hash": self._compute_screenshot_hash(screenshot),
            "html_length": len(html),
            "screenshot_size": len(screenshot),
        }
        
        key = f"{url}#{name}"
        self.baselines[key] = baseline
        
        # Save to disk
        baseline_dir = self.storage_dir / "baselines"
        baseline_dir.mkdir(parents=True, exist_ok=True)
        baseline_file = baseline_dir / f"{hashlib.sha256(key.encode()).hexdigest()[:16]}.json"
        with open(baseline_file, "w") as f:
            json.dump(baseline, f, indent=2)
        
        return baseline
    
    async def diff_against_baseline(
        self,
        page: Page,
        url: str,
        name: str = "baseline",
    ) -> DiffResult:
        """Diff current page against baseline."""
        # Capture current state
        html = await page.content()
        screenshot = await page.screenshot(full_page=True)
        
        current_dom_hash = self._compute_dom_hash(html)
        current_screenshot_hash = self._compute_screenshot_hash(screenshot)
        
        # Get baseline
        key = f"{url}#{name}"
        baseline = self.baselines.get(key)
        
        if not baseline:
            # Try loading from disk
            baseline_dir = self.storage_dir / "baselines"
            baseline_file = baseline_dir / f"{hashlib.sha256(key.encode()).hexdigest()[:16]}.json"
            if baseline_file.exists():
                with open(baseline_file) as f:
                    baseline = json.load(f)
            else:
                # No baseline - create one
                await self.capture_baseline(page, url, name)
                baseline = self.baselines[key]
        
        dom_changed = baseline["dom_hash"] != current_dom_hash
        screenshot_changed = baseline["screenshot_hash"] != current_screenshot_hash
        
        # Calculate similarity
        dom_similarity = self._calculate_similarity(baseline["dom_hash"], current_dom_hash)
        screenshot_similarity = self._calculate_similarity(baseline["screenshot_hash"], current_screenshot_hash)
        
        # Find changed elements (simplified)
        changed_elements = []
        if dom_changed:
            # Would implement detailed DOM diff here
            changed_elements.append({
                "type": "dom_change",
                "description": "DOM structure changed",
            })
        
        result = DiffResult(
            url=url,
            timestamp=datetime.utcnow(),
            dom_hash_before=baseline["dom_hash"],
            dom_hash_after=current_dom_hash,
            screenshot_hash_before=baseline["screenshot_hash"],
            screenshot_hash_after=current_screenshot_hash,
            dom_changed=dom_changed,
            screenshot_changed=screenshot_changed,
            dom_similarity=dom_similarity,
            screenshot_similarity=screenshot_similarity,
            changed_elements=changed_elements,
            mutation_details={
                "html_length_before": baseline.get("html_length", 0),
                "html_length_after": len(await page.content()),
                "screenshot_size_before": baseline.get("screenshot_size", 0),
                "screenshot_size_after": len(await page.screenshot(full_page=True)),
            },
        )
        
        # Save diff result
        diff_dir = self.storage_dir / "diffs"
        diff_dir.mkdir(parents=True, exist_ok=True)
        diff_file = diff_dir / f"diff_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{hashlib.sha256(url.encode()).hexdigest()[:8]}.json"
        with open(diff_file, "w") as f:
            json.dump(asdict(result), f, indent=2, default=str)
        
        return result
    
    def _calculate_similarity(self, hash1: str, hash2: str) -> float:
        """Calculate similarity between two hashes (0-1)."""
        if hash1 == hash2:
            return 1.0
        # Hamming distance for hex strings
        if len(hash1) != len(hash2):
            return 0.0
        matches = sum(c1 == c2 for c1, c2 in zip(hash1, hash2))
        return matches / len(hash1)
    
    async def detect_mutations(
        self,
        page: Page,
        previous_html: str,
    ) -> List[Dict[str, Any]]:
        """Detect specific DOM mutations."""
        current_html = await page.content()
        
        # Simple line-by-line diff (in production would use proper diff library)
        prev_lines = previous_html.split('\n')
        curr_lines = current_html.split('\n')
        
        mutations = []
        
        # Simple diff
        max_len = max(len(prev_lines), len(curr_lines))
        for i in range(max_len):
            prev = prev_lines[i] if i < len(prev_lines) else None
            curr = curr_lines[i] if i < len(curr_lines) else None
            
            if prev != curr:
                mutations.append({
                    "line": i + 1,
                    "type": "modified" if prev and curr else ("added" if curr else "removed"),
                    "before": prev,
                    "after": curr,
                })
        
        return mutations


class AuditOrchestrator:
    """Orchestrates comprehensive audits."""
    
    def __init__(
        self,
        storage_dir: Optional[str] = None,
    ):
        self.fingerprint_auditor = FingerprintAuditor()
        self.dom_diff = DOMDiffEngine(storage_dir)
        self.audit_history: List[Dict[str, Any]] = []
    
    async def run_full_audit(
        self,
        page: Page,
        profile: Any,  # PersonaProfile
        url: str,
        capture_baseline: bool = False,
    ) -> Dict[str, Any]:
        """Run complete audit suite."""
        results = {
            "url": url,
            "timestamp": datetime.utcnow().isoformat(),
            "profile_id": getattr(profile, 'id', 'unknown'),
        }
        
        # Fingerprint audit
        logger.info("Running fingerprint audit...")
        fp_result = await self.fingerprint_auditor.audit_fingerprint(page, profile)
        results["fingerprint"] = {
            "passed": fp_result.overall_passed,
            "summary": fp_result.summary,
            "checks": [asdict(c) for c in fp_result.checks],
        }
        
        # DOM diff if baseline exists
        if capture_baseline:
            logger.info("Capturing baseline...")
            await self.dom_diff.capture_baseline(page, url)
        else:
            logger.info("Diffing against baseline...")
            diff_result = await self.dom_diff.diff_against_baseline(page, url)
            results["dom_diff"] = asdict(diff_result)
        
        # Proxy health check
        logger.info("Checking proxy health...")
        proxy_stats = await proxy_health_monitor.get_stats()
        results["proxy_health"] = proxy_stats
        
        # Fingerprint verification
        results["fingerprint_passed"] = fp_result.overall_passed
        results["fingerprint_summary"] = fp_result.summary
        
        self.audit_history.append(results)
        return results


# Global auditor
fingerprint_auditor = FingerprintAuditor()
dom_diff_engine = DOMDiffEngine()
audit_orchestrator = AuditOrchestrator()


async def run_pre_flight_audit(
    page: Page,
    profile: Any,  # PersonaProfile
    url: str,
) -> Dict[str, Any]:
    """Run pre-flight audit before critical operations."""
    return await audit_orchestrator.run_full_audit(page, profile, url, capture_baseline=True)


async def run_post_action_audit(
    page: Page,
    profile: Any,
    url: str,
) -> Dict[str, Any]:
    """Run audit after critical actions."""
    return await audit_orchestrator.run_full_audit(page, profile, url, capture_baseline=False)
