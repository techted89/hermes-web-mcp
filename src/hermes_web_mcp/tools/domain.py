"""Domain-specific BaseTool subclasses for the OOP hierarchy."""

from __future__ import annotations

from .base import BaseTool


class SearchTool(BaseTool):
    """Base for search/retrieval tools."""
    timeout_s = 30.0


class BrowserTool(BaseTool):
    """Base for Camoufox browser tools."""
    timeout_s = 60.0


class VisionTool(BaseTool):
    """Base for vision/capture tools."""
    timeout_s = 90.0


class JobTool(BaseTool):
    """Base for workflow/job tools."""
    timeout_s = 120.0


class MemoryTool(BaseTool):
    """Base for memory/config tools."""
    timeout_s = 15.0
