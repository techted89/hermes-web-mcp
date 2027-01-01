"""Async background job manager for vision tasks."""

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class VisionJob:
    job_id: str
    status: str = "pending"  # pending, running, completed, failed, cancelled
    provider: Optional[str] = None
    model: Optional[str] = None
    submitted_at: float = field(default_factory=time.time)
    completed_at: Optional[float] = None
    result: Optional[Any] = None
    error: Optional[str] = None
    progress_note: str = ""
    elapsed_ms: int = 0
    _task: Optional[asyncio.Task] = field(default=None, repr=False)


class VisionJobManager:
    def __init__(self, max_concurrency: int = 4):
        self._jobs: Dict[str, VisionJob] = {}
        self._sem = asyncio.Semaphore(max_concurrency)

    def submit(self, coro_factory, provider=None, model=None) -> str:
        job_id = str(uuid.uuid4())
        job = VisionJob(job_id=job_id, provider=provider, model=model, status="pending")
        self._jobs[job_id] = job

        async def _runner():
            job.status = "running"
            job.progress_note = "running"
            t0 = time.time()
            try:
                result = await coro_factory()
                job.result = result
                job.status = "completed"
                job.progress_note = "completed"
            except asyncio.CancelledError:
                job.status = "cancelled"
                job.progress_note = "cancelled"
                raise
            except Exception as e:
                job.error = str(e)
                job.status = "failed"
                job.progress_note = "failed"
            finally:
                job.completed_at = time.time()
                job.elapsed_ms = int((time.time() - t0) * 1000)

        async def _guarded():
            async with self._sem:
                await _runner()

        task = asyncio.create_task(_guarded())
        job._task = task
        return job_id

    def status(self, job_id: str) -> Optional[VisionJob]:
        return self._jobs.get(job_id)

    async def wait(self, job_ids: List[str], timeout: float = 90.0) -> Dict[str, VisionJob]:
        pending = [jid for jid in job_ids if jid in self._jobs]
        async def _wait_one(jid):
            job = self._jobs[jid]
            if job._task is not None:
                try:
                    await asyncio.wait_for(job._task, timeout=timeout)
                except asyncio.TimeoutError:
                    pass
                except Exception:
                    pass
            return jid
        await asyncio.gather(*[_wait_one(j) for j in pending], return_exceptions=True)
        return {jid: self._jobs[jid] for jid in job_ids if jid in self._jobs}

    def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or job._task is None:
            return False
        if not job._task.done():
            job._task.cancel()
            job.status = "cancelled"
            job.progress_note = "cancelled by user"
            return True
        return False

    def cleanup(self):
        done = [jid for jid, j in self._jobs.items() if j._task is not None and j._task.done()]
        for jid in done:
            # keep completed results but mark task None
            self._jobs[jid]._task = None


vision_job_manager = VisionJobManager()
