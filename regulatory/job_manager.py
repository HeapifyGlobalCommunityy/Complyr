from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from regulatory.models import Job, JobStatus, JobType


class InMemoryJobManager:
    """Small process-local task manager with explicit wait/run hooks for offline tests."""

    def __init__(self):
        self._jobs: dict[str, Job] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._lock = asyncio.Lock()

    async def submit(self, tenant_id: str, job_type: JobType, handler: Callable[[Job], Awaitable[str | None]]) -> Job:
        job = Job(job_id=f"job_{__import__('uuid').uuid4().hex[:12]}",
                  tenant_id=tenant_id, job_type=job_type)
        async with self._lock:
            self._jobs[job.job_id] = job
        task = asyncio.create_task(self._run(job.job_id, handler))
        self._tasks[job.job_id] = task
        return job.model_copy(deep=True)

    async def _run(self, job_id: str, handler: Callable[[Job], Awaitable[str | None]]) -> None:
        job = self._jobs[job_id]
        job.status = JobStatus.running
        job.started_at = datetime.now(timezone.utc)
        try:
            job.result_id = await handler(job)
            job.status = JobStatus.succeeded
        except Exception as exc:
            job.status = JobStatus.failed
            job.error = "Job could not be completed"
        finally:
            job.completed_at = datetime.now(timezone.utc)

    def get(self, tenant_id: str, job_id: str) -> Job | None:
        job = self._jobs.get(job_id)
        return job.model_copy(deep=True) if job and job.tenant_id == tenant_id else None

    def list(self, tenant_id: str) -> list[Job]:
        return [job.model_copy(deep=True) for job in self._jobs.values() if job.tenant_id == tenant_id]

    async def wait(self, job_id: str) -> Job | None:
        task = self._tasks.get(job_id)
        if task:
            await task
        return self._jobs.get(job_id)

    async def run_pending(self, job_id: str) -> Job | None:
        """Deterministic hook used by tests and local operators to await a job."""
        return await self.wait(job_id)
