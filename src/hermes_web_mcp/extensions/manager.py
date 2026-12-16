"""Controlled Extensions, Userscripts & Storage/Permission Policies.

Manages browser extensions, userscripts, and explicit permission/storage/download policies
to keep browser capabilities extensible while preventing runaway permissions, popups,
or unexpected downloads.
"""

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from playwright.async_api import BrowserContext, Page

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class ExtensionConfig:
    """Configuration for a browser extension."""
    id: str
    name: str
    version: str
    description: str = ""
    path: str = ""  # Local path to extension directory
    enabled: bool = True
    permissions: List[str] = field(default_factory=list)
    host_permissions: List[str] = field(default_factory=list)
    content_scripts: List[Dict[str, Any]] = field(default_factory=list)
    background_scripts: List[str] = field(default_factory=list)
    auto_load: bool = True
    pinned: bool = False  # Load even during stealth baseline checks
    
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
    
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


@dataclass
class PermissionPolicy:
    """Explicit permission policy for a context/profile."""
    # Permissions
    geolocation: str = "prompt"  # prompt, granted, denied
    notifications: str = "prompt"
    camera: str = "prompt"
    microphone: str = "prompt"
    clipboard_read: str = "prompt"
    clipboard_write: str = "prompt"
    midi: str = "prompt"
    payment_handler: str = "prompt"
    persistent_storage: str = "prompt"
    
    # Storage policies
    allow_local_storage: bool = True
    allow_session_storage: bool = True
    allow_indexed_db: bool = True
    allow_cache_storage: bool = True
    allow_service_workers: bool = True
    max_storage_mb: int = 100
    
    # Download policies
    allow_downloads: bool = True
    download_directory: str = ""  # Empty = default
    max_file_size_mb: int = 100
    allowed_mime_types: List[str] = field(default_factory=list)  # Empty = all
    blocked_mime_types: List[str] = field(default_factory=lambda: [
        "application/x-msdownload",
        "application/x-msdos-program",
        "application/x-sh",
        "application/x-msi",
    ])
    
    # Popup policies
    allow_popups: bool = False
    allow_popups_user_initiated: bool = True
    
    # Network
    allow_mixed_content: bool = False
    allow_insecure_content: bool = False
    
    # JavaScript
    allow_eval: bool = False
    allow_new_function: bool = False
    
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PermissionPolicy":
        return cls(**data)
    
    @classmethod
    def strict(cls) -> "PermissionPolicy":
        """Strict security policy."""
        return cls(
            geolocation="denied",
            notifications="denied",
            camera="denied",
            microphone="denied",
            clipboard_read="denied",
            clipboard_write="denied",
            allow_popups=False,
            allow_popups_user_initiated=False,
            allow_mixed_content=False,
            allow_insecure_content=False,
        )
    
    @classmethod
    def permissive(cls) -> "PermissionPolicy":
        """Permissive policy for trusted sites."""
        return cls(
            geolocation="granted",
            notifications="granted",
            camera="granted",
            microphone="granted",
            clipboard_read="granted",
            clipboard_write="granted",
            allow_popups=True,
            allow_popups_user_initiated=True,
            allow_mixed_content=True,
        )
    
    @classmethod
    def balanced(cls) -> "PermissionPolicy":
        """Balanced policy for general browsing."""
        return cls()


