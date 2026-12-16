"""Persona Profile Schema for Coherent Fingerprint + Proxy/Geo/Timezone Binding."""

import json
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Literal
from enum import Enum

from ..config import settings


class ProxyType(str, Enum):
    HTTP = "http"
    HTTPS = "https"
    SOCKS4 = "socks4"
    SOCKS5 = "socks5"


class BrowserPlatform(str, Enum):
    LINUX = "Linux"
    MACOS = "macOS"
    WINDOWS = "Windows"
    ANDROID = "Android"
    IOS = "iOS"


@dataclass
class ProxyConfig:
    """Proxy configuration with geolocation metadata."""
    proxy_type: ProxyType = ProxyType.HTTP
    host: str = ""
    port: int = 8080
    username: Optional[str] = None
    password: Optional[str] = None
    # Geolocation metadata (auto-resolved or manually set)
    country: str = "US"
    region: str = ""
    city: str = ""
    timezone: str = "America/New_York"
    latitude: float = 0.0
    longitude: float = 0.0
    isp: str = ""
    asn: str = ""
    # Health metrics
    success_rate: float = 1.0
    avg_latency_ms: float = 0.0
    block_count: int = 0
    last_checked: Optional[datetime] = None
    last_used: Optional[datetime] = None

    @property
    def proxy_url(self) -> str:
        auth = f"{self.username}:{self.password}@" if self.username and self.password else ""
        return f"{self.proxy_type.value}://{auth}{self.host}:{self.port}"

    def to_playwright_proxy(self) -> Dict[str, Any]:
        return {
            "server": f"{self.proxy_type.value}://{self.host}:{self.port}",
            "username": self.username or "",
            "password": self.password or "",
        }


