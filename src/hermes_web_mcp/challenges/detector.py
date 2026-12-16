"""Structured Challenge Detection & Fallback Routing System.

Detects challenge walls, CAPTCHAs, rate limits, login walls, and proxy bans
early and routes to appropriate fallback strategies.
"""

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Callable, Awaitable

from playwright.async_api import Page, Response

from ..stealth.humanizer import PageStateClassifier

logger = logging.getLogger(__name__)


class PageState(str, Enum):
    """Classification of page state after navigation."""
    OK = "OK"
    CHALLENGE_OR_CAPTCHA = "CHALLENGE_OR_CAPTCHA"
    RATE_LIMITED_OR_BANNED = "RATE_LIMITED_OR_BANNED"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    EMPTY_OR_BROKEN = "EMPTY_OR_BROKEN"
    UNKNOWN = "UNKNOWN"
    ERROR = "ERROR"


class FallbackAction(str, Enum):
    """Available fallback actions."""
    RETRY_SAME = "retry_same"
    RETRY_WITH_BACKOFF = "retry_with_backoff"
    ROTATE_PROXY = "rotate_proxy"
    ROTATE_PERSONA = "rotate_persona"
    PAUSE_FOR_HUMAN = "pause_for_human"
    ESCALATE = "escalate"
    ABORT = "abort"


@dataclass
class ChallengeDetectionResult:
    """Result of challenge detection."""
    state: PageState
    confidence: float
    url: str
    title: str
    status_code: Optional[int]
    indicators: List[str]
    details: Dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=datetime.utcnow)


@dataclass
class FallbackDecision:
    """Decision on how to handle a challenge."""
    action: FallbackAction
    reason: str
    retry_after_ms: Optional[int] = None
    max_retries: int = 3
    context: Dict[str, Any] = field(default_factory=dict)


