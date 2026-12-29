"""Vision provider configuration and key discovery."""

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class VisionProviderConfig:
    provider_id: str
    env_keys: List[str]
    base_url: str
    default_model: str
    extra_headers: Dict[str, str] = field(default_factory=dict)


VISION_PROVIDERS: Dict[str, VisionProviderConfig] = {
    "openai": VisionProviderConfig(
        provider_id="openai",
        env_keys=["OPENAI_API_KEY"],
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o",
    ),
    "openrouter": VisionProviderConfig(
        provider_id="openrouter",
        env_keys=["OPENROUTER_API_KEY"],
        base_url="https://openrouter.ai/api/v1",
        default_model="google/gemini-2.5-flash",
        extra_headers={"HTTP-Referer": "https://hermes-web-mcp", "X-Title": "hermes-web-mcp"},
    ),
    "nvidia_nim": VisionProviderConfig(
        provider_id="nvidia_nim",
        env_keys=["NVIDIA_API_KEY"],
        base_url="https://integrate.api.nvidia.com/v1",
        default_model="meta/llama-3.2-90b-vision-instruct",
    ),
    "gemini": VisionProviderConfig(
        provider_id="gemini",
        env_keys=["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        default_model="gemini-2.5-flash",
    ),
    "grok": VisionProviderConfig(
        provider_id="grok",
        env_keys=["XAI_API_KEY", "GROK_API_KEY"],
        base_url="https://api.x.ai/v1",
        default_model="grok-2-vision-1212",
    ),
    "custom": VisionProviderConfig(
        provider_id="custom",
        env_keys=["VISION_API_KEY"],
        base_url=os.getenv("VISION_BASE_URL", ""),
        default_model=os.getenv("VISION_MODEL", "gpt-4o"),
    ),
    "huggingface": VisionProviderConfig(
        provider_id="huggingface",
        env_keys=["HF_API_KEY"],
        base_url="https://router.huggingface.co/v1",
        default_model="Qwen/Qwen2.5-VL-7B-Instruct",
    ),
}


class VisionProviderRegistry:
    def __init__(self):
        self._available: Dict[str, VisionProviderConfig] = {}
        self._refresh()

    def _refresh(self):
        self._available.clear()
        for pid, cfg in VISION_PROVIDERS.items():
            # custom uses VISION_BASE_URL
            if pid == "custom":
                base = os.getenv("VISION_BASE_URL", "")
                if not base:
                    continue
                cfg.base_url = base
                cfg.default_model = os.getenv("VISION_MODEL", cfg.default_model)
            # check any env key present
            key = None
            for k in cfg.env_keys:
                v = os.getenv(k, "")
                if v:
                    key = v
                    break
            if key:
                self._available[pid] = cfg
        # override base_url from env if present
        if os.getenv("VISION_BASE_URL"):
            if "custom" in self._available:
                self._available["custom"].base_url = os.getenv("VISION_BASE_URL")

    def available(self) -> Dict[str, VisionProviderConfig]:
        self._refresh()
        return dict(self._available)

    def get_key(self, provider_id: str) -> Optional[str]:
        cfg = VISION_PROVIDERS.get(provider_id)
        if not cfg:
            return None
        for k in cfg.env_keys:
            v = os.getenv(k, "")
            if v:
                return v
        return None

    def get_base_url(self, provider_id: str) -> str:
        cfg = VISION_PROVIDERS.get(provider_id)
        if provider_id == "custom":
            return os.getenv("VISION_BASE_URL", "")
        if cfg:
            return os.getenv(f"VISION_{provider_id.upper()}_BASE_URL", cfg.base_url)
        return ""

    def get_model(self, provider_id: str) -> str:
        env_model = os.getenv("VISION_MODEL")
        cfg = VISION_PROVIDERS.get(provider_id)
        if env_model:
            return env_model
        return cfg.default_model if cfg else "gpt-4o"

    def fallback_order(self) -> List[str]:
        raw = os.getenv("VISION_FALLBACK_ORDER", "openrouter,openai,gemini,nvidia_nim,grok,custom,huggingface")
        return [p.strip() for p in raw.split(",") if p.strip()]

    def select_provider(self, override: Optional[str] = None) -> Optional[str]:
        if override and override != "auto":
            if override in self.available():
                return override
        env_provider = os.getenv("VISION_PROVIDER")
        if env_provider and env_provider in self.available():
            return env_provider
        for pid in self.fallback_order():
            if pid in self.available():
                return pid
        # return first available
        avail = list(self.available().keys())
        return avail[0] if avail else None


vision_registry = VisionProviderRegistry()
