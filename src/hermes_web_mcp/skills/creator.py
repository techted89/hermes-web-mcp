"""Automatic Hermes skill creation from web interactions."""

import json
import logging
import re
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import settings
from ..browser.actions import BrowserAction, BrowserActionType

logger = logging.getLogger(__name__)


@dataclass
class SkillTemplate:
    """Template for generating a skill."""
    name: str
    description: str
    category: str
    triggers: List[str]
    tools: List[str]
    workflow_steps: List[Dict[str, Any]]
    example_prompts: List[str]
    metadata: Dict[str, Any]


class SkillCreator:
    """Creates Hermes skills from browser interactions and web workflows."""

    def __init__(self, output_dir: Optional[str] = None):
        self.output_dir = Path(output_dir or settings.skills_output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def create_skill_from_workflow(
        self,
        name: str,
        description: str,
        url: str,
        steps: List[BrowserAction],
        extracted_data: Dict[str, Any],
        category: str = "web-automation",
    ) -> Path:
        """Create a skill from a recorded browser workflow."""
        skill_name = self._sanitize_name(name)

        # Build workflow steps for skill
        workflow_steps = []
        for i, step in enumerate(steps):
            workflow_steps.append({
                "step": i + 1,
                "action": step.action.value,
                "description": self._step_to_description(step),
                "selector": step.selector,
                "selector_type": step.selector_type,
                "value": step.value,
                "options": step.options,
            })

        # Determine tools needed
        tools = self._infer_tools(steps, extracted_data)

        # Generate triggers from URL and actions
        triggers = self._generate_triggers(url, steps)

        # Create example prompts
        example_prompts = self._generate_example_prompts(name, url, steps)

        # Build skill content
        skill = SkillTemplate(
            name=skill_name,
            description=description,
            category=category,
            triggers=triggers,
            tools=tools,
            workflow_steps=workflow_steps,
            example_prompts=example_prompts,
            metadata={
                "source_url": url,
                "created_at": datetime.utcnow().isoformat(),
                "version": "1.0.0",
                "auto_generated": True,
            },
        )

        # Write skill file
        skill_path = self.output_dir / f"{skill_name}.md"
        self._write_skill_file(skill_path, skill)

        logger.info(f"Created skill: {skill_path}")
        return skill_path

    def create_skill_from_extraction(
        self,
        name: str,
        description: str,
        url: str,
        extraction_method: str,
        selectors: Dict[str, str],
        sample_data: Dict[str, Any],
        category: str = "web-extraction",
    ) -> Path:
        """Create a skill for data extraction from a specific site."""
        skill_name = self._sanitize_name(name)

        workflow_steps = [
            {
                "step": 1,
                "action": "navigate",
                "description": f"Navigate to {url}",
                "url": url,
            },
            {
                "step": 2,
                "action": "extract",
                "description": f"Extract data using {extraction_method}",
                "method": extraction_method,
                "selectors": selectors,
            },
        ]

        tools = ["web_fetch", "web_extract", "web_scrape"]
        if extraction_method in ["custom", "xpath"]:
            tools.append("web_evaluate")

        triggers = self._generate_triggers(url, [])
        triggers.append(f"extract {skill_name.replace('-', ' ')}")

        example_prompts = [
            f"Extract data from {url} using the {skill_name} skill",
            f"Get {name.lower()} from {url}",
        ]

        skill = SkillTemplate(
            name=skill_name,
            description=description,
            category=category,
            triggers=triggers,
            tools=tools,
            workflow_steps=workflow_steps,
            example_prompts=example_prompts,
            metadata={
                "source_url": url,
                "extraction_method": extraction_method,
                "selectors": selectors,
                "sample_data_keys": list(sample_data.keys()) if sample_data else [],
                "created_at": datetime.utcnow().isoformat(),
                "version": "1.0.0",
                "auto_generated": True,
            },
        )

        skill_path = self.output_dir / f"{skill_name}.md"
        self._write_skill_file(skill_path, skill)

        logger.info(f"Created extraction skill: {skill_path}")
        return skill_path

    def create_search_skill(
        self,
        name: str,
        description: str,
        search_query_template: str,
        category: str = "web-search",
    ) -> Path:
        """Create a skill for searching with a specific query pattern."""
        skill_name = self._sanitize_name(name)

        workflow_steps = [
            {
                "step": 1,
                "action": "search",
                "description": "Search using SearXNG",
                "query_template": search_query_template,
            },
            {
                "step": 2,
                "action": "extract",
                "description": "Extract results",
                "max_results": 10,
            },
        ]

        skill = SkillTemplate(
            name=skill_name,
            description=description,
            category=category,
            triggers=[f"search {skill_name.replace('-', ' ')}", f"find {skill_name.replace('-', ' ')}"],
            tools=["web_search", "web_extract"],
            workflow_steps=workflow_steps,
            example_prompts=[
                f"Search for {name.lower()}",
                f"Find {name.lower()} information",
            ],
            metadata={
                "query_template": search_query_template,
                "created_at": datetime.utcnow().isoformat(),
                "version": "1.0.0",
                "auto_generated": True,
            },
        )

        skill_path = self.output_dir / f"{skill_name}.md"
        self._write_skill_file(skill_path, skill)

        logger.info(f"Created search skill: {skill_path}")
        return skill_path

    def create_monitoring_skill(
        self,
        name: str,
        description: str,
        url: str,
        check_selectors: Dict[str, str],
        schedule: str = "0 * * * *",  # Hourly
        category: str = "web-monitoring",
    ) -> Path:
        """Create a skill for monitoring a page for changes."""
        skill_name = self._sanitize_name(name)

        workflow_steps = [
            {
                "step": 1,
                "action": "navigate",
                "description": f"Navigate to {url}",
                "url": url,
            },
            {
                "step": 2,
                "action": "extract",
                "description": "Extract monitored data",
                "selectors": check_selectors,
            },
            {
                "step": 3,
                "action": "compare",
                "description": "Compare with previous values",
            },
            {
                "step": 4,
                "action": "notify",
                "description": "Notify on changes",
            },
        ]

        skill = SkillTemplate(
            name=skill_name,
            description=description,
            category=category,
            triggers=[f"monitor {skill_name.replace('-', ' ')}", f"watch {skill_name.replace('-', ' ')}"],
            tools=["web_fetch", "web_extract", "cron"],
            workflow_steps=workflow_steps,
            example_prompts=[
                f"Monitor {url} for changes",
                f"Set up alerts for {name.lower()}",
            ],
            metadata={
                "source_url": url,
                "check_selectors": check_selectors,
                "schedule": schedule,
                "created_at": datetime.utcnow().isoformat(),
                "version": "1.0.0",
                "auto_generated": True,
            },
        )

        skill_path = self.output_dir / f"{skill_name}.md"
        self._write_skill_file(skill_path, skill)

        logger.info(f"Created monitoring skill: {skill_path}")
        return skill_path

    def _sanitize_name(self, name: str) -> str:
        """Sanitize name for skill filename."""
        # Lowercase, replace spaces/special chars with hyphens
        sanitized = re.sub(r'[^a-zA-Z0-9\s-]', '', name.lower())
        sanitized = re.sub(r'[\s-]+', '-', sanitized).strip('-')
        return sanitized[:64]  # Limit length

    def _step_to_description(self, step: BrowserAction) -> str:
        """Convert a browser action to human-readable description."""
        action_map = {
            BrowserActionType.CLICK: f"Click {step.selector}",
            BrowserActionType.TYPE: f"Type '{step.value}' into {step.selector}",
            BrowserActionType.SELECT: f"Select '{step.value}' in {step.selector}",
            BrowserActionType.HOVER: f"Hover over {step.selector}",
            BrowserActionType.SCROLL: f"Scroll {step.value or 'down'}",
            BrowserActionType.WAIT: f"Wait {step.timeout_ms or 1000}ms",
            BrowserActionType.WAIT_FOR_SELECTOR: f"Wait for {step.selector} to appear",
            BrowserActionType.WAIT_FOR_NAVIGATION: "Wait for navigation",
            BrowserActionType.WAIT_FOR_TEXT: f"Wait for text '{step.value}'",
            BrowserActionType.PRESS_KEY: f"Press {step.value}",
            BrowserActionType.EVALUATE: "Execute JavaScript",
            BrowserActionType.SCREENSHOT: "Take screenshot",
            BrowserActionType.GO_BACK: "Go back",
            BrowserActionType.GO_FORWARD: "Go forward",
            BrowserActionType.REFRESH: "Refresh page",
            BrowserActionType.CLEAR: f"Clear {step.selector}",
            BrowserActionType.CHECK: f"Check {step.selector}",
            BrowserActionType.UNCHECK: f"Uncheck {step.selector}",
            BrowserActionType.FOCUS: f"Focus {step.selector}",
            BrowserActionType.DRAG_AND_DROP: f"Drag {step.selector} to {step.options.get('target')}",
        }
        return action_map.get(step.action, step.action.value)

    def _infer_tools(self, steps: List[BrowserAction], extracted_data: Dict[str, Any]) -> List[str]:
        """Infer required tools from steps."""
        tools = set(["web_fetch"])

        for step in steps:
            if step.action in [BrowserActionType.CLICK, BrowserActionType.TYPE, BrowserActionType.SELECT,
                               BrowserActionType.HOVER, BrowserActionType.SCROLL, BrowserActionType.PRESS_KEY]:
                tools.add("web_interact")
            if step.action == BrowserActionType.SCREENSHOT:
                tools.add("web_screenshot")
            if step.action == BrowserActionType.EVALUATE:
                tools.add("web_evaluate")
            if step.action in [BrowserActionType.WAIT_FOR_SELECTOR, BrowserActionType.WAIT_FOR_NAVIGATION,
                               BrowserActionType.WAIT_FOR_TEXT]:
                tools.add("web_wait")

        if extracted_data:
            tools.add("web_extract")

        return sorted(tools)

    def _generate_triggers(self, url: str, steps: List[BrowserAction]) -> List[str]:
        """Generate trigger phrases from URL and actions."""
        triggers = []

        # Extract domain
        from urllib.parse import urlparse
        domain = urlparse(url).netloc.replace("www.", "")
        triggers.append(f"on {domain}")

        # Add action-based triggers
        action_keywords = set()
        for step in steps:
            if step.action == BrowserActionType.CLICK:
                action_keywords.add("click")
            elif step.action == BrowserActionType.TYPE:
                action_keywords.add("type")
            elif step.action == BrowserActionType.SELECT:
                action_keywords.add("select")
            elif step.action == BrowserActionType.SCROLL:
                action_keywords.add("scroll")
            elif step.action == BrowserActionType.SCREENSHOT:
                action_keywords.add("screenshot")
            elif step.action == BrowserActionType.EVALUATE:
                action_keywords.add("evaluate")

        for keyword in action_keywords:
            triggers.append(f"{keyword} on {domain}")

        return triggers

    def _generate_example_prompts(
        self,
        name: str,
        url: str,
        steps: List[BrowserAction],
    ) -> List[str]:
        """Generate example prompts for the skill."""
        prompts = [
            f"Use the {name} skill on {url}",
            f"Run {name} workflow",
        ]

        # Add action-specific prompts
        for step in steps[:3]:  # First few steps
            if step.action == BrowserActionType.CLICK:
                prompts.append(f"Click {step.selector} on {url}")
            elif step.action == BrowserActionType.TYPE:
                prompts.append(f"Type in {step.selector} on {url}")
            elif step.action == BrowserActionType.SCREENSHOT:
                prompts.append(f"Take screenshot of {url}")

        return prompts[:5]

    def _write_skill_file(self, path: Path, skill: SkillTemplate) -> None:
        """Write skill as markdown file with YAML frontmatter."""
        frontmatter = {
            "name": skill.name,
            "description": skill.description,
            "category": skill.category,
            "triggers": skill.triggers,
            "tools": skill.tools,
            "version": skill.metadata.get("version", "1.0.0"),
            "auto_generated": skill.metadata.get("auto_generated", True),
            "created_at": skill.metadata.get("created_at"),
            "metadata": {k: v for k, v in skill.metadata.items() if k not in ["version", "auto_generated", "created_at"]},
        }

        content = f"""---
{self._yaml_dump(frontmatter)}
---

# {skill.name}

{skill.description}

## Triggers

{self._format_list(skill.triggers)}

## Tools

{self._format_list(skill.tools)}

## Workflow

{self._format_workflow(skill.workflow_steps)}

## Example Prompts

{self._format_list(skill.example_prompts)}

## Metadata

```json
{json.dumps(skill.metadata, indent=2)}
```

## Usage

This skill was auto-generated from web interactions. To use it:

1. Load the skill in Hermes
2. Use one of the trigger phrases or example prompts
3. The skill will execute the recorded workflow

## Customization

Edit this file to:
- Modify selectors for robustness
- Add error handling
- Extend with additional steps
- Add authentication handling
"""

        path.write_text(content, encoding="utf-8")

    def _yaml_dump(self, data: Dict[str, Any]) -> str:
        """Simple YAML dump for frontmatter."""
        lines = []
        for key, value in data.items():
            if isinstance(value, list):
                lines.append(f"{key}:")
                for item in value:
                    lines.append(f"  - {item}")
            elif isinstance(value, dict):
                lines.append(f"{key}:")
                for k, v in value.items():
                    lines.append(f"  {k}: {json.dumps(v) if not isinstance(v, (str, int, float, bool)) else v}")
            else:
                lines.append(f"{key}: {json.dumps(value) if isinstance(value, str) else value}")
        return "\n".join(lines)

    def _format_list(self, items: List[str]) -> str:
        """Format list as markdown."""
        return "\n".join(f"- {item}" for item in items)

    def _format_workflow(self, steps: List[Dict[str, Any]]) -> str:
        """Format workflow steps as markdown."""
        lines = []
        for step in steps:
            lines.append(f"### Step {step.get('step', '?')}: {step.get('action', 'unknown')}")
            lines.append(f"**Description**: {step.get('description', '')}")
            for key, value in step.items():
                if key not in ['step', 'action', 'description']:
                    lines.append(f"- **{key}**: {value}")
            lines.append("")
        return "\n".join(lines)


# Global skill creator instance
skill_creator = SkillCreator()
