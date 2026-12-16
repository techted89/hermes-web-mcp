"""Authentication and cookie management utilities."""

import asyncio
import base64
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass
class AuthConfig:
    """Authentication configuration for a site."""
    domain: str
    auth_type: str  # basic, bearer, cookie, form, oauth
    credentials: Dict[str, str] = field(default_factory=dict)
    headers: Dict[str, str] = field(default_factory=dict)
    cookies: Dict[str, str] = field(default_factory=dict)
    form_config: Optional[Dict[str, Any]] = None  # For form-based auth
    oauth_config: Optional[Dict[str, Any]] = None  # For OAuth


class AuthManager:
    """Manage authentication for different sites."""

    def __init__(self, storage_path: Optional[str] = None):
        self._auth_configs: Dict[str, AuthConfig] = {}
        self.storage_path = Path(storage_path or settings.skills_output_dir) / "auth.json"
        self._lock = asyncio.Lock()

    async def load(self) -> None:
        """Load auth configs from storage."""
        async with self._lock:
            if self.storage_path.exists():
                try:
                    data = json.loads(self.storage_path.read_text())
                    for domain, config in data.items():
                        self._auth_configs[domain] = AuthConfig(**config)
                    logger.info(f"Loaded {len(self._auth_configs)} auth configs")
                except Exception as e:
                    logger.warning(f"Failed to load auth configs: {e}")

    async def save(self) -> None:
        """Save auth configs to storage."""
        async with self._lock:
            data = {
                domain: {
                    "domain": config.domain,
                    "auth_type": config.auth_type,
                    "credentials": config.credentials,
                    "headers": config.headers,
                    "cookies": config.cookies,
                    "form_config": config.form_config,
                    "oauth_config": config.oauth_config,
                }
                for domain, config in self._auth_configs.items()
            }
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            self.storage_path.write_text(json.dumps(data, indent=2))

    def add_basic_auth(self, domain: str, username: str, password: str) -> None:
        """Add basic auth credentials."""
        credentials = base64.b64encode(f"{username}:{password}".encode()).decode()
        self._auth_configs[domain] = AuthConfig(
            domain=domain,
            auth_type="basic",
            credentials={"authorization": f"Basic {credentials}"},
        )

    def add_bearer_token(self, domain: str, token: str) -> None:
        """Add bearer token."""
        self._auth_configs[domain] = AuthConfig(
            domain=domain,
            auth_type="bearer",
            headers={"Authorization": f"Bearer {token}"},
        )

    def add_cookies(self, domain: str, cookies: Dict[str, str]) -> None:
        """Add cookies for domain."""
        if domain in self._auth_configs:
            self._auth_configs[domain].cookies.update(cookies)
        else:
            self._auth_configs[domain] = AuthConfig(
                domain=domain,
                auth_type="cookie",
                cookies=cookies,
            )

    def add_form_auth(
        self,
        domain: str,
        login_url: str,
        username_field: str,
        password_field: str,
        username: str,
        password: str,
        extra_fields: Optional[Dict[str, str]] = None,
        submit_selector: str = "button[type=submit], input[type=submit]",
    ) -> None:
        """Add form-based authentication config."""
        self._auth_configs[domain] = AuthConfig(
            domain=domain,
            auth_type="form",
            form_config={
                "login_url": login_url,
                "username_field": username_field,
                "password_field": password_field,
                "username": username,
                "password": password,
                "extra_fields": extra_fields or {},
                "submit_selector": submit_selector,
            },
        )

    def get_auth(self, domain: str) -> Optional[AuthConfig]:
        """Get auth config for domain (with subdomain matching)."""
        # Exact match
        if domain in self._auth_configs:
            return self._auth_configs[domain]
        
        # Subdomain match
        for config_domain, config in self._auth_configs.items():
            if domain.endswith("." + config_domain) or domain == config_domain:
                return config
        
        return None

    def get_headers(self, domain: str) -> Dict[str, str]:
        """Get auth headers for domain."""
        config = self.get_auth(domain)
        if config:
            return config.headers.copy()
        return {}

    def get_cookies(self, domain: str) -> Dict[str, str]:
        """Get cookies for domain."""
        config = self.get_auth(domain)
        if config:
            return config.cookies.copy()
        return {}

    async def apply_to_context(self, context, domain: str) -> bool:
        """Apply auth to browser context."""
        config = self.get_auth(domain)
        if not config:
            return False

        try:
            if config.cookies:
                # Convert cookies to Playwright format
                cookies = []
                for name, value in config.cookies.items():
                    cookies.append({
                        "name": name,
                        "value": value,
                        "domain": domain,
                        "path": "/",
                    })
                await context.add_cookies(cookies)

            if config.headers:
                # Set extra headers
                await context.set_extra_http_headers(config.headers)

            return True
        except Exception as e:
            logger.warning(f"Failed to apply auth to context: {e}")
            return False

    async def perform_form_login(self, page, domain: str) -> bool:
        """Perform form-based login."""
        config = self.get_auth(domain)
        if not config or config.auth_type != "form" or not config.form_config:
            return False

        fc = config.form_config
        try:
            await page.goto(fc["login_url"], wait_until="networkidle")
            
            # Fill credentials
            await page.fill(fc["username_field"], fc["username"])
            await page.fill(fc["password_field"], fc["password"])
            
            # Fill extra fields
            for field_name, field_value in fc.get("extra_fields", {}).items():
                await page.fill(field_name, field_value)
            
            # Submit
            await page.click(fc["submit_selector"])
            await page.wait_for_load_state("networkidle")
            
            # Save cookies after login
            cookies = await page.context.cookies()
            cookie_dict = {c["name"]: c["value"] for c in cookies}
            self.add_cookies(domain, cookie_dict)
            await self.save()
            
            return True
        except Exception as e:
            logger.error(f"Form login failed for {domain}: {e}")
            return False


# Global auth manager
auth_manager = AuthManager()


async def init_auth_manager():
    """Initialize auth manager."""
    await auth_manager.load()
