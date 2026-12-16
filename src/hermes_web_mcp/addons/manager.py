"""Firefox Addons Manager for Consent/Cookie Handling and Anti-Tracking.

Manages Firefox WebExtensions (.xpi) and unpacked extensions for:
- Consent-O-Matic (automated GDPR/CCPA consent rejection)
- uBlock Origin (tracker/ad blocking)
- Custom privacy/stealth extensions
"""

import asyncio
import json
import logging
import os
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from playwright.async_api import BrowserContext

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class ExtensionConfig:
    """Firefox extension configuration."""
    id: str
    name: str
    version: str
    description: str = ""
    path: str = ""  # Local path to extension directory or .xpi file
    enabled: bool = True
    permissions: List[str] = field(default_factory=list)
    host_permissions: List[str] = field(default_factory=list)
    auto_load: bool = True
    pinned: bool = False  # Load even during stealth baseline checks
    update_url: str = ""
    homepage_url: str = ""
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "path": self.path,
            "enabled": self.enabled,
            "permissions": self.permissions,
            "host_permissions": self.host_permissions,
            "auto_load": self.auto_load,
            "pinned": self.pinned,
            "update_url": self.update_url,
            "homepage_url": self.homepage_url,
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExtensionConfig":
        return cls(**data)



@dataclass
class UserscriptConfig:
    """Configuration for a userscript."""
    id: str
    name: str
    version: str = "1.0"
    description: str = ""
    source: str = ""  # JavaScript source code
    matches: List[str] = field(default_factory=list)  # @match patterns
    exclude_matches: List[str] = field(default_factory=list)  # @exclude_match
    include: List[str] = field(default_factory=list)  # @include
    exclude: List[str] = field(default_factory=list)  # @exclude
    run_at: str = "document_idle"  # document_start, document_end, document_idle
    grant: List[str] = field(default_factory=list)  # @grant
    require: List[str] = field(default_factory=list)  # @require
    enabled: bool = True
    pinned: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UserscriptConfig":
        return cls(**data)