class ChallengeDetector:
    """Advanced challenge detection with multiple detection strategies."""
    
    # Known challenge page patterns
    CHALLENGE_PATTERNS = {
        "cloudflare": [
            r"cloudflare",
            r"cf-ray",
            r"checking your browser",
            r"please wait",
            r"ddos protection",
            r"__cf_chl",
            r"cf_challenge",
        ],
        "recaptcha": [
            r"recaptcha",
            r"g-recaptcha",
            r"google.com/recaptcha",
            r"grecaptcha",
        ],
        "hcaptcha": [
            r"hcaptcha",
            r"h-captcha",
        ],
        "generic_captcha": [
            r"captcha",
            r"verify you are human",
            r"prove you're human",
            r"not a robot",
            r"human verification",
        ],
        "bot_detection": [
            r"automated access",
            r"bot detected",
            r"suspicious activity",
            r"unusual traffic",
            r"blocked",
            r"access denied",
        ],
    }
    
    # Login/Auth page patterns
    AUTH_PATTERNS = [
        r"sign\s*in",
        r"log\s*in",
        r"login",
        r"sign\s*up",
        r"register",
        r"username",
        r"password",
        r"email.*password",
        r"forgot.*password",
        r"two.?factor",
        r"2fa",
        r"authenticator",
        r"sso",
        r"single.sign.on",
    ]
    
    # Rate limit patterns
    RATE_LIMIT_PATTERNS = [
        r"rate\s*limit",
        r"too\s*many\s*requests",
        r"429",
        r"quota\s*exceeded",
        r"throttl",
        r"slow\s*down",
        r"try\s*again\s*later",
        r"request\s*limit",
        r"too\s*fast",
    ]
    
    # Empty/broken page patterns
    EMPTY_PATTERNS = [
        r"no\s*results",
        r"nothing\s*found",
        r"no\s*data",
        r"page\s*not\s*found",
        r"404",
        r"not\s*found",
        r"empty",
        r"no\s*content",
    ]
    
    # HTTP status codes indicating challenges
    CHALLENGE_STATUS_CODES = {403, 406, 429, 503, 509}
    
    def __init__(self):
        self.detection_history: List[ChallengeDetectionResult] = []
    
    async def detect(self, page: Page, response: Optional[Response] = None) -> ChallengeDetectionResult:
        """Comprehensive challenge detection."""
        url = page.url
        title = await page.title()
        content = await page.content()
        status = response.status if response else None
        
        # Run all detection strategies in parallel
        results = await asyncio.gather(
            self._detect_by_status(status),
            self._detect_by_content(content, title),
            self._detect_by_dom(page),
            self._detect_by_headers(response),
            self._detect_by_network(page),
            return_exceptions=True,
        )
        
        # Aggregate results
        state = PageState.OK
        confidence = 0.0
        indicators = []
        details = {}
        
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                logger.warning(f"Detection strategy {i} failed: {result}")
                continue
            
            if result:
                strategy_state, strategy_confidence, strategy_indicators, strategy_details = result
                if strategy_confidence > confidence:
                    state = strategy_state
                    confidence = strategy_confidence
                indicators.extend(strategy_indicators)
                details.update(strategy_details)
        
        return ChallengeDetectionResult(
            state=state,
            confidence=confidence,
            url=url,
            title=title,
            status_code=status,
            indicators=indicators,
            details=details,
        )
    
    async def _detect_by_status(self, status: Optional[int]) -> tuple:
        """Detect based on HTTP status code."""
        if status is None:
            return (PageState.UNKNOWN, 0.0, [], {})
        
        if status in self.CHALLENGE_STATUS_CODES:
            if status == 429:
                return (PageState.RATE_LIMITED_OR_BANNED, 0.95, ["HTTP 429"], {"status": status})
            elif status == 403:
                return (PageState.CHALLENGE_OR_CAPTCHA, 0.8, ["HTTP 403"], {"status": status})
            elif status in (503, 509):
                return (PageState.RATE_LIMITED_OR_BANNED, 0.85, [f"HTTP {status}"], {"status": status})
        
        return (PageState.OK, 0.0, [], {})
    
    async def _detect_by_content(self, content: str, title: str) -> tuple:
        """Detect based on page content and title."""
        content_lower = content.lower()
        title_lower = title.lower()
        
        # Check for challenge
        challenge_indicators = []
        for category, patterns in self.CHALLENGE_PATTERNS.items():
            for pattern in patterns:
                if re.search(pattern, content_lower) or re.search(pattern, title_lower):
                    challenge_indicators.append(f"{category}:{pattern}")
        
        if challenge_indicators:
            return (PageState.CHALLENGE_OR_CAPTCHA, 0.9, challenge_indicators, {"indicators": challenge_indicators})
        
        # Check for auth
        auth_indicators = []
        for pattern in self.AUTH_PATTERNS:
            if re.search(pattern, content_lower) or re.search(pattern, title_lower):
                auth_indicators.append(pattern)
        
        if auth_indicators:
            return (PageState.AUTH_REQUIRED, 0.8, auth_indicators, {"auth_indicators": auth_indicators})
        
        # Check for rate limit
        rate_limit_indicators = []
        for pattern in self.RATE_LIMIT_PATTERNS:
            if re.search(pattern, content_lower) or re.search(pattern, title_lower):
                rate_limit_indicators.append(pattern)
        
        if rate_limit_indicators:
            return (PageState.RATE_LIMITED_OR_BANNED, 0.9, rate_limit_indicators, {"rate_limit_indicators": rate_limit_indicators})
        
        # Check for empty
        empty_indicators = []
        for pattern in self.EMPTY_PATTERNS:
            if re.search(pattern, content_lower) or re.search(pattern, title_lower):
                empty_indicators.append(pattern)
        
        if empty_indicators:
            return (PageState.EMPTY_OR_BROKEN, 0.7, empty_indicators, {"empty_indicators": empty_indicators})
        
        return (PageState.OK, 0.0, [], {})
    
    async def _detect_by_dom(self, page: Page) -> tuple:
        """Detect challenges by examining DOM structure."""
        try:
            # Check for common challenge elements
            challenge_selectors = [
                "[data-cf-challenge]",
                ".cf-challenge",
                "#challenge-form",
                ".g-recaptcha",
                ".h-captcha",
                "[id*='captcha']",
                "[class*='captcha']",
                "[name*='captcha']",
                "iframe[src*='recaptcha']",
                "iframe[src*='hcaptcha']",
                "iframe[src*='cloudflare']",
            ]
            
            for selector in challenge_selectors:
                element = await page.query_selector(selector)
                if element:
                    return (PageState.CHALLENGE_OR_CAPTCHA, 0.95, [f"DOM:{selector}"], {"selector": selector})
            
            # Check for auth forms
            auth_selectors = [
                "form[action*='login']",
                "form[action*='signin']",
                "input[name='username']",
                "input[name='password']",
                "input[type='password']",
                "button[type='submit']:has-text('Login')",
                "button[type='submit']:has-text('Sign in')",
            ]
            
            for selector in auth_selectors:
                element = await page.query_selector(selector)
                if element:
                    return (PageState.AUTH_REQUIRED, 0.8, [f"DOM:{selector}"], {"selector": selector})
            
        except Exception:
            pass
        
        return (PageState.OK, 0.0, [], {})
    
    async def _detect_by_headers(self, response: Optional[Response]) -> tuple:
        """Detect challenges by response headers."""
        if not response:
            return (PageState.OK, 0.0, [], {})
        
        headers = response.headers
        indicators = []
        
        # Cloudflare headers
        if "cf-ray" in headers:
            indicators.append("cf-ray")
        if "server" in headers and "cloudflare" in headers["server"].lower():
            indicators.append("server:cloudflare")
        
        # Rate limit headers
        rate_limit_headers = [
            "x-rate-limit-limit",
            "x-rate-limit-remaining",
            "x-rate-limit-reset",
            "retry-after",
        ]
        
        for header in rate_limit_headers:
            if header in headers:
                indicators.append(f"header:{header}")
        
        if indicators:
            return (PageState.RATE_LIMITED_OR_BANNED, 0.9, indicators, {"headers": indicators})
        
        return (PageState.OK, 0.0, [], {})
    
    async def _detect_by_network(self, page: Page) -> tuple:
        """Detect challenges by analyzing network requests."""
        try:
            # This would require access to network logs
            # For now, return OK
            pass
        except Exception:
            pass
        return (PageState.OK, 0.0, [], {})


