"""Async job manager with deterministic state machine."""

from __future__ import annotations

import asyncio
import time
import uuid
from enum import Enum
from typing import Any, Callable, Dict, Optional


class JobState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


_TERMINAL = {JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED}


class Job:
    def __init__(self, job_id: str, coro_factory: Callable):
        self.job_id = job_id
        self.coro_factory = coro_factory
        self.state = JobState.PENDING
        self.result: Any = None
        self.error: Optional[str] = None
        self.submitted_at = time.time()
        self.completed_at: Optional[float] = None
        self._task: Optional[asyncio.Task] = None

    async def run(self) -> None:
        self.state = JobState.RUNNING
        try:
            self.result = await self.coro_factory()
            self.state = JobState.COMPLETED
        except asyncio.CancelledError:
            self.state = JobState.CANCELLED
            raise
        except Exception as e:
            self.state = JobState.FAILED
            self.error = str(e)
        finally:
            self.completed_at = time.time()

    def cancel(self) -> bool:
        if self.state in _TERMINAL:
            return False
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self.state = JobState.CANCELLED
        self.completed_at = time.time()
        return True

    def to_dict(self) -> Dict[str, Any]:
        elapsed = (self.completed_at or time.time()) - self.submitted_at
        return {
            "job_id": self.job_id,
            "status": self.state.value,
            "result": self.result,
            "error": self.error,
            "elapsed_ms": int(elapsed * 1000),
        }


class JobManager:
    def __init__(self, max_concurrency: int = 10):
        self._jobs: Dict[str, Job] = {}
        self._sem = asyncio.Semaphore(max_concurrency)

    def submit(self, coro_factory: Callable) -> str:
        job_id = str(uuid.uuid4())
        job = Job(job_id, coro_factory)
        self._jobs[job_id] = job
        job._task = asyncio.ensure_future(self._run_with_sem(job))
        return job_id

    async def _run_with_sem(self, job: Job) -> None:
        async with self._sem:
            await job.run()

    def status(self, job_id: str) -> Dict[str, Any]:
        job = self._jobs.get(job_id)
        if job is None:
            raise KeyError(f"Job not found: {job_id}")
        return job.to_dict()

    async def wait(self, job_id: str, timeout: float = 90.0) -> Dict[str, Any]:
        job = self._jobs.get(job_id)
        if job is None:
            raise KeyError(f"Job not found: {job_id}")
        if job._task is not None:
            try:
                await asyncio.wait_for(job._task, timeout=timeout)
            except asyncio.TimeoutError:
                pass
        return job.to_dict()

    def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if job is None:
            return False
        return job.cancel()

    def cleanup(self, max_age_s: float = 3600) -> int:
        now = time.time()
        to_remove = [
            jid for jid, j in self._jobs.items()
            if j.state in _TERMINAL and j.completed_at and (now - j.completed_at) > max_age_s
        ]
        for jid in to_remove:
            del self._jobs[jid]
        return len(to_remove)