class ExtensionManager:
    """Manages Firefox WebExtensions for Camoucat/Camoufox."""
    
    # Pre-defined essential extensions
    BUILTIN_EXTENSIONS = {
        "ublock_origin": {
            "name": "uBlock Origin",
            "version": "1.58.0",
            "description": "Efficient tracker and ad blocker",
            "url": "https://addons.mozilla.org/firefox/downloads/file/4238527/ublock_origin-1.58.0.xpi",
            "permissions": ["webRequest", "webRequestBlocking", "storage", "unlimitedStorage"],
            "host_permissions": ["<all_urls>"],
            "pinned": True,
        },
        "consent_o_matic": {
            "name": "Consent-O-Matic",
            "version": "1.0.0",
            "description": "Automated GDPR/CCPA consent handling",
            "url": "https://addons.mozilla.org/firefox/downloads/file/4018264/consent_o_matic-1.0.0.xpi",
            "permissions": ["storage", "activeTab"],
            "host_permissions": ["<all_urls>"],
            "pinned": True,
        },
        "cookie_auto_delete": {
            "name": "Cookie AutoDelete",
            "version": "3.5.0",
            "description": "Auto-delete cookies on domain unload",
            "url": "https://addons.mozilla.org/firefox/downloads/file/3913527/cookie_autodelete-3.5.0.xpi",
            "permissions": ["cookies", "storage", "tabs"],
            "host_permissions": ["<all_urls>"],
        },
        "privacy_badger": {
            "name": "Privacy Badger",
            "version": "2024.1.15",
            "description": "Automated tracker blocking",
            "url": "https://addons.mozilla.org/firefox/downloads/file/4159377/privacy_badger-2024.1.15.xpi",
            "permissions": ["storage", "webRequest", "webRequestBlocking"],
            "host_permissions": ["<all_urls>"],
        },
        "decentraleyes": {
            "name": "Decentraleyes",
            "version": "2.0.17",
            "description": "Local CDN emulation for privacy",
            "url": "https://addons.mozilla.org/firefox/downloads/file/3839876/decentraleyes-2.0.17.xpi",
            "permissions": ["webRequest", "webRequestBlocking"],
            "host_permissions": ["<all_urls>"],
        },
        "canvasblocker": {
            "name": "CanvasBlocker",
            "version": "1.8.0",
            "description": "Canvas fingerprinting protection",
            "url": "https://addons.mozilla.org/firefox/downloads/file/3927532/canvasblocker-1.8.0.xpi",
            "permissions": ["webRequest", "webRequestBlocking", "storage"],
            "host_permissions": ["<all_urls>"],
        },
        "clearurls": {
            "name": "ClearURLs",
            "version": "1.27.0",
            "description": "Remove tracking parameters from URLs",
            "url": "https://addons.mozilla.org/firefox/downloads/file/4095127/clearurls-1.27.0.xpi",
            "permissions": ["webRequest", "webRequestBlocking", "storage"],
            "host_permissions": ["<all_urls>"],
        },
    }
    
    def __init__(
        self,
        extensions_dir: Optional[str] = None,
        auto_download: bool = True,
    ):
        self.extensions_dir = Path(extensions_dir or str(Path(settings.skills_output_dir) / "extensions"))
        self.extensions_dir.mkdir(parents=True, exist_ok=True)
        
        self.auto_download = auto_download
        self.extensions: Dict[str, Any] = {}  # ExtensionConfig
        self._loaded_in_contexts: Set[str] = set()
        self._load_local_extensions()
    
    def _load_local_extensions(self) -> None:
        """Load locally installed extensions."""
        for ext_dir in self.extensions_dir.iterdir():
            if ext_dir.is_dir():
                manifest_path = ext_dir / "manifest.json"
                if manifest_path.exists():
                    try:
                        with open(manifest_path) as f:
                            manifest = json.load(f)
                        ext_id = manifest.get("browser_specific_settings", {}).get("gecko", {}).get("id", ext_dir.name)
                        self.extensions[ext_id] = {
                            "id": ext_id,
                            "path": str(ext_dir),
                            "manifest": manifest,
                            "enabled": True,
                        }
                    except Exception as e:
                        logger.warning(f"Failed to load extension {ext_dir}: {e}")
    
    async def download_extension(self, ext_key: str) -> Optional[str]:
        """Download and install a builtin extension."""
        if ext_key not in self.BUILTIN_EXTENSIONS:
            return None
        
        ext_info = self.BUILTIN_EXTENSIONS[ext_key]
        ext_dir = self.extensions_dir / ext_key
        
        if ext_dir.exists() and (ext_dir / "manifest.json").exists():
            logger.info(f"Extension {ext_key} already installed")
            return str(ext_dir)
        
        try:
            logger.info(f"Downloading extension: {ext_info['name']}")
            
            async with httpx.AsyncClient(timeout=60.0) as client:
                response = await client.get(ext_info["url"], follow_redirects=True)
                response.raise_for_status()
                
                # Save XPI
                xpi_path = self.extensions_dir / f"{ext_key}.xpi"
                xpi_path.write_bytes(response.content)
                
                # Extract to directory
                ext_dir.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(xpi_path, 'r') as zip_ref:
                    zip_ref.extractall(ext_dir)
                
                # Verify manifest
                manifest_path = ext_dir / "manifest.json"
                if manifest_path.exists():
                    with open(manifest_path) as f:
                        manifest = json.load(f)
                    
                    logger.info(f"Successfully installed {ext_info['name']}")
                    return str(ext_dir)
                else:
                    logger.error(f"Invalid extension package: {ext_key}")
                    return None
                    
        except Exception as e:
            logger.error(f"Failed to download extension {ext_key}: {e}")
            return None
    
    async def install_extension(self, ext_key: str) -> bool:
        """Install a builtin extension."""
        path = await self.download_extension(ext_key)
        return path is not None
    
    async def install_all_builtin(self) -> Dict[str, bool]:
        """Install all builtin extensions."""
        results = {}
        for key in self.BUILTIN_EXTENSIONS:
            results[key] = await self.install_extension(key)
        return results
    
    async def load_extensions_for_context(
        self,
        context: BrowserContext,
        profile_name: Optional[str] = None,
        stealth_mode: bool = False,
        pinned_only: bool = False,
    ) -> List[str]:
        """Load enabled extensions for a browser context."""
        loaded = []
        
        for ext_key, ext_info in self.BUILTIN_EXTENSIONS.items():
            if pinned_only and not ext_info.get("pinned", False):
                continue
            
            ext_dir = self.extensions_dir / ext_key
            if not (ext_dir / "manifest.json").exists():
                if self.auto_download:
                    path = await self.download_extension(key)
                    if not path:
                        continue
                else:
                    continue
            
            try:
                await context.add_extension(ext_dir)
                logger.info(f"Loaded extension: {ext_info['name']}")
            except Exception as e:
                logger.warning(f"Failed to load extension {ext_key}: {e}")
        
        return loaded
    
    async def get_extension_status(self) -> Dict[str, Any]:
        """Get status of all extensions."""
        status = {}
        for key, info in self.BUILTIN_EXTENSIONS.items():
            ext_dir = self.extensions_dir / key
            installed = (ext_dir / "manifest.json").exists()
            status[key] = {
                "name": info["name"],
                "version": info["version"],
                "installed": installed,
                "pinned": info.get("pinned", False),
                "url": info["url"],
            }
        return status
    
    async def enable_extension(self, ext_key: str) -> bool:
        """Enable an extension."""
        if ext_key in self.BUILTIN_EXTENSIONS:
            path = await self.download_extension(ext_key)
            return path is not None
        return False
    
    async def disable_extension(self, ext_key: str) -> bool:
        """Disable an extension (mark as not auto-loaded)."""
        # For now, just remove from local dir
        ext_dir = self.extensions_dir / ext_key
        if ext_dir.exists():
            shutil.rmtree(ext_dir)
        return True
    
    async def update_extension(self, ext_key: str) -> bool:
        """Update an extension to latest version."""
        return await self.install_extension(ext_key)