class FallbackRouter:
    """Routes challenges to appropriate fallback strategies."""
    
    def __init__(self, detector: Optional[ChallengeDetector] = None):
        self.detector = detector or ChallengeDetector()
        self.max_retries = 3
        self.base_backoff_ms = 1000
        self.max_backoff_ms = 60000
    
    def decide(self, detection: ChallengeDetectionResult, attempt: int = 0) -> FallbackDecision:
        """Decide fallback action based on detection result."""
        state = detection.state
        confidence = detection.confidence
        
        if state == PageState.OK:
            return FallbackDecision(
                action=FallbackAction.RETRY_SAME,
                reason="Page state OK, no action needed",
            )
        
        # Max retries exceeded
        if attempt >= self.max_retries:
            return FallbackDecision(
                action=FallbackAction.ESCALATE,
                reason=f"Max retries ({self.max_retries}) exceeded for {state.value}",
            )
        
        if state == PageState.CHALLENGE_OR_CAPTCHA:
            # Don't auto-bypass CAPTCHAs - pause for human or escalate
            return FallbackDecision(
                action=FallbackAction.PAUSE_FOR_HUMAN,
                reason=f"Challenge/CAPTCHA detected with confidence {confidence:.2f}",
                max_retries=self.max_retries,
                context={"challenge_indicators": detection.indicators},
            )
        
        elif state == PageState.RATE_LIMITED_OR_BANNED:
            # Rotate proxy and retry with backoff
            backoff = min(
                self.base_backoff_ms * (2 ** attempt),
                60000  # max 60s
            )
            
            return FallbackDecision(
                action=FallbackAction.ROTATE_PROXY,
                reason=f"Rate limit/ban detected (confidence: {confidence:.2f})",
                retry_after_ms=backoff,
                max_retries=self.max_retries,
                context={"rate_limit_indicators": detection.indicators},
            )
        
        elif state == PageState.AUTH_REQUIRED:
            # Rotate persona with valid credentials
            return FallbackDecision(
                action=FallbackAction.ROTATE_PERSONA,
                reason=f"Authentication required (confidence: {confidence:.2f})",
                max_retries=self.max_retries,
                context={"auth_indicators": detection.indicators},
            )
        
        elif state == PageState.EMPTY_OR_BROKEN:
            # Might be temporary - retry with backoff
            backoff = min(
                self.base_backoff_ms * (2 ** attempt),
                30000
            )
            
            return FallbackDecision(
                action=FallbackAction.RETRY_WITH_BACKOFF,
                reason=f"Empty/broken page (confidence: {confidence:.2f})",
                retry_after_ms=backoff,
                max_retries=self.max_retries,
                context={"empty_indicators": detection.indicators},
            )
        
        else:
            # Unknown state - try retry with backoff
            backoff = min(
                self.base_backoff_ms * (2 ** attempt),
                10000
            )
            
            return FallbackDecision(
                action=FallbackAction.RETRY_WITH_BACKOFF,
                reason=f"Unknown page state (confidence: {confidence:.2f})",
                retry_after_ms=backoff,
                max_retries=self.max_retries,
            )
    
    async def execute_fallback(
        self,
        decision: FallbackDecision,
        context: Dict[str, Any],
    ) -> bool:
        """Execute the fallback action."""
        action = decision.action
        
        try:
            if action == FallbackAction.RETRY_SAME:
                return True
            
            elif action == FallbackAction.RETRY_WITH_BACKOFF:
                wait_ms = decision.retry_after_ms or 1000
                await asyncio.sleep(decision.retry_after_ms / 1000)
                return True
            
            elif action == FallbackAction.ROTATE_PROXY:
                # Would integrate with proxy manager
                logger.info("Rotating proxy...")
                await asyncio.sleep(decision.retry_after_ms / 1000)
                return True
            
            elif action == FallbackAction.ROTATE_PERSONA:
                # Would integrate with persona manager
                logger.info("Rotating persona...")
                await asyncio.sleep(2)
                return True
            
            elif action == FallbackAction.PAUSE_FOR_HUMAN:
                logger.warning("PAUSED FOR HUMAN INTERVENTION - Challenge/CAPTCHA detected")
                # In production, this would signal to human operator
                return False
            
            elif action == FallbackAction.ESCALATE:
                logger.error("ESCALATED - Max retries exceeded")
                return False
            
            elif action == FallbackAction.ABORT:
                logger.error("ABORTING - Unrecoverable state")
                return False
            
            return False
            
        except Exception as e:
            logger.error(f"Fallback execution failed: {e}")
            return False