@dataclass
class BrowserFingerprint:
    """Complete browser fingerprint configuration."""
    # User Agent & Platform
    user_agent: str = ""
    platform: BrowserPlatform = BrowserPlatform.LINUX
    platform_version: str = ""
    architecture: str = "x86_64"
    
    # Locale & Language
    locale: str = "en-US"
    accept_language: str = "en-US,en;q=0.9"
    timezone: str = "America/New_York"
    
    # Viewport & Screen
    viewport_width: int = 1920
    viewport_height: int = 1080
    screen_width: int = 1920
    screen_height: int = 1080
    screen_color_depth: int = 24
    device_pixel_ratio: float = 1.0
    is_mobile: bool = False
    has_touch: bool = False
    
    # Hardware
    hardware_concurrency: int = 8
    device_memory: int = 8  # GB
    cpu_cores: int = 8
    
    # Navigator
    vendor: str = "Google Inc."
    vendor_sub: str = ""
    product: str = "Gecko"
    product_sub: str = "20030107"
    
    # WebGL
    webgl_vendor: str = "Google Inc. (NVIDIA)"
    webgl_renderer: str = "ANGLE (NVIDIA, NVIDIA GeForce RTX 3080 Direct3D11 vs_5_0 ps_5_0, D3D11)"
    
    # Audio
    audio_context_fingerprint: str = "124.04347527516076"
    
    # Fonts & Canvas
    fonts: List[str] = field(default_factory=lambda: [
        "Arial", "Arial Black", "Arial Narrow", "Arial Rounded MT Bold",
        "Calibri", "Cambria", "Comic Sans MS", "Consolas", "Courier New",
        "Georgia", "Helvetica", "Impact", "Times New Roman", "Trebuchet MS",
        "Verdana", "Tahoma", "Lucida Console", "Lucida Sans Unicode",
        "Palatino Linotype", "Segoe UI", "Symbol", "Webdings", "Wingdings"
    ])
    
    # Media devices
    media_devices: Dict[str, int] = field(default_factory=lambda: {
        "audioinput": 1,
        "audiooutput": 1,
        "videoinput": 1
    })
    
    # Battery (for mobile)
    battery_charging: bool = True
    battery_level: float = 1.0
    
    # Permissions
    permissions: Dict[str, str] = field(default_factory=lambda: {
        "geolocation": "prompt",
        "notifications": "prompt",
        "camera": "prompt",
        "microphone": "prompt",
        "clipboard-read": "prompt",
        "clipboard-write": "prompt",
    })
    
    # Extensions
    extensions: List[str] = field(default_factory=list)
    
    # Storage
    local_storage: Dict[str, str] = field(default_factory=dict)
    session_storage: Dict[str, str] = field(default_factory=dict)
    indexed_db: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PersonaProfile:
    """Complete persona profile with coherent fingerprint + proxy binding."""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    name: str = ""
    description: str = ""
    
    # Proxy & Geolocation
    proxy: ProxyConfig = field(default_factory=ProxyConfig)
    
    # Fingerprint
    fingerprint: BrowserFingerprint = field(default_factory=BrowserFingerprint)
    
    # Metadata
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
    last_used: Optional[datetime] = None
    use_count: int = 0
    
    # Health & Status
    status: Literal["active", "blocked", "degraded", "archived"] = "active"
    block_reason: str = ""
    health_score: float = 1.0
    
    # Session State
    cookies: List[Dict[str, Any]] = field(default_factory=list)
    local_storage: Dict[str, str] = field(default_factory=dict)
    session_storage: Dict[str, str] = field(default_factory=dict)
    indexed_db: Dict[str, Any] = field(default_factory=dict)
    
    # Tags & Categorization
    tags: List[str] = field(default_factory=list)
    target_domains: List[str] = field(default_factory=list)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "proxy": asdict(self.proxy),
            "fingerprint": asdict(self.fingerprint),
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "last_used": self.last_used.isoformat() if self.last_used else None,
            "use_count": self.use_count,
            "status": self.status,
            "block_reason": self.block_reason,
            "health_score": self.health_score,
            "cookies": self.cookies,
            "local_storage": self.local_storage,
            "session_storage": self.session_storage,
            "indexed_db": self.indexed_db,
            "tags": self.tags,
            "target_domains": self.target_domains,
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PersonaProfile":
        proxy = ProxyConfig(**data.get("proxy", {}))
        fingerprint = BrowserFingerprint(**data.get("fingerprint", {}))
        profile = cls(
            id=data.get("id", uuid.uuid4().hex[:16]),
            name=data.get("name", ""),
            description=data.get("description", ""),
            proxy=proxy,
            fingerprint=fingerprint,
            created_at=datetime.fromisoformat(data["created_at"]) if data.get("created_at") else datetime.utcnow(),
            updated_at=datetime.fromisoformat(data["updated_at"]) if data.get("updated_at") else datetime.utcnow(),
            last_used=datetime.fromisoformat(data["last_used"]) if data.get("last_used") else None,
            use_count=data.get("use_count", 0),
            status=data.get("status", "active"),
            block_reason=data.get("block_reason", ""),
            health_score=data.get("health_score", 1.0),
            cookies=data.get("cookies", []),
            local_storage=data.get("local_storage", {}),
            session_storage=data.get("session_storage", {}),
            indexed_db=data.get("indexed_db", {}),
            tags=data.get("tags", []),
            target_domains=data.get("target_domains", []),
        )
        return profile
    
    def validate_consistency(self) -> List[str]:
        """Validate fingerprint consistency with proxy geolocation."""
        errors = []
        
        # Check timezone consistency
        if self.proxy.timezone and self.fingerprint.timezone != self.proxy.timezone:
            errors.append(f"Timezone mismatch: fingerprint={self.fingerprint.timezone}, proxy={self.proxy.timezone}")
        
        # Check locale consistency (basic check)
        if self.proxy.country:
            country_locales = {
                "US": "en-US", "GB": "en-GB", "DE": "de-DE", "FR": "fr-FR",
                "JP": "ja-JP", "CN": "zh-CN", "RU": "ru-RU", "BR": "pt-BR"
            }
            expected_locale = country_locales.get(self.proxy.country.upper())
            if expected_locale and not self.fingerprint.locale.startswith(expected_locale.split("-")[0]):
                errors.append(f"Locale mismatch for country {self.proxy.country}: expected {expected_locale}, got {self.fingerprint.locale}")
        
        return errors
    
    def apply_to_context(self, context) -> None:
        """Apply fingerprint and proxy to Playwright context."""
        # Apply proxy
        if self.proxy.host:
            context.set_proxy(self.proxy.to_playwright_proxy())
        
        # Apply locale/timezone
        context.set_extra_http_headers({
            "Accept-Language": self.fingerprint.accept_language,
        })
        
        # Apply viewport
        context.set_viewport_size({
            "width": self.fingerprint.viewport_width,
            "height": self.fingerprint.viewport_height,
        })
        
        # Apply user agent
        context.set_user_agent(self.fingerprint.user_agent)