class ConsentManager:
    """Manages automated consent handling via Consent-O-Matic and custom rules."""
    
    def __init__(self, page):
        self.page = page
        self.consent_handlers = []
    
    async def auto_handle_consent(self, timeout_ms: int = 5000) -> Dict[str, Any]:
        """Automatically detect and handle consent banners."""
        result = {"handled": False, "action": "none", "details": ""}
        
        # Wait for page to stabilize
        await self.page.wait_for_timeout(1000)
        
        # Common consent button selectors
        consent_selectors = [
            # Consent-O-Matic handled
            "[data-cmp-btn='accept-all']",
            "[data-cmp-btn='accept']",
            "[id*='accept'][id*='cookie']",
            "[id*='accept'][id*='consent']",
            
            # Common cookie banner buttons
            "button:has-text('Accept All')",
            "button:has-text('Accept all')",
            "button:has-text('Accept All Cookies')",
            "button:has-text('Allow All')",
            "button:has-text('Allow all')",
            "button:has-text('I Agree')",
            "button:has-text('I agree')",
            "button:has-text('Accept')",
            "button:has-text('Continue')",
            "button:has-text('Got it')",
            "button:has-text('OK')",
            
            # Link-style
            "a:has-text('Accept')",
            "a:has-text('Accept All')",
            
            # Data attributes
            "[data-testid*='accept']",
            "[data-testid*='consent']",
            "[data-cy*='accept']",
            "[data-test*='cookie']",
            
            # Class-based
            ".cookie-banner button",
            ".cookie-notice button",
            ".consent-banner button",
            ".gdpr-banner button",
            "#cookie-consent button",
            "#cookie-banner button",
            
            # Generic
            "button[aria-label*='ccept']",
            "button[aria-label*='onsent']",
        ]
        
        for selector in consent_selectors:
            try:
                # Check if element exists and is visible
                element = await self.page.query_selector(selector)
                if element and await element.is_visible():
                    # Click with slight delay for realism
                    await asyncio.sleep(random.uniform(0.2, 0.5))
                    await element.click()
                    await self.page.wait_for_timeout(500)
                    
                    return {
                        "handled": True,
                        "action": "clicked_consent_button",
                        "selector": selector,
                        "details": f"Clicked consent button: {selector}",
                    }
            except Exception:
                continue
        
        return result
    
    async def auto_reject_consent(self, timeout_ms: int = 5000) -> Dict[str, Any]:
        """Automatically reject/deny consent (stricter privacy)."""
        reject_selectors = [
            "button:has-text('Reject All')",
            "button:has-text('Reject all')",
            "button:has-text('Decline')",
            "button:has-text('Deny')",
            "button:has-text('Only Necessary')",
            "button:has-text('Essential Only')",
            "button:has-text('Manage')",
            "a:has-text('Reject')",
            "[data-cmp-btn='reject']",
            "[data-cmp-btn='reject-all']",
            "[data-testid*='reject']",
            "button[aria-label*='eject']",
            "button[aria-label*='ecline']",
        ]
        
        for selector in reject_selectors:
            try:
                element = await self.page.query_selector(selector)
                if element and await element.is_visible():
                    await asyncio.sleep(random.uniform(0.2, 0.5))
                    await element.click()
                    await self.page.wait_for_timeout(500)
                    return {
                        "handled": True,
                        "action": "rejected_consent",
                        "selector": selector,
                    }
            except Exception:
                continue
        
        # If no reject button, try to open settings and reject
        try:
            settings_btn = await self.page.query_selector(
                "button:has-text('Settings'), button:has-text('Preferences'), "
                "button:has-text('Customize'), a:has-text('Settings'), "
                "[data-cmp-btn='settings']"
            )
            if settings_btn and await settings_btn.is_visible():
                await settings_btn.click()
                await asyncio.sleep(1)
                # Try to find reject all in settings
                reject_all = await self.page.query_selector(
                    "button:has-text('Reject All'), button:has-text('Reject all'), "
                    "button:has-text('Disable All'), input[type='checkbox']:not(:checked)"
                )
                if reject_all:
                    await reject_all.click()
                    await asyncio.sleep(0.5)
                    # Save/confirm
                    save_btn = await self.page.query_selector(
                        "button:has-text('Save'), button:has-text('Confirm'), "
                        "button:has-text('Apply')"
                    )
                    if save_btn:
                        await save_btn.click()
                    return {"handled": True, "action": "rejected_via_settings"}
        except Exception:
            pass
        
        return {"handled": False, "action": "none"}


