"""Profile manager: generate/update profiles from multiple sources."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from .config import ProfileConfig, load_profile, save_profile


class ProfileManager:
    def __init__(self):
        self._profiles: Dict[str, ProfileConfig] = {}

    def get_or_create(self, path: str) -> ProfileConfig:
        if path in self._profiles:
            return self._profiles[path]
        p = load_profile(path)
        self._profiles[path] = p
        return p

    def update_field(self, path: str, field: str, value: Any, overwrite: bool = False) -> bool:
        p = self.get_or_create(path)
        current = getattr(p, field, None) if hasattr(p, field) else p.raw_fields.get(field)
        if current and not overwrite:
            # never overwrite existing info unless instructed
            return False
        if hasattr(p, field):
            setattr(p, field, value)
        else:
            p.raw_fields[field] = value
        save_profile(path, p)
        return True

    def merge_sources(self, path: str, extracted: Dict[str, Any], overwrite: bool = False) -> Dict[str, Any]:
        p = self.get_or_create(path)
        added = {}
        for k, v in extracted.items():
            if hasattr(p, k):
                cur = getattr(p, k)
                if (cur in ("", [], {}, None)) or overwrite:
                    setattr(p, k, v)
                    added[k] = v
            else:
                if k not in p.raw_fields or overwrite:
                    p.raw_fields[k] = v
                    added[k] = v
        # track sources
        for s in extracted.get("_sources", []):
            if s not in p.sources:
                p.sources.append(s)
        save_profile(path, p)
        return {"added": added, "profile": p.model_dump()}

    def get_profile(self, path: str) -> Dict[str, Any]:
        p = self.get_or_create(path)
        return p.model_dump()