class ExtensionManager:
    """Manages browser extensions with controlled loading."""
    
    def __init__(
        self,
        extensions_dir: Optional[str] = None,
        userscripts_dir: Optional[str] = None,
    ):
        self.extensions_dir = Path(extensions_dir or str(Path(settings.skills_output_dir) / "extensions"))
        self.userscripts_dir = Path(userscripts_dir or str(Path(settings.skills_output_dir) / "userscripts"))
        
        self.extensions_dir.mkdir(parents=True, exist_ok=True)
        self.userscripts_dir.mkdir(parents=True, exist_ok=True)
        
        self.extensions: Dict[str, ExtensionConfig] = {}
        self.userscripts: Dict[str, UserscriptConfig] = {}
        self._loaded_extensions: Set[str] = set()
        
        self._load_extensions()
        self._load_userscripts()
    
    def _load_extensions(self) -> None:
        """Load extension configurations."""
        for file in self.extensions_dir.glob("*.json"):
            try:
                with open(file) as f:
                    data = json.load(f)
                ext = ExtensionConfig.from_dict(data)
                self.extensions[ext.id] = ext
            except Exception as e:
                logger.warning(f"Failed to load extension {file}: {e}")
    
    def _load_userscripts(self) -> None:
        """Load userscript configurations."""
        for file in self.userscripts_dir.glob("*.json"):
            try:
                with open(file) as f:
                    data = json.load(f)
                script = UserscriptConfig.from_dict(data)
                self.userscripts[script.id] = script
            except Exception as e:
                logger.warning(f"Failed to load userscript {file}: {e}")
    
    def add_extension(self, config: ExtensionConfig) -> ExtensionConfig:
        """Add or update an extension."""
        self.extensions[config.id] = config
        self._save_extension(config)
        return config
    
    def _save_extension(self, config: ExtensionConfig) -> None:
        file_path = self.extensions_dir / f"{config.id}.json"
        with open(file_path, "w") as f:
            json.dump(config.to_dict(), f, indent=2)
    
    def remove_extension(self, extension_id: str) -> bool:
        if extension_id in self.extensions:
            del self.extensions[extension_id]
            file_path = self.extensions_dir / f"{extension_id}.json"
            file_path.unlink(missing_ok=True)
            return True
        return False
    
    def get_extension(self, extension_id: str) -> Optional[ExtensionConfig]:
        return self.extensions.get(extension_id)
    
    def list_extensions(self) -> List[ExtensionConfig]:
        return list(self.extensions.values())
    
    async def load_extensions_for_context(
        self,
        context: BrowserContext,
        profile_id: Optional[str] = None,
        stealth_mode: bool = False,
    ) -> List[str]:
        """Load enabled extensions for a browser context."""
        loaded = []
        
        for ext in self.extensions.values():
            if not ext.enabled:
                continue
            
            if stealth_mode and not ext.pinned:
                # Skip non-pinned extensions during stealth baseline checks
                continue
            
            try:
                await context.add_extension(ext.path)
                loaded.append(ext.id)
                logger.info(f"Loaded extension: {ext.name} ({ext.id})")
            except Exception as e:
                logger.warning(f"Failed to load extension {ext.id}: {e}")
        
        return loaded
    
    def add_userscript(self, config: UserscriptConfig) -> UserscriptConfig:
        """Add or update a userscript."""
        self.userscripts[config.id] = config
        self._save_userscript(config)
        return config
    
    def _save_userscript(self, config: UserscriptConfig) -> None:
        file_path = self.userscripts_dir / f"{config.id}.json"
        with open(file_path, "w") as f:
            json.dump(config.to_dict(), f, indent=2)
    
    def remove_userscript(self, script_id: str) -> bool:
        if script_id in self.userscripts:
            del self.userscripts[script_id]
            file_path = self.userscripts_dir / f"{script_id}.json"
            file_path.unlink(missing_ok=True)
            return True
        return False
    
    def get_userscript(self, script_id: str) -> Optional[UserscriptConfig]:
        return self.userscripts.get(script_id)
    
    def list_userscripts(self) -> List[UserscriptConfig]:
        return list(self.userscripts.values())
    
    async def inject_userscripts(self, page: Page, urls: Optional[List[str]] = None) -> int:
        """Inject matching userscripts into a page."""
        if not self.userscripts:
            return 0
        
        current_url = page.url
        injected = 0
        
        for script in self.userscripts.values():
            if not script.enabled:
                continue
            
            # Check match patterns
            if not self._url_matches(current_url, script.matches, script.exclude_matches):
                continue
            
            try:
                # Inject the userscript
                await page.add_script_tag(content=script.source)
                injected += 1
                logger.debug(f"Injected userscript: {script.name}")
            except Exception as e:
                logger.warning(f"Failed to inject userscript {script.id}: {e}")
        
        return injected
    
    def _url_matches(
        self,
        url: str,
        matches: List[str],
        exclude_matches: List[str],
    ) -> bool:
        """Check if URL matches userscript patterns."""
        if not matches:
            return True
        
        # Check exclude patterns first
        for pattern in exclude_matches:
            if self._match_pattern(url, pattern):
                return False
        
        # Check include patterns
        for pattern in matches:
            if self._match_pattern(url, pattern):
                return True
        
        return False
    
    def _match_pattern(self, url: str, pattern: str) -> bool:
        """Match URL against userscript pattern."""
        # Convert userscript pattern to regex
        pattern = pattern.replace(".", r"\.")
        pattern = pattern.replace("*", ".*")
        pattern = pattern.replace("?", ".")
        return bool(re.match(pattern, url))


