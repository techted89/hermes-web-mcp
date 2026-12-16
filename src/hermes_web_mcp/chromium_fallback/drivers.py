"""Chromium Fallback Drivers for Chrome-only Targets.

Provides fallback to Chromium-based drivers when Firefox/Camoucat fails
or target explicitly requires Chrome-only APIs.
"""

import asyncio
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class ChromiumConfig:
    """Configuration for Chromium fallback."""
    headless: bool = True
    user_data_dir: Optional[str] = None
    proxy: Optional[Dict[str, Any]] = None
    args: List[str] = field(default_factory=lambda: [
        "--disable-blink-features=AutomationControlled",
        "--disable-dev-shm-usage",
        "--no-sandbox",
        "--disable-setuid-sandbox",
        "--disable-gpu",
        "--disable-web-security",
        "--disable-features=VizDisplayCompositor",
    ])
    stealth: bool = True
    user_agent: str = ""


class ChromiumFallback:
    """Chromium fallback using Patchright (stealth Playwright)."""
    
    def __init__(self, config: Optional[ChromiumConfig] = None):
        self.config = config or ChromiumConfig()
        self.playwright = None
        self.browser = None
        self.context = None
        self._playwright = None
    
    async def initialize(self) -> None:
        """Initialize Patchright browser."""
        try:
            import patchright.async_api as patchright
        except ImportError:
            raise RuntimeError(
                "Patchright not installed. Install with: pip install patchright"
            )
        
        self._playwright = await patchright.async_playwright().start()
        
        # Prepare args
        args = self.config.args.copy()
        if self.config.user_agent:
            args.append(f"--user-agent={self.config.user_agent}")
        
        # Launch persistent context for stealth
        self.context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=self.config.user_data_dir or tempfile.mkdtemp(prefix="chromium_fallback_"),
            headless=self.config.headless,
            args=args,
            proxy=self.config.proxy,
            viewport={"width": 1920, "height": 1080},
            user_agent=self.config.user_agent or None,
            locale="en-US",
            timezone_id="America/New_York",
            permissions=["geolocation", "notifications"],
            color_scheme="light",
            force_color_profile="srgb",
            # Stealth options
            channel="chromium" if self.config.stealth else None,
        )
        
        self.browser = self.context.browser
        
        # Apply stealth scripts
        if self.config.stealth:
            await self._apply_stealth()
    
    async def _apply_stealth(self):
        """Apply stealth scripts to context."""
        # Add stealth scripts to all pages
        await self.context.add_init_script("""
            // Hide webdriver flag
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            });
            
            // Mock chrome object
            window.chrome = {
                runtime: {},
                loadTimes: function() {},
                csi: function() {},
                app: {}
            };
            
            // Mock permissions
            const originalQuery = window.navigator.permissions.query;
            window.navigator.permissions.query = (parameters) => (
                parameters.name === 'notifications' ?
                    Promise.resolve({ state: Notification.permission }) :
                    originalQuery(parameters)
            );
            
            // Mock plugins
            Object.defineProperty(navigator, 'plugins', {
                get: () => [
                    { name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer' },
                    { name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai' },
                    { name: 'Native Client', filename: 'internal-nacl-plugin' }
                ]
            });
            
            // Mock languages
            Object.defineProperty(navigator, 'languages', {
                get: () => ['en-US', 'en']
            });
            
            // Mock platform
            Object.defineProperty(navigator, 'platform', {
                get: () => 'Win32'
            });
        """)
    
    async def new_page(self) -> Page:
        """Create a new page."""
        return await self.context.new_page()
    
    async def close(self):
        """Close browser."""
        if self.context:
            await self.context.close()
        if self._playwright:
            await self._playwright.stop()


class UndetectedChromedriverFallback:
    """Fallback using undetected-chromedriver (Selenium-based)."""
    
    def __init__(
        self,
        headless: bool = True,
        user_data_dir: Optional[str] = None,
        proxy: Optional[Dict] = None,
    ):
        self.headless = headless
        self.user_data_dir = user_data_dir or tempfile.mkdtemp(prefix="uc_fallback_")
        self.proxy = proxy
        self.driver = None
    
    async def initialize(self) -> None:
        """Initialize undetected-chromedriver."""
        try:
            import undetected_chromedriver as uc
        except ImportError:
            raise RuntimeError(
                "undetected_chromedriver not installed. Install with: pip install undetected-chromedriver"
            )
        
        options = uc.ChromeOptions()
        options.headless = self.headless
        options.user_data_dir = self.user_data_dir
        
        if self.proxy:
            options.add_argument(f"--proxy-server={self.proxy.get('http') or self.proxy.get('https')}")
        
        # Stealth options
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--no-sandbox")
        
        self.driver = uc.Chrome(options=options, version_main=120)
    
    def get_driver(self):
        """Get the Selenium driver."""
        if not self.driver:
            raise RuntimeError("Not initialized. Call initialize() first.")
        return self.driver
    
    async def close(self):
        if self.driver:
            self.driver.quit()


