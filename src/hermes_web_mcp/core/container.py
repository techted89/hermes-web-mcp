"""Service container wiring all dependencies."""

from __future__ import annotations

from .context import AppContext
from .jobs import JobManager
from .skills import SkillRegistry


def build_container(config=None, http_client=None, max_jobs: int = 10) -> AppContext:
    ctx = AppContext()
    ctx.config = config
    ctx.http_client = http_client
    ctx.job_manager = JobManager(max_concurrency=max_jobs)
    ctx.skill_registry = SkillRegistry()
    ctx.skill_registry.load()
    return ctx
