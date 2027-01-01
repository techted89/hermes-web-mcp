"""Versioned plugin system with capability grants and API version checks."""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..tools.base import ToolError


@dataclass
class PluginManifest:
    name: str
    version: str
    api_version: str
    permissions: List[str] = field(default_factory=list)
    entry_point: str = ""


class Capability:
    NETWORK = "network"
    BROWSER = "browser"
    FILESYSTEM = "filesystem"
    MEMORY = "memory"


class PluginRegistry:
    SUPPORTED_API_VERSION = "1.0"

    def __init__(self, capabilities: Optional[List[str]] = None):
        self._plugins: Dict[str, Any] = {}
        self._capabilities = set(capabilities or [])

    def load(self, manifest: PluginManifest, entry: Any) -> bool:
        if manifest.api_version != self.SUPPORTED_API_VERSION:
            raise ToolError("PLUGIN_API_VERSION", f"incompatible API version {manifest.api_version}", retriable=False)
        missing = set(manifest.permissions) - self._capabilities
        if missing:
            raise ToolError("PLUGIN_PERMISSION", f"missing capabilities: {missing}", retriable=False)
        self._plugins[manifest.name] = entry
        return True

    def unregister(self, name: str) -> bool:
        if name in self._plugins:
            del self._plugins[name]
            return True
        return False

    def get(self, name: str) -> Any:
        return self._plugins.get(name)

    def list_plugins(self) -> List[PluginManifest]:
        return list(self._plugins.keys())

    def __len__(self) -> int:
        return len(self._plugins)