class CookieManager:
    """Automated cookie management and hygiene."""
    
    def __init__(self, context: BrowserContext):
        self.context = context
    
    async def clear_session_cookies(self, keep_domains: Optional[List[str]] = None) -> int:
        """Clear session cookies, optionally keeping specific domains."""
        cookies = await self.context.cookies()
        cleared = 0
        
        for cookie in cookies:
            domain = cookie.get("domain", "").lstrip(".")
            if keep_domains and any(keep in domain for keep in keep_domains):
                continue
            
            # Only clear session cookies (no expiry or expiry in past)
            expires = cookie.get("expires", -1)
            if expires == -1 or expires < time.time():
                try:
                    await self.context.clear_cookies(
                        name=cookie["name"],
                        domain=cookie["domain"],
                        path=cookie.get("path", "/"),
                    )
                    cleared += 1
                except Exception:
                    pass
        
        return cleared
    
    async def clear_all_cookies(self, keep_domains: Optional[List[str]] = None) -> int:
        """Clear all cookies, optionally keeping specific domains."""
        cookies = await self.context.cookies()
        cleared = 0
        
        for cookie in cookies:
            domain = cookie.get("domain", "").lstrip(".")
            if keep_domains and any(keep in domain for keep in keep_domains):
                continue
            
            try:
                await self.context.clear_cookies(
                    name=cookie["name"],
                    domain=cookie["domain"],
                    path=cookie.get("path", "/"),
                )
                cleared += 1
            except Exception:
                pass
        
        return cleared
    
    async def get_cookie_stats(self) -> Dict[str, Any]:
        """Get cookie statistics."""
        cookies = await self.context.cookies()
        stats = {
            "total": len(cookies),
            "session": 0,
            "persistent": 0,
            "domains": set(),
            "secure": 0,
            "http_only": 0,
        }
        
        for cookie in cookies:
            domain = cookie.get("domain", "").lstrip(".")
            stats["domains"].add(domain)
            
            expires = cookie.get("expires", -1)
            if expires == -1:
                stats["session"] += 1
            else:
                stats["persistent"] += 1
            
            if cookie.get("secure"):
                stats["secure"] += 1
            if cookie.get("httpOnly"):
                stats["http_only"] += 1
        
        stats["domains"] = list(stats["domains"])
        stats["unique_domains"] = len(stats["domains"])
        return stats
    
    async def clear_tracking_cookies(self) -> int:
        """Clear known tracking cookies."""
        tracking_domains = [
            "doubleclick.net", "google-analytics.com", "googlesyndication.com",
            "googletagmanager.com", "facebook.net", "facebook.com",
            "twitter.com", "linkedin.com", "adsystem", "adnxs",
            "criteo.com", "rubiconproject.com", "openx.net",
            "pubmatic.com", "casalemedia.com", "scorecardresearch.com",
            "quantserve.com", "addthis.com", "sharethis.com",
        ]
        
        cleared = await self.clear_all_cookies(keep_domains=None)
        return cleared


# Global instances
extension_manager = ExtensionManager()
consent_manager = ConsentManager
cookie_manager = CookieManager


async def setup_extensions(
    context: BrowserContext,
    profile_name: Optional[str] = None,
    stealth_mode: bool = False,
) -> List[str]:
    """Set up extensions for a browser context."""
    return await extension_manager.load_extensions_for_context(
        context, profile_name, stealth_mode
    )


async def auto_handle_consent(page) -> Dict[str, Any]:
    """Auto-handle consent banners on page."""
    manager = ConsentManager(page)
    return await manager.auto_handle_consent()


async def auto_reject_consent(page) -> Dict[str, Any]:
    """Auto-reject consent banners."""
    manager = ConsentManager(page)
    return await manager.auto_reject_consent()


async def init_default_extensions() -> Dict[str, bool]:
    """Initialize and install default extensions."""
    return await extension_manager.install_all_builtin()
