"""Profile configuration models."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ProfileConfig(BaseModel):
    name: str = ""
    description: str = ""
    role: str = ""
    skills: List[str] = Field(default_factory=list)
    preferences: Dict[str, Any] = Field(default_factory=dict)
    sources: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    raw_fields: Dict[str, Any] = Field(default_factory=dict)


def load_profile(path: str) -> ProfileConfig:
    if not os.path.exists(path):
        return ProfileConfig()
    with open(path) as f:
        data = json.load(f)
    return ProfileConfig(**data)


def save_profile(path: str, profile: ProfileConfig) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(profile.model_dump(), f, indent=2, default=str)
