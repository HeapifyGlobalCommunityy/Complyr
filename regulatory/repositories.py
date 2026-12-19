from __future__ import annotations

from threading import RLock

from regulatory.models import AuditEvent, IngestionJob, Obligation, Regulation, RegulationClause


class InMemoryRegulationRepo:
    """Tenant-scoped local repository; regulation content is copied per tenant initially."""

    def __init__(self):
        self._lock = RLock()
        self._regulations: dict[tuple[str, str], Regulation] = {}
        self._clauses: dict[tuple[str, str], list[RegulationClause]] = {}
        self._obligations: dict[tuple[str, str], list[Obligation]] = {}

    def save_regulation(self, tenant_id: str, regulation: Regulation) -> None:
        with self._lock:
            self._regulations[(tenant_id, regulation.id)] = regulation.model_copy(deep=True)

    def get_regulation(self, tenant_id: str, regulation_id: str) -> Regulation | None:
        with self._lock:
            item = self._regulations.get((tenant_id, regulation_id))
            return item.model_copy(deep=True) if item else None

    def list_regulations(self, tenant_id: str) -> list[Regulation]:
        with self._lock:
            return [value.model_copy(deep=True) for (owner, _), value in self._regulations.items() if owner == tenant_id]

    def save_clause(self, tenant_id: str, clause: RegulationClause) -> None:
        with self._lock:
            key = (tenant_id, clause.regulation_id)
            clauses = self._clauses.setdefault(key, [])
            clauses[:] = [item for item in clauses if item.id != clause.id]
            clauses.append(clause.model_copy(deep=True))

    def list_clauses(self, tenant_id: str, regulation_id: str) -> list[RegulationClause] | None:
        with self._lock:
            if (tenant_id, regulation_id) not in self._regulations:
                return None
            return [item.model_copy(deep=True) for item in self._clauses.get((tenant_id, regulation_id), [])]

    def save_obligation(self, tenant_id: str, obligation: Obligation) -> None:
        with self._lock:
            key = (tenant_id, obligation.regulation_id)
            records = self._obligations.setdefault(key, [])
            records[:] = [item for item in records if item.id != obligation.id]
            records.append(obligation.model_copy(deep=True))

    def list_obligations(self, tenant_id: str, regulation_id: str) -> list[Obligation]:
        with self._lock:
            return [item.model_copy(deep=True) for item in self._obligations.get((tenant_id, regulation_id), [])]

    def list_all_obligations(self, tenant_id: str) -> list[Obligation]:
        with self._lock:
            return [item.model_copy(deep=True) for (owner, _), records in self._obligations.items()
                    if owner == tenant_id for item in records]


class InMemoryJobRepo:
    def __init__(self):
        self._lock = RLock()
        self._jobs: dict[str, IngestionJob] = {}
        self._idempotency: dict[tuple[str, str], str] = {}

    def save_job(self, job: IngestionJob) -> None:
        with self._lock:
            self._jobs[job.job_id] = job.model_copy(deep=True)
            if job.idempotency_key:
                self._idempotency[(job.tenant_id, job.idempotency_key)] = job.job_id

    def get_job(self, tenant_id: str, job_id: str) -> IngestionJob | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.model_copy(deep=True) if job and job.tenant_id == tenant_id else None

    def get_by_idempotency_key(self, tenant_id: str, key: str) -> IngestionJob | None:
        with self._lock:
            job_id = self._idempotency.get((tenant_id, key))
            job = self._jobs.get(job_id) if job_id else None
            return job.model_copy(deep=True) if job else None

    def list_jobs(self, tenant_id: str) -> list[IngestionJob]:
        with self._lock:
            return [job.model_copy(deep=True) for job in self._jobs.values() if job.tenant_id == tenant_id]


class InMemoryAuditRepo:
    def __init__(self):
        self._lock = RLock()
        self._events: list[AuditEvent] = []

    def append(self, event: AuditEvent) -> None:
        with self._lock:
            self._events.append(event.model_copy(deep=True))

    def list_events(self, tenant_id: str) -> list[AuditEvent]:
        with self._lock:
            return [event.model_copy(deep=True) for event in self._events if event.tenant_id == tenant_id]


class InMemoryProfileRepo:
    def __init__(self):
        self._profiles: dict[str, dict] = {}

    def set_profile(self, tenant_id: str, profile: dict) -> None:
        self._profiles[tenant_id] = dict(profile)

    def get_profile(self, tenant_id: str) -> dict | None:
        value = self._profiles.get(tenant_id)
        return dict(value) if value else None


class InMemoryAssessmentRepo:
    def __init__(self):
        self._lock = RLock()
        self._results: dict[tuple[str, str], dict] = {}

    def save(self, tenant_id: str, result: dict) -> None:
        with self._lock:
            self._results[(tenant_id, result["check_id"])] = dict(result)

    def get(self, tenant_id: str, check_id: str) -> dict | None:
        with self._lock:
            result = self._results.get((tenant_id, check_id))
            return dict(result) if result else None

    def list(self, tenant_id: str) -> list[dict]:
        with self._lock:
            return [dict(result) for (owner, _), result in self._results.items() if owner == tenant_id]
