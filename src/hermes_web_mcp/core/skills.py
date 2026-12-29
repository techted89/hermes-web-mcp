"""Skill registry: single source of truth for SKILL.md manifests."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class SkillManifest:
    name: str
    path: str
    frontmatter: Dict[str, Any] = field(default_factory=dict)
    tool_deps: List[str] = field(default_factory=list)
    output_schema: Optional[Dict[str, Any]] = None


class SkillRegistry:
    def __init__(self, skills_dir: str = ""):
        self.skills_dir = skills_dir or os.path.expanduser("~/.hermes/skills")
        self._skills: Dict[str, SkillManifest] = {}

    def load(self) -> int:
        count = 0
        if not os.path.isdir(self.skills_dir):
            return count
        for fn in os.listdir(self.skills_dir):
            if not fn.endswith(".md"):
                continue
            path = os.path.join(self.skills_dir, fn)
            try:
                with open(path) as f:
                    content = f.read()
                manifest = SkillManifest(name=fn[:-3], path=path)
                # Parse simple frontmatter (--- ... ---)
                if content.startswith("---"):
                    parts = content.split("---", 2)
                    if len(parts) >= 3:
                        for line in parts[1].strip().splitlines():
                            if ":" in line:
                                k, v = line.split(":", 1)
                                manifest.frontmatter[k.strip()] = v.strip()
                self._skills[manifest.name] = manifest
                count += 1
            except Exception:
                continue
        return count

    def get(self, name: str) -> Optional[SkillManifest]:
        return self._skills.get(name)

    def list_skills(self) -> List[SkillManifest]:
        return list(self._skills.values())

    def __len__(self) -> int:
        return len(self._skills)
