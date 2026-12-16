"""Humanized Input & Biometric Pacing Engine for Camoucat/Camoufox.

Implements:
- Cubic Bezier curve mouse movement with micro-jitter
- Realistic typing with per-character timing and correction patterns
- Incremental scrolling with variable inertia
- Bounded action delays and idle micro-movements
"""

import asyncio
import logging
import math
import random
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from pathlib import Path

from playwright.async_api import Page, Locator, ElementHandle

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class HumanizerConfig:
    """Configuration for humanized interactions."""
    # Mouse movement
    bezier_control_points: int = 3
    max_deviation_px: float = 5.0
    min_move_duration_ms: int = 200
    max_move_duration_ms: int = 800
    speed_modulation: bool = True
    micro_jitter_hz: float = 15.0
    micro_jitter_amplitude_px: float = 1.0
    
    # Typing
    base_typing_delay_ms: int = 100
    typing_delay_std_ms: int = 30
    word_pause_min_ms: int = 150
    word_pause_max_ms: int = 400
    punctuation_pause_ms: int = 200
    correction_probability: float = 0.02
    correction_delay_ms: int = 150
    
    # Scrolling
    scroll_step_min_px: int = 100
    scroll_step_max_px: int = 400
    scroll_pause_min_ms: int = 100
    scroll_pause_max_ms: int = 300
    inertia_probability: float = 0.3
    
    # Delays
    min_action_delay_ms: int = 200
    max_action_delay_ms: int = 800
    idle_micro_movement_probability: float = 0.15
    idle_micro_movement_max_px: int = 10
    
    # Timeouts
    max_step_timeout_ms: int = 30000
    max_task_timeout_ms: int = 300000


# Default configuration
DEFAULT_HUMANIZER_CONFIG = HumanizerConfig()


class BezierCurve:
    """Cubic Bezier curve generator for smooth mouse movement."""
    
    @staticmethod
    def generate_path(
        start: Tuple[float, float],
        end: Tuple[float, float],
        control_points: int = 3,
        max_deviation: float = 5.0,
    ) -> List[Tuple[float, float]]:
        """Generate a smooth Bezier path from start to end."""
        x1, y1 = start
        x2, y2 = end
        
        # Calculate midpoint
        mx = (x1 + x2) / 2
        my = (y1 + y2) / 2
        
        # Add perpendicular deviation for natural curve
        dx = x2 - x1
        dy = y2 - y1
        dist = math.hypot(dx, dy)
        
        if dist == 0:
            return [start]
        
        # Perpendicular unit vector
        px = -dy / dist
        py = dx / dist
        
        points = [start]
        
        # Generate control points with slight randomness
        for i in range(1, control_points):
            t = i / control_points
            # Base position on line
            bx = x1 + dx * t
            by = y1 + dy * t
            # Add deviation (more in middle, less at ends)
            deviation = max_deviation * math.sin(math.pi * t) * random.uniform(-1, 1)
            bx += px * deviation
            by += py * deviation
            points.append((bx, by))
        
        points.append(end)
        return points
    
    @staticmethod
    def interpolate(points: List[Tuple[float, float]], steps: int) -> List[Tuple[float, float]]:
        """Interpolate points along Bezier curve using De Casteljau's algorithm."""
        if len(points) < 2:
            return points
        
        result = []
        for i in range(steps + 1):
            t = i / steps
            point = BezierCurve._de_casteljau(points, t)
            result.append(point)
        return result
    
    @staticmethod
    def _de_casteljau(points: List[Tuple[float, float]], t: float) -> Tuple[float, float]:
        """De Casteljau's algorithm for Bezier interpolation."""
        pts = points[:]
        n = len(pts) - 1
        for r in range(1, n + 1):
            for i in range(n - r + 1):
                x = (1 - t) * pts[i][0] + t * pts[i + 1][0]
                y = (1 - t) * pts[i][1] + t * pts[i + 1][1]
                pts[i] = (x, y)
        return pts[0]


@dataclass
class TypingPattern:
    """Typing timing pattern for a character."""
    char: str
    delay_ms: int
    is_correction: bool = False