class PersonaManager:
    """Manages persona profiles with persistence and health tracking."""
    
    def __init__(self, storage_dir: Optional[str] = None):
        self.storage_dir = Path(storage_dir or str(Path(settings.skills_output_dir) / "personas"))
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.profiles: Dict[str, PersonaProfile] = {}
        self._load_all()
    
    def _load_all(self) -> None:
        for file in self.storage_dir.glob("*.json"):
            try:
                with open(file) as f:
                    data = json.load(f)
                profile = PersonaProfile.from_dict(data)
                self.profiles[profile.id] = profile
            except Exception as e:
                logger.warning(f"Failed to load persona {file}: {e}")
    
    def _save(self, profile: PersonaProfile) -> None:
        profile.updated_at = datetime.utcnow()
        file_path = self.storage_dir / f"{profile.id}.json"
        tmp_path = file_path.with_suffix(".tmp")
        with open(tmp_path, "w") as f:
            json.dump(profile.to_dict(), f, indent=2)
        tmp_path.rename(file_path)
    
    def create(
        self,
        name: str,
        description: str = "",
        proxy: Optional[ProxyConfig] = None,
        fingerprint: Optional[BrowserFingerprint] = None,
        tags: Optional[List[str]] = None,
        target_domains: Optional[List[str]] = None,
    ) -> PersonaProfile:
        """Create a new persona with coherent fingerprint."""
        # Auto-generate fingerprint if not provided
        if fingerprint is None:
            fingerprint = self._generate_fingerprint_for_proxy(proxy)
        
        # Validate consistency
        if proxy:
            temp_profile = PersonaProfile(
                id="temp",
                proxy=proxy,
                fingerprint=fingerprint,
            )
            errors = temp_profile.validate_consistency()
            if errors:
                logger.warning(f"Persona consistency warnings: {errors}")
        
        profile = PersonaProfile(
            name=name,
            description=description,
            proxy=proxy or ProxyConfig(),
            fingerprint=fingerprint,
            tags=tags or [],
            target_domains=target_domains or [],
        )
        
        self.profiles[profile.id] = profile
        self._save(profile)
        return profile
    
    def _generate_fingerprint_for_proxy(self, proxy: Optional[ProxyConfig]) -> BrowserFingerprint:
        """Generate a coherent fingerprint based on proxy geolocation."""
        # Default to US if no proxy
        country = proxy.country if proxy else "US"
        timezone = proxy.timezone if proxy else "America/New_York"
        
        # Country-specific defaults
        country_configs = {
            "US": {"locale": "en-US", "timezone": "America/New_York", "platform": BrowserPlatform.WINDOWS},
            "GB": {"locale": "en-GB", "timezone": "Europe/London", "platform": BrowserPlatform.WINDOWS},
            "DE": {"locale": "de-DE", "timezone": "Europe/Berlin", "platform": BrowserPlatform.LINUX},
            "FR": {"locale": "fr-FR", "timezone": "Europe/Paris", "platform": BrowserPlatform.MACOS},
            "JP": {"locale": "ja-JP", "timezone": "Asia/Tokyo", "platform": BrowserPlatform.MACOS},
            "CN": {"locale": "zh-CN", "timezone": "Asia/Shanghai", "platform": BrowserPlatform.WINDOWS},
            "RU": {"locale": "ru-RU", "timezone": "Europe/Moscow", "platform": BrowserPlatform.LINUX},
            "BR": {"locale": "pt-BR", "timezone": "America/Sao_Paulo", "platform": BrowserPlatform.WINDOWS},
            "IN": {"locale": "en-IN", "timezone": "Asia/Kolkata", "platform": BrowserPlatform.ANDROID},
        }
        
        config = country_configs.get(country.upper(), country_configs["US"])
        
        fingerprint = BrowserFingerprint(
            locale=config["locale"],
            accept_language=f"{config['locale']},{config['locale'].split('-')[0]};q=0.9",
            timezone=timezone,
            platform=config["platform"],
            user_agent=self._generate_user_agent(config["platform"]),
        )
        
        return fingerprint
    
    def _generate_user_agent(self, platform: BrowserPlatform) -> str:
        """Generate realistic user agent for platform."""
        ua_templates = {
            BrowserPlatform.WINDOWS: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            BrowserPlatform.MACOS: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            BrowserPlatform.LINUX: "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            BrowserPlatform.ANDROID: "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36",
        }
        return ua_templates.get(platform, ua_templates[BrowserPlatform.WINDOWS])
    
    def get(self, profile_id: str) -> Optional[PersonaProfile]:
        return self.profiles.get(profile_id)
    
    def list_profiles(self, status: Optional[str] = None) -> List[PersonaProfile]:
        profiles = list(self.profiles.values())
        if status:
            profiles = [p for p in profiles if p.status == status]
        return sorted(profiles, key=lambda p: p.last_used or datetime.min, reverse=True)
    
    def update(self, profile: PersonaProfile) -> None:
        self._save(profile)
    
    def delete(self, profile_id: str) -> bool:
        if profile_id in self.profiles:
            del self.profiles[profile_id]
            file_path = self.storage_dir / f"{profile_id}.json"
            file_path.unlink(missing_ok=True)
            return True
        return False
    
    def record_use(self, profile_id: str, success: bool = True) -> None:
        """Record a usage attempt and update health."""
        profile = self.profiles.get(profile_id)
        if not profile:
            return
        
        profile.use_count += 1
        profile.last_used = datetime.utcnow()
        
        if success:
            profile.health_score = min(1.0, profile.health_score + 0.01)
        else:
            profile.health_score = max(0.0, profile.health_score - 0.1)
            if profile.health_score < 0.3:
                profile.status = "degraded"
            if profile.health_score == 0:
                profile.status = "blocked"
        
        self._save(profile)
    
    def record_proxy_result(self, profile_id: str, success: bool, latency_ms: float) -> None:
        """Update proxy health metrics."""
        profile = self.profiles.get(profile_id)
        if not profile:
            return
        
        proxy = profile.proxy
        if success:
            proxy.success_rate = (proxy.success_rate * 0.9) + 0.1
        else:
            proxy.success_rate = proxy.success_rate * 0.9
            proxy.block_count += 1
        
        proxy.avg_latency_ms = (proxy.avg_latency_ms * 0.9) + (latency_ms * 0.1)
        proxy.last_checked = datetime.utcnow()
        self._save(profile)
    
    def get_healthy_profiles(self, min_health: float = 0.5, target_domains: Optional[List[str]] = None) -> List[PersonaProfile]:
        """Get profiles suitable for use."""
        profiles = [p for p in self.profiles.values() if p.health_score >= min_health and p.status == "active"]
        
        if target_domains:
            profiles = [p for p in profiles if any(d in p.target_domains for d in target_domains)]
        
        return sorted(profiles, key=lambda p: p.health_score, reverse=True)


# Global persona manager
persona_manager = PersonaManager()


def create_persona_for_domain(domain: str, proxy_url: Optional[str] = None) -> PersonaProfile:
    """Quick-create a persona optimized for a specific domain."""
    from urllib.parse import urlparse
    parsed = urlparse(domain if domain.startswith("http") else f"https://{domain}")
    hostname = parsed.netloc
    
    # Create persona with domain-specific name
    name = f"auto-{hostname.replace('.', '-')}"
    
    # Parse proxy if provided
    proxy = None
    if proxy_url:
        from urllib.parse import urlparse as parse_proxy
        parsed_proxy = parse_proxy(proxy_url)
        proxy = ProxyConfig(
            host=parsed_proxy.hostname or "",
            port=parsed_proxy.port or 8080,
            username=parsed_proxy.username,
            password=parsed_proxy.password,
            proxy_type=ProxyType(parsed_proxy.scheme.upper()) if parsed_proxy.scheme else ProxyType.HTTP,
        )
    
    return persona_manager.create(
        name=name,
        description=f"Auto-created persona for {hostname}",
        proxy=proxy,
        tags=["auto-generated", "domain-specific"],
        target_domains=[hostname],
    )
