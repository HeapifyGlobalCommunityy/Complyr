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

    async def submit_check(self, tenant_id, request, service):
        """Retain the offline test manager; production persists this request."""
        async def execute(job):
            result = await service.check(tenant_id, request)
            return result.check_id

        return await self.submit(tenant_id, JobType.compliance_check, execute)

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


class PostgresJobManager:
    """PostgreSQL is the queue of record; Celery messages are wake-up hints only.

    Leases last ten minutes, longer than the configured 180-second Celery hard
    limit. Beat recovers unnotified requests and jobs left by killed workers.
    """

    def __init__(self, session_factory=None, notifier=None):
        from regulatory.pg_repositories import _get_session_factory

        self._sf = _get_session_factory(session_factory)
        self._notifier = notifier

    async def submit_check(self, tenant_id, request, service=None):
        from uuid import uuid4
        from regulatory.orm_models import RegBackgroundJobRecord

        job = Job(job_id=f"job_{uuid4().hex}", tenant_id=tenant_id,
                  job_type=JobType.compliance_check)
        with self._sf() as session:
            session.add(RegBackgroundJobRecord(
                job_id=job.job_id, tenant_id=tenant_id, status=job.status.value,
                request_json=request.model_dump(mode="json"),
                payload_json=job.model_dump(mode="json"), attempts=0,
                created_at=job.created_at,
            ))
            session.commit()
        try:
            if self._notifier:
                self._notifier()
            else:
                from app.celery_app import celery_app
                celery_app.send_task("app.tasks.run_background_check_task", retry=False)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Job persisted; periodic dispatch will retry")
        return job

    def get(self, tenant_id, job_id):
        from regulatory.orm_models import RegBackgroundJobRecord

        with self._sf() as session:
            row = session.get(RegBackgroundJobRecord, job_id)
            return Job.model_validate(row.payload_json) if row and row.tenant_id == tenant_id else None

    def list(self, tenant_id):
        from sqlalchemy import select
        from regulatory.orm_models import RegBackgroundJobRecord

        with self._sf() as session:
            rows = session.scalars(select(RegBackgroundJobRecord).where(
                RegBackgroundJobRecord.tenant_id == tenant_id
            ).order_by(RegBackgroundJobRecord.created_at)).all()
            return [Job.model_validate(row.payload_json) for row in rows]

    def claim(self):
        from datetime import timedelta
        from uuid import uuid4
        from sqlalchemy import and_, func, or_, select
        from regulatory.orm_models import RegBackgroundJobRecord as Record

        with self._sf() as session:
            # PostgreSQL row locking prevents two replicas claiming the same job.
            row = session.scalar(select(Record).where(or_(
                Record.status == "queued",
                and_(Record.status == "running", Record.lease_until <= func.now()),
            )).order_by(Record.created_at).with_for_update(skip_locked=True).limit(1))
            if row is None:
                return None
            now = session.scalar(select(func.now()))
            job = Job.model_validate(row.payload_json)
            job.status = JobStatus.running
            job.started_at = job.started_at or now
            job.current_stage = "assessment"
            job.progress = {"assessment": 25, "verification": 0, "persistence": 0}
            row.status = "running"
            row.lease_token = uuid4().hex
            row.lease_until = now + timedelta(minutes=10)
            row.attempts += 1
            row.payload_json = job.model_dump(mode="json")
            token, request_json = row.lease_token, dict(row.request_json)
            session.commit()
            return job, token, request_json

    def finish(self, job, token):
        from sqlalchemy import update
        from regulatory.orm_models import RegBackgroundJobRecord as Record

        with self._sf() as session:
            changed = session.execute(update(Record).where(
                Record.job_id == job.job_id, Record.tenant_id == job.tenant_id,
                Record.status == "running", Record.lease_token == token,
            ).values(status=job.status.value, payload_json=job.model_dump(mode="json"),
                     lease_token=None, lease_until=None)).rowcount
            session.commit()
            return changed == 1

    async def run_one(self, service):
        from compliance.models import ComplianceCheckRequest

        claimed = self.claim()
        if claimed is None:
            return False
        job, token, request_json = claimed
        try:
            # Stable result identity makes replay after result persistence safe.
            result = await service.check(job.tenant_id, ComplianceCheckRequest.model_validate(request_json),
                                         check_id=f"check_{job.job_id}")
            job.result_id = result.check_id
            job.status = JobStatus.succeeded
            job.current_stage = "persistence"
            job.progress = {"assessment": 100, "verification": 100, "persistence": 100}
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Background check failed job_id=%s", job.job_id)
            job.status = JobStatus.failed
            job.error = "Job could not be completed"
        job.completed_at = datetime.now(timezone.utc)
        self.finish(job, token)
        return True