class NodriverFallback:
    """Fallback using nodriver (async Selenium alternative)."""
    
    def __init__(
        self,
        headless: bool = True,
        user_data_dir: Optional[str] = None,
        proxy: Optional[Dict] = None,
    ):
        self.headless = headless
        self.user_data_dir = user_data_dir or tempfile.mkdtemp(prefix="nodriver_")
        self.proxy = proxy
        self.browser = None
        self.tab = None
    
    async def initialize(self):
        """Initialize nodriver."""
        try:
            import nodriver as uc
        except ImportError:
            raise RuntimeError(
                "nodriver not installed. Install with: pip install nodriver"
            )
        
        self.browser = await uc.start(
            headless=self.headless,
            user_data_dir=self.user_data_dir,
            browser_args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--no-sandbox",
            ],
        )
    
    async def get(self, url: str) -> Any:
        """Navigate to URL."""
        self.tab = await self.browser.get(url)
        return self.tab
    
    async def close(self):
        if self.browser:
            await self.browser.stop()


class SeleniumBaseFallback:
    """Fallback using SeleniumBase (high-level Selenium wrapper)."""
    
    def __init__(
        self,
        browser: str = "chrome",
        headless: bool = True,
        user_data_dir: Optional[str] = None,
        proxy: Optional[Dict] = None,
    ):
        self.browser = browser
        self.headless = headless
        self.user_data_dir = user_data_dir or tempfile.mkdtemp(prefix="seleniumbase_")
        self.proxy = proxy
        self.driver = None
    
    def initialize(self):
        """Initialize SeleniumBase driver."""
        try:
            import seleniumbase
        except ImportError:
            raise RuntimeError(
                "SeleniumBase not installed. Install with: pip install seleniumbase"
            )
        
        from seleniumbase import Driver
        
        self.driver = Driver(
            browser=self.browser,
            headless=self.headless,
            user_data_dir=self.user_data_dir,
            proxy=self.proxy.get("http") if self.proxy else None,
            uc=True,  # Undetected mode
            headless2=self.headless,
            disable_gpu=True,
            no_sandbox=True,
        )
    
    def get_driver(self):
        if not self.driver:
            self.initialize()
        return self.driver
    
    def close(self):
        if self.driver:
            self.driver.quit()


class ChromiumFallbackManager:
    """Manages multiple Chromium fallback strategies."""
    
    def __init__(self):
        self.fallbacks: List[Any] = []
        self.current: Optional[Any] = None
    
    def add_fallback(self, fallback: Any, priority: int = 0):
        """Add a fallback driver with priority."""
        self.fallbacks.append((priority, fallback))
        self.fallbacks.sort(key=lambda x: x[0], reverse=True)
    
    async def get_working_driver(self) -> Any:
        """Get the first working fallback driver."""
        for priority, fallback in self.fallbacks:
            try:
                await fallback.initialize()
                # Test with a simple navigation
                if hasattr(fallback, 'get_page'):
                    page = await fallback.get_page()
                    await page.goto("about:blank", wait_until="load", timeout=10000)
                elif hasattr(fallback, 'get_driver'):
                    driver = fallback.get_driver()
                    driver.get("about:blank")
                elif hasattr(fallback, 'browser'):
                    tab = await fallback.browser.get("about:blank")
                
                self.current = fallback
                logger.info(f"Using fallback: {fallback.__class__.__name__}")
                return fallback
            except Exception as e:
                logger.warning(f"Fallback {fallback.__class__.__name__} failed: {e}")
                try:
                    await fallback.close()
                except:
                    pass
                continue
        
        raise RuntimeError("All fallback drivers failed")
    
    def get_current(self) -> Optional[Any]:
        return self.current
    
    async def close_all(self):
        for _, fallback in self.fallbacks:
            try:
                await fallback.close()
            except Exception:
                pass


def create_chromium_fallback(
    strategy: str = "patchright",
    **kwargs,
) -> Any:
    """Factory function to create chromium fallback."""
    strategies = {
        "patchright": ChromiumFallback,
        "undetected_chromedriver": UndetectedChromedriverFallback,
        "nodriver": NodriverFallback,
        "seleniumbase": SeleniumBaseFallback,
    }
    
    if strategy not in strategies:
        raise ValueError(f"Unknown strategy: {strategy}. Options: {list(strategies.keys())}")
    
    return strategies[strategy](**kwargs)


async def get_chromium_page(
    strategy: str = "patchright",
    **kwargs,
) -> Page:
    """Get a Chromium page using fallback strategy."""
    fallback = create_chromium_fallback(strategy, **kwargs)
    await fallback.initialize()
    
    if hasattr(fallback, 'get_page'):
        return await fallback.get_page()
    elif hasattr(fallback, 'get_driver'):
        driver = fallback.get_driver()
        # Would need to convert to Playwright page or use Selenium directly
        raise NotImplementedError("Selenium driver conversion not implemented")
    elif hasattr(fallback, 'browser'):
        return await fallback.browser.get("about:blank")
    
    raise ValueError("No page method available")


# Global fallback manager
fallback_manager = ChromiumFallbackManager()

# Register default fallbacks
fallback_manager.add_fallback(ChromiumFallback(), priority=3)  # Highest priority
fallback_manager.add_fallback(UndetectedChromedriverFallback(), priority=2)
fallback_manager.add_fallback(NodriverFallback(), priority=1)


async def get_chromium_fallback(**kwargs) -> Any:
    """Get a working Chromium fallback driver."""
    return await fallback_manager.get_working_driver()