class HumanizedInputEngine:
    """Human-like input engine with biometric pacing."""
    
    def __init__(self, page: Page, config: Optional[HumanizerConfig] = None):
        self.page = page
        self.config = config or DEFAULT_HUMANIZER_CONFIG
        self._last_position = (0, 0)
        self._last_action_time = time.time()
    
    async def move_mouse(
        self,
        target_x: float,
        target_y: float,
        steps: Optional[int] = None,
        duration_ms: Optional[int] = None,
    ) -> None:
        """Move mouse with smooth Bezier curve and micro-jitter."""
        # Get current position
        current_x, current_y = self._last_position
        
        # Calculate duration
        if duration_ms is None:
            distance = math.hypot(target_x - current_x, target_y - current_y)
            # Duration proportional to distance with bounds
            duration = self.config.min_move_duration_ms + int(
                (distance / 1000) * (self.config.max_move_duration_ms - self.config.min_move_duration_ms)
            )
        else:
            duration = duration_ms
        
        # Generate Bezier path
        control_points = self.config.bezier_control_points
        path_points = BezierCurve.generate_path(
            (current_x, current_y),
            (target_x, target_y),
            control_points=control_points,
            max_deviation=self.config.max_deviation_px,
        )
        
        # Interpolate along path
        num_steps = steps or max(10, duration // 16)  # ~60fps
        interpolated = BezierCurve.interpolate(path_points, num_steps)
        
        # Add micro-jitter and move
        start_time = time.time()
        for i, (x, y) in enumerate(interpolated):
            # Add micro-jitter
            jitter_x = random.uniform(-1, 1) * self.config.micro_jitter_amplitude_px
            jitter_y = random.uniform(-1, 1) * self.config.micro_jitter_amplitude_px
            
            # Apply speed modulation (slow at start/end, faster in middle)
            if self.config.speed_modulation and len(interpolated) > 2:
                progress = i / (len(interpolated) - 1)
                speed_factor = 4 * progress * (1 - progress)  # Smooth acceleration/deceleration
                speed_factor = 0.5 + speed_factor  # Range [0.5, 1.5]
            else:
                speed_factor = 1.0
            
            # Move
            await self.page.mouse.move(x + jitter_x, y + jitter_y)
            
            # Update position
            self._last_position = (x, y)
            
            # Timing
            elapsed = (time.time() - start_time) * 1000
            expected = (i / max(1, len(interpolated) - 1)) * duration / speed_factor
            sleep_time = (expected - elapsed) / 1000
            if sleep_time > 0:
                await asyncio.sleep(sleep_time)
        
        self._last_action_time = time.time()
    
    async def click(
        self,
        target_x: Optional[float] = None,
        target_y: Optional[float] = None,
        button: str = "left",
        click_count: int = 1,
        delay_ms: Optional[int] = None,
    ) -> None:
        """Click with human-like pre-move and delay."""
        if target_x is not None and target_y is not None:
            await self.move_mouse(target_x, target_y)
        
        # Pre-click delay
        if delay_ms is None:
            delay_ms = random.randint(50, 150)
        await asyncio.sleep(delay_ms / 1000)
        
        # Click
        for i in range(click_count):
            await self.page.mouse.click(
                self._last_position[0],
                self._last_position[1],
                button=button,
            )
            if click_count > 1 and i < click_count - 1:
                await asyncio.sleep(random.uniform(0.05, 0.15))
        
        self._last_action_time = time.time()
    
    async def type_text(
        self,
        text: str,
        locator: Optional[Locator] = None,
        clear_first: bool = True,
        submit: bool = False,
    ) -> None:
        """Type text with realistic human timing."""
        if locator:
            await self._focus_element(locator)
            if clear_first:
                await locator.clear()
        
        patterns = self._generate_typing_patterns(text)
        
        for pattern in patterns:
            if pattern.is_correction:
                # Simulate backspace correction
                await self.page.keyboard.press("Backspace")
                await asyncio.sleep(self.config.correction_delay_ms / 1000)
                await self.page.keyboard.type(pattern.char)
            else:
                await self.page.keyboard.type(pattern.char)
            
            await asyncio.sleep(pattern.delay_ms / 1000)
        
        if submit:
            await self.page.keyboard.press("Enter")
        
        self._last_action_time = time.time()
    
    def _generate_typing_patterns(self, text: str) -> List[TypingPattern]:
        """Generate realistic typing patterns with corrections."""
        patterns = []
        words = text.split(" ")
        
        for word_idx, word in enumerate(words):
            for char_idx, char in enumerate(word):
                # Base delay with normal distribution
                base_delay = self.config.base_typing_delay_ms
                std_dev = self.config.typing_delay_std_ms
                delay = max(20, int(random.gauss(base_delay, std_dev)))
                
                # Occasional correction
                if random.random() < self.config.correction_probability and char_idx > 0:
                    # Add correction pattern (type wrong char, backspace, correct)
                    wrong_char = chr(ord(char) + random.randint(-2, 2))
                    patterns.append(TypingPattern(wrong_char, delay, is_correction=True))
                    patterns.append(TypingPattern(char, delay))
                else:
                    patterns.append(TypingPattern(char, delay))
                
                # Extra delay at word boundaries
                if char_idx == len(word) - 1 and word_idx < len(words) - 1:
                    # Add space
                    patterns.append(TypingPattern(" ", random.randint(
                        self.config.word_pause_min_ms,
                        self.config.word_pause_max_ms
                    )))
            
            # Extra delay at punctuation
            if char in ".,!?;:":
                patterns[-1].delay_ms += self.config.punctuation_pause_ms
        
        return patterns
    
    async def _focus_element(self, locator: Locator) -> None:
        """Focus element with human-like approach."""
        box = await locator.bounding_box()
        if box:
            center_x = box["x"] + box["width"] / 2
            center_y = box["y"] + box["height"] / 2
            await self.move_mouse(center_x, center_y)
            await asyncio.sleep(random.uniform(0.05, 0.15))
    
    async def scroll(
        self,
        direction: str = "down",
        steps: int = 3,
        pixels_per_step: Optional[int] = None,
    ) -> None:
        """Scroll with incremental steps and variable pauses."""
        if pixels_per_step is None:
            pixels_per_step = random.randint(
                self.config.scroll_step_min_px,
                self.config.scroll_step_max_px
            )
        
        delta_y = pixels_per_step if direction == "down" else -pixels_per_step
        
        for i in range(steps):
            await self.page.mouse.wheel(0, delta_y)
            
            # Variable pause
            pause = random.randint(
                self.config.scroll_pause_min_ms,
                self.config.scroll_pause_max_ms
            )
            await asyncio.sleep(pause / 1000)
            
            # Occasional inertia scroll
            if self.config.inertia_probability > random.random():
                inertia = random.randint(-50, 50)
                await self.page.mouse.wheel(0, inertia)
                await asyncio.sleep(random.uniform(0.05, 0.15))
        
        self._last_action_time = time.time()
    
    async def hover(self, target_x: float, target_y: float, duration_ms: int = 1000) -> None:
        """Hover over position with micro-movements."""
        await self.move_mouse(target_x, target_y)
        
        end_time = time.time() + duration_ms / 1000
        while time.time() < end_time:
            # Tiny micro-movements
            jitter_x = random.uniform(-0.5, 0.5)
            jitter_y = random.uniform(-0.5, 0.5)
            await self.page.mouse.move(
                self._last_position[0] + jitter_x,
                self._last_position[1] + jitter_y,
            )
            await asyncio.sleep(random.uniform(0.05, 0.15))
        
        self._last_action_time = time.time()
    
    async def idle_micro_movement(self, probability: Optional[float] = None) -> None:
        """Perform idle micro-movement to appear more human."""
        prob = probability or self.config.idle_micro_movement_probability
        if random.random() < prob:
            max_px = self.config.idle_micro_movement_max_px
            dx = random.uniform(-max_px, max_px)
            dy = random.uniform(-max_px, max_px)
            await self.page.mouse.move(
                self._last_position[0] + dx,
                self._last_position[1] + dy,
            )
    
    async def bounded_delay(
        self,
        min_ms: Optional[int] = None,
        max_ms: Optional[int] = None,
    ) -> None:
        """Wait for a human-like bounded delay."""
        min_ms = min_ms or self.config.min_action_delay_ms
        max_ms = max_ms or self.config.max_action_delay_ms
        delay = random.randint(min_ms, max_ms)
        await asyncio.sleep(delay / 1000)
        self._last_action_time = time.time()


class PageStateClassifier:
    """Classifies page state to detect challenges, blocks, etc."""
    
    CHALLENGE_INDICATORS = [
        "captcha", "challenge", "verify you are human", "checking your browser",
        "ddos protection", "cloudflare", "access denied", "blocked",
        "rate limit", "too many requests", "unusual activity",
        "verify your identity", "security check", "automated access",
    ]
    
    LOGIN_INDICATORS = [
        "sign in", "log in", "login", "sign up", "register",
        "username", "password", "email", "forgot password",
        "two-factor", "2fa", "authenticator",
    ]
    
    RATE_LIMIT_INDICATORS = [
        "rate limit", "too many requests", "429", "quota exceeded",
        "throttled", "slow down", "try again later",
    ]
    
    EMPTY_INDICATORS = [
        "no results", "nothing found", "empty", "no data",
        "page not found", "404", "not found",
    ]
    
    @classmethod
    async def classify(cls, page: Page) -> Dict[str, Any]:
        """Classify page state."""
        try:
            url = page.url
            title = await page.title()
            content = await page.content()
            status = None
            
            # Get response status if available
            try:
                response = await page.reload()
                status = response.status
            except Exception:
                pass
            
            content_lower = content.lower()
            title_lower = title.lower()
            
            # Check for challenge
            is_challenge = any(indicator in content_lower or indicator in title_lower 
                             for indicator in cls.CHALLENGE_INDICATORS)
            
            # Check for login
            is_login = any(indicator in content_lower or indicator in title_lower 
                          for indicator in cls.LOGIN_INDICATORS)
            
            # Check for rate limit
            is_rate_limited = (
                status == 429 or
                any(indicator in content_lower or indicator in title_lower 
                    for indicator in cls.RATE_LIMIT_INDICATORS)
            )
            
            # Check for empty
            is_empty = any(indicator in content_lower or indicator in title_lower 
                          for indicator in cls.EMPTY_INDICATORS)
            
            # Determine state
            if is_challenge:
                state = "CHALLENGE_OR_CAPTCHA"
            elif is_rate_limited:
                state = "RATE_LIMITED_OR_BANNED"
            elif is_login:
                state = "AUTH_REQUIRED"
            elif is_empty:
                state = "EMPTY_OR_BROKEN"
            else:
                state = "OK"
            
            return {
                "state": state,
                "url": url,
                "title": title,
                "status": status,
                "is_challenge": is_challenge,
                "is_login": is_login,
                "is_rate_limited": is_rate_limited,
                "is_empty": is_empty,
                "content_length": len(content),
            }
        except Exception as e:
            logger.error(f"Page classification failed: {e}")
            return {
                "state": "ERROR",
                "error": str(e),
            }


class StealthKit:
    """Complete stealth toolkit combining all stealth components."""
    
    def __init__(
        self,
        page: Page,
        humanizer_config: Optional[HumanizerConfig] = None,
    ):
        self.page = page
        self.humanizer = HumanizedInputEngine(page, humanizer_config)
        self.classifier = PageStateClassifier()
    
    async def navigate_and_verify(
        self,
        url: str,
        wait_until: str = "networkidle",
        timeout_ms: int = 30000,
        expected_selectors: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Navigate and verify page state."""
        # Navigate
        response = await self.page.goto(url, wait_until=wait_until, timeout=timeout_ms)
        
        # Wait for expected selectors
        if expected_selectors:
            for selector in expected_selectors:
                try:
                    await self.page.wait_for_selector(selector, timeout=10000)
                except Exception:
                    logger.warning(f"Expected selector not found: {selector}")
        
        # Classify page state
        state = await PageStateClassifier.classify(self.page)
        
        return {
            "response_status": response.status if response else None,
            "page_state": state,
            "url": self.page.url,
        }
    
    async def search_and_extract(
        self,
        query: str,
        selectors: Dict[str, str],
        max_results: int = 10,
    ) -> List[Dict[str, Any]]:
        """Search and extract structured data."""
        # This would be implemented with specific search engine logic
        # For now, return placeholder
        return []
    
    async def interact_humanlike(
        self,
        actions: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Execute a series of human-like actions."""
        results = []
        
        for action in actions:
            action_type = action.get("type")
            
            try:
                if action_type == "click":
                    await self.humanizer.click(
                        target_x=action.get("x"),
                        target_y=action.get("y"),
                        button=action.get("button", "left"),
                        click_count=action.get("count", 1),
                    )
                elif action_type == "type":
                    await self.humanizer.type_text(
                        action.get("text", ""),
                        locator=action.get("locator"),
                        clear_first=action.get("clear", True),
                        submit=action.get("submit", False),
                    )
                elif action_type == "hover":
                    await self.humanizer.hover(
                        action.get("x", 0),
                        action.get("y", 0),
                        action.get("duration", 1000),
                    )
                elif action_type == "scroll":
                    await self.humanizer.scroll(
                        action.get("direction", "down"),
                        action.get("steps", 3),
                    )
                elif action_type == "wait":
                    await asyncio.sleep(action.get("duration_ms", 1000) / 1000)
                elif action_type == "delay":
                    await self.humanizer.bounded_delay()
                
                results.append({"action": action_type, "success": True})
            except Exception as e:
                logger.error(f"Action {action_type} failed: {e}")
                results.append({"action": action_type, "success": False, "error": str(e)})
        
        return results


# Global stealth kit factory
def create_stealth_kit(page: Page, config: Optional[HumanizerConfig] = None) -> StealthKit:
    """Create a stealth kit for a page."""
    return StealthKit(page, config)


# Quick helper functions for common patterns
async def human_click(page: Page, x: float, y: float, **kwargs) -> None:
    """Quick human-like click."""
    engine = HumanizedInputEngine(page)
    await engine.move_mouse(x, y)
    await engine.click(x, y)


async def human_type(page: Page, text: str, locator: Optional[Locator] = None, **kwargs) -> None:
    """Quick human-like typing."""
    engine = HumanizedInputEngine(page)
    await engine.type_text(text, locator)


async def human_scroll(page: Page, direction: str = "down", steps: int = 3) -> None:
    """Quick human-like scroll."""
    engine = HumanizedInputEngine(page)
    await engine.scroll(direction, steps)


async def human_hover(page: Page, x: float, y: float, duration_ms: int = 1000) -> None:
    """Quick human-like hover."""
    engine = HumanizedInputEngine(page)
    await engine.hover(x, y, duration_ms)


async def human_delay(page: Page, min_ms: int = 200, max_ms: int = 800) -> None:
    """Quick human-like delay."""
    engine = HumanizedInputEngine(page)
    await engine.bounded_delay()


# Configuration presets
STEALTH_PRESETS = {
    "strict": HumanizerConfig(
        bezier_control_points=5,
        max_deviation_px=10.0,
        min_move_duration_ms=300,
        max_move_duration_ms=1500,
        base_typing_delay_ms=120,
        typing_delay_std_ms=40,
        correction_probability=0.05,
    ),
    "balanced": DEFAULT_HUMANIZER_CONFIG,
    "fast": HumanizerConfig(
        bezier_control_points=2,
        max_deviation_px=2.0,
        min_move_duration_ms=100,
        max_move_duration_ms=400,
        base_typing_delay_ms=60,
        typing_delay_std_ms=15,
        correction_probability=0.01,
        min_action_delay_ms=50,
        max_action_delay_ms=200,
    ),
}