class PermissionPolicyManager:
    """Manages permission and storage policies for browser contexts."""
    
    def __init__(self, policies_dir: Optional[str] = None):
        self.policies_dir = Path(policies_dir or str(Path(settings.skills_output_dir) / "policies"))
        self.policies_dir.mkdir(parents=True, exist_ok=True)
        
        self.policies: Dict[str, PermissionPolicy] = {}
        self._load_policies()
    
    def _load_policies(self) -> None:
        for file in self.policies_dir.glob("*.json"):
            try:
                with open(file) as f:
                    data = json.load(f)
                policy = PermissionPolicy.from_dict(data)
                self.policies[file.stem] = policy
            except Exception as e:
                logger.warning(f"Failed to load policy {file}: {e}")
    
    def create_policy(self, name: str, policy: PermissionPolicy) -> PermissionPolicy:
        policy_id = name.lower().replace(" ", "_")
        self.policies[policy_id] = policy
        self._save_policy(policy_id, policy)
        return policy
    
    def _save_policy(self, policy_id: str, policy: PermissionPolicy) -> None:
        file_path = self.policies_dir / f"{policy_id}.json"
        with open(file_path, "w") as f:
            json.dump(policy.to_dict(), f, indent=2)
    
    def get_policy(self, name: str) -> Optional[PermissionPolicy]:
        policy_id = name.lower().replace(" ", "_")
        return self.policies.get(policy_id)
    
    def list_policies(self) -> List[Tuple[str, PermissionPolicy]]:
        return [(name, policy) for name, policy in self.policies.items()]
    
    def apply_to_context(self, context: BrowserContext, policy_name: str = "balanced") -> None:
        """Apply permission policy to a browser context."""
        policy = self.get_policy(name) or PermissionPolicy.balanced()
        
        # Apply permissions
        # Note: Playwright context permissions are set at context creation
        # This is a reference for what the policy specifies
        
        # Storage limits would be enforced via CDP
        # Download policies enforced via CDP download handler
        pass
    
    async def apply_download_policy(self, page: Page, policy: PermissionPolicy) -> None:
        """Apply download policy via CDP."""
        if not policy.allow_downloads:
            # Block all downloads
            await page.context.set_download_behavior("deny")
            return
        
        # Set download directory
        download_dir = policy.download_directory or tempfile.gettempdir()
        await page.context.set_download_behavior("allow", download_dir=download_dir)
        
        # Set up download handler for size/type checks
        async def handle_download(download):
            if policy.max_file_size_mb > 0:
                # Would need to check size after download
                pass
            
            # Check MIME type
            mime_type = download.mime_type
            if policy.blocked_mime_types and mime_type in policy.blocked_mime_types:
                await download.cancel()
                return
            
            if policy.allowed_mime_types and mime_type not in policy.allowed_mime_types:
                await download.cancel()
                return
            
            # Save with sanitized filename
            filename = download.suggested_filename
            # Sanitize filename
            safe_name = re.sub(r'[<>:"/\\|?*]', '_', filename)
            await download.save_as(os.path.join(download_dir, safe_name))
        
        page.context.on("download", handle_download)


class DownloadManager:
    """Manages file downloads with policy enforcement."""
    
    def __init__(self, policy: PermissionPolicy):
        self.policy = policy
        self.downloads: List[Dict[str, Any]] = []
    
    async def handle_download(self, download, page: Page) -> Optional[str]:
        """Handle a download with policy enforcement."""
        mime_type = download.mime_type
        
        # Check blocked MIME types
        if self.policy.blocked_mime_types and mime_type in self.policy.blocked_mime_types:
            await download.cancel()
            return None
        
        # Check allowed MIME types
        if self.policy.allowed_mime_types and mime_type not in self.policy.allowed_mime_types:
            await download.cancel()
            return None
        
        # Check file size (estimate from content-length)
        # Note: Actual size known after download completes
        
        # Sanitize filename
        filename = download.suggested_filename
        safe_filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
        
        # Determine download directory
        download_dir = self.policy.download_directory or tempfile.gettempdir()
        download_path = os.path.join(download_dir, safe_filename)
        
        # Ensure unique filename
        counter = 1
        base, ext = os.path.splitext(safe_filename)
        while os.path.exists(download_path):
            safe_filename = f"{base}_{counter}{ext}"
            download_path = os.path.join(download_dir, safe_filename)
            counter += 1
        
        # Save
        await download.save_as(download_path)
        
        # Record download
        record = {
            "url": download.url,
            "filename": safe_filename,
            "path": download_path,
            "mime_type": mime_type,
            "size": os.path.getsize(download_path),
            "timestamp": datetime.utcnow().isoformat(),
        }
        self.downloads.append(record)
        
        return download_path
    
    def get_downloads(self) -> List[Dict[str, Any]]:
        return self.downloads
    
    def clear_downloads(self) -> None:
        self.downloads.clear()