class ChallengeHandler:
    """Complete challenge handling workflow."""
    
    def __init__(
        self,
        detector: Optional[ChallengeDetector] = None,
        router: Optional[FallbackRouter] = None,
    ):
        self.detector = detector or ChallengeDetector()
        self.router = router or FallbackRouter(detector)
        self.detection_history: List[ChallengeDetectionResult] = []
    
    async def handle_navigation(
        self,
        page: Page,
        navigate_fn: Callable[[], Awaitable[Optional[Response]]],
        max_attempts: int = 3,
    ) -> Dict[str, Any]:
        """Handle navigation with challenge detection and fallback."""
        
        for attempt in range(max_attempts):
            try:
                # Navigate
                response = await navigate_fn()
                
                # Detect challenges
                detection = await self.detector.detect(page, response)
                self.detection_history.append(detection)
                
                # Check state
                if detection.state == PageState.OK:
                    return {
                        "success": True,
                        "state": detection.state.value,
                        "attempts": attempt + 1,
                    }
                
                # Decide fallback
                decision = self.router.decide(detection, attempt)
                
                # Execute fallback
                success = await self.router.execute_fallback(decision, {
                    "page": page,
                    "detection": detection,
                    "attempt": attempt,
                })
                
                if not success:
                    return {
                        "success": False,
                        "state": detection.state.value,
                        "reason": "Fallback failed",
                        "attempts": attempt + 1,
                    }
                
                # Continue to next attempt
                
            except Exception as e:
                logger.error(f"Navigation attempt {attempt + 1} failed: {e}")
                if attempt == max_attempts - 1:
                    return {
                        "success": False,
                        "state": "ERROR",
                        "error": str(e),
                        "attempts": attempt + 1,
                    }
        
        return {
            "success": False,
            "state": "MAX_ATTEMPTS_EXCEEDED",
            "attempts": max_attempts,
        }


# Global instances
challenge_detector = ChallengeDetector()
fallback_router = FallbackRouter(challenge_detector)
challenge_handler = ChallengeHandler(challenge_detector, fallback_router)


async def navigate_with_challenge_handling(
    page: Page,
    url: str,
    max_attempts: int = 3,
    wait_until: str = "networkidle",
    timeout_ms: int = 30000,
) -> Dict[str, Any]:
    """Navigate with full challenge handling."""
    
    async def navigate():
        return await page.goto(url, wait_until=wait_until, timeout=timeout_ms)
    
    return await challenge_handler.handle_navigation(
        page,
        navigate,
        max_attempts,
    )