class StoragePolicyEnforcer:
    """Enforces storage quotas and policies via CDP."""
    
    def __init__(self, policy: PermissionPolicy):
        self.policy = policy
    
    async def enforce(self, context: BrowserContext) -> None:
        """Enforce storage policies via CDP."""
        if not self.policy.allow_local_storage:
            await self._clear_storage_type(context, "localStorage")
        
        if not self.policy.allow_session_storage:
            await self._clear_storage_type(context, "sessionStorage")
        
        if not self.policy.allow_indexed_db:
            await self._clear_storage_type(context, "indexedDB")
        
        if not self.policy.allow_cache_storage:
            await self._clear_storage_type(context, "cacheStorage")
        
        # Set quota
        if self.policy.max_storage_mb > 0:
            await self._set_quota(context, self.policy.max_storage_mb * 1024 * 1024)
    
    async def _clear_storage_type(self, context: BrowserContext, storage_type: str) -> None:
        """Clear a specific storage type via CDP."""
        try:
            cdp = await context.new_cdp_session()
            if storage_type == "localStorage":
                await cdp.send("Storage.clear", {"storageType": "local_storage"})
            elif storage_type == "sessionStorage":
                await cdp.send("Storage.clear", {"storageType": "session_storage"})
            elif storage_type == "indexedDB":
                await cdp.send("Storage.clear", {"storageType": "indexeddb"})
            elif storage_type == "cacheStorage":
                await cdp.send("Storage.clear", {"storageType": "cache_storage"})
        except Exception as e:
            logger.warning(f"Failed to clear {storage_type}: {e}")
    
    async def _set_quota(self, context: BrowserContext, quota_bytes: int) -> None:
        """Set storage quota via CDP."""
        try:
            cdp = await context.new_cdp_session()
            await cdp.send("Storage.setCacheStorageQuota", {"quota": quota_bytes})
        except Exception as e:
            logger.warning(f"Failed to set storage quota: {e}")
    
    async def get_storage_usage(self, context: BrowserContext) -> Dict[str, int]:
        """Get current storage usage."""
        try:
            cdp = await context.new_cdp_session()
            result = await cdp.send("Storage.getUsage")
            return result.get("usage", {})
        except Exception:
            return {}


# Global managers
extension_manager = ExtensionManager()
permission_policy_manager = PermissionPolicyManager()


async def load_extensions(
    context: BrowserContext,
    profile_id: Optional[str] = None,
    stealth_mode: bool = False,
) -> List[str]:
    """Load extensions for a browser context."""
    return await extension_manager.load_extensions_for_context(context, profile_id, stealth_mode)


async def inject_userscripts(page: Page, urls: Optional[List[str]] = None) -> int:
    """Inject matching userscripts into a page."""
    return await extension_manager.inject_userscripts(page, urls)


async def apply_permission_policy(context: BrowserContext, policy_name: str = "balanced") -> None:
    """Apply permission policy to browser context."""
    permission_policy_manager.apply_to_context(context, policy_name)


async def apply_download_policy(page: Page, policy_name: str = "balanced") -> None:
    """Apply download policy to page."""
    policy = permission_policy_manager.get_policy(policy_name) or PermissionPolicy.balanced()
    manager = DownloadManager(policy)
    page.context.on("download", lambda d: manager.handle_download(d, page))


async def enforce_storage_policy(context: BrowserContext, policy_name: str = "balanced") -> None:
    """Enforce storage policies."""
    policy = permission_policy_manager.get_policy(policy_name) or PermissionPolicy.balanced()
    enforcer = StoragePolicyEnforcer(policy)
    await enforcer.enforce(context)


async def get_storage_usage(context: BrowserContext) -> Dict[str, int]:
    """Get storage usage for context."""
    policy = PermissionPolicy.balanced()
    enforcer = StoragePolicyEnforcer(policy)
    return await enforcer.get_storage_usage(context)


# Pre-defined policies
DEFAULT_POLICIES = {
    "strict": PermissionPolicy.strict(),
    "balanced": PermissionPolicy.balanced(),
    "permissive": PermissionPolicy.permissive(),
}


def init_default_policies() -> None:
    """Initialize default permission policies."""
    for name, policy in DEFAULT_POLICIES.items():
        permission_policy_manager.create_policy(name, policy)
