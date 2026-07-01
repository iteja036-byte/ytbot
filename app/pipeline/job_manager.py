"""Enterprise-grade execution manager for AI video generation jobs.

The :class:`JobManager` sits **above** the :class:`Pipeline`. It is the
lifecycle owner of a single execution of an end-to-end video creation
workflow. It does not know what a stage is, how the pipeline is wired,
or where the resulting video ends up. Its only concerns are:

* creating and uniquely identifying jobs,
* tracking the lifecycle of each job (``CREATED`` -> ... -> ``COMPLETED``),
* queueing jobs for execution (today in-memory, tomorrow Redis/Kafka),
* starting, pausing, resuming, cancelling, and retrying jobs,
* publishing lifecycle events to an event bus,
* exposing job state and aggregate metrics.

The manager is deliberately storage- and queue-agnostic. The
:class:`JobStore` and :class:`JobQueue` protocols let the same manager
drive an in-memory deployment today and a distributed deployment
tomorrow, with zero changes to the manager itself.

Design pillars
--------------
* **Inversion of control** - the manager receives its pipeline, store,
  queue, event bus, clock, and logger via the constructor. Nothing is
  instantiated inside its methods.
* **Thread-safety-ready** - all mutations route through the injected
  store and queue. The default :class:`InMemoryJobStore` and
  :class:`InMemoryJobQueue` use a re-entrant lock so the manager is
  safe to share across threads in the in-memory case.
* **Single source of truth** - the canonical job record lives in the
  store. Every manager operation reads the latest record, mutates a
  copy, and writes it back. No hidden caches.
* **State-machine-driven** - :data:`VALID_TRANSITIONS` is the only
  place that defines which lifecycle moves are legal. Anything else
  raises :class:`InvalidJobStateError`.
* **Event-first observability** - every lifecycle change publishes a
  typed event on the bus. Dashboards, alerts, and audit logs are
  consumers of those events; they are not hardcoded into the manager.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, runtime_checkable

# The job manager depends on the Pipeline ONLY for its public
# ``run(prompt, ...)`` entry point. The manager never inspects the
# pipeline's stage list, context shape, or internal helpers.
from app.pipeline.pipeline import (
    Pipeline,
    PipelineConfig,
    PipelineContext,
)

# Planner exceptions propagate through the pipeline; the manager
# re-raises them as :class:`JobExecutionError` so callers only ever
# deal with the manager's exception hierarchy.
from app.agents.planner import PlannerError

__all__ = [
    "JobManager",
    "JobManagerConfig",
    "Job",
    "JobStatus",
    "JobPriority",
    "JobProgress",
    "JobMetrics",
    "JobStore",
    "JobQueue",
    "JobEventBus",
    "JobEvent",
    "JobEventType",
    "JobManagerError",
    "JobNotFoundError",
    "JobExecutionError",
    "JobCancellationError",
    "InvalidJobStateError",
    "InMemoryJobStore",
    "InMemoryJobQueue",
    "NullJobEventBus",
    "SystemClock",
    "build_default_clock",
]


_LOG = logging.getLogger("app.pipeline.job_manager")


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


class JobStatus(str, Enum):
    """Lifecycle states for a :class:`Job`."""

    CREATED = "created"
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    def is_terminal(self) -> bool:
        return self in _TERMINAL_STATUSES


class JobPriority(int, Enum):
    """Job priority. Higher value => higher priority."""

    LOW = 0
    NORMAL = 1
    HIGH = 2
    URGENT = 3


_TERMINAL_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}
)


#: The only legal lifecycle transitions. Any move not listed here
#: raises :class:`InvalidJobStateError`.
VALID_TRANSITIONS: Mapping[JobStatus, frozenset[JobStatus]] = {
    JobStatus.CREATED: frozenset({JobStatus.QUEUED, JobStatus.CANCELLED}),
    JobStatus.QUEUED: frozenset(
        {JobStatus.RUNNING, JobStatus.CANCELLED}
    ),
    JobStatus.RUNNING: frozenset(
        {
            JobStatus.PAUSED,
            JobStatus.COMPLETED,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
        }
    ),
    JobStatus.PAUSED: frozenset(
        {JobStatus.RUNNING, JobStatus.CANCELLED, JobStatus.FAILED}
    ),
    JobStatus.COMPLETED: frozenset(),  # terminal
    JobStatus.FAILED: frozenset(
        {JobStatus.QUEUED}  # only allowed transition is retry -> QUEUED
    ),
    JobStatus.CANCELLED: frozenset(),  # terminal
}


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class JobManagerError(Exception):
    """Base class for all JobManager-level errors."""


class JobNotFoundError(JobManagerError, KeyError):
    """The requested job id does not exist in the store."""

    def __init__(self, job_id: str) -> None:
        super().__init__(f"Job not found: {job_id}")
        self.job_id = job_id


class JobExecutionError(JobManagerError):
    """The pipeline raised while running the job. The original
    exception is preserved as ``cause``.
    """

    def __init__(
        self,
        message: str,
        *,
        job_id: str,
        cause: BaseException | None = None,
    ) -> None:
        super().__init__(message)
        self.job_id = job_id
        self.cause = cause

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return f"[{self.job_id}] {super().__str__()}"


class JobCancellationError(JobManagerError):
    """A job could not be cancelled in its current state."""


class InvalidJobStateError(JobManagerError, ValueError):
    """A lifecycle transition was attempted that is not allowed."""


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class JobManagerConfig:
    """Static configuration for a :class:`JobManager` instance."""

    pipeline_config: PipelineConfig = field(default_factory=PipelineConfig)
    max_retries: int = 2
    workspace_dir: Path | None = None
    default_priority: JobPriority = JobPriority.NORMAL

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise JobManagerError(
                f"max_retries must be >= 0, got {self.max_retries}"
            )
        if self.workspace_dir is not None:
            object.__setattr__(
                self, "workspace_dir", Path(self.workspace_dir).expanduser()
            )


# ---------------------------------------------------------------------------
# Job model
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class JobProgress:
    """Lightweight progress snapshot for a running job."""

    current_stage: str | None = None
    completed_stages: tuple[str, ...] = ()
    total_stages: int | None = None

    @property
    def percent(self) -> float:
        if not self.total_stages:
            return 0.0
        return min(100.0, (len(self.completed_stages) / self.total_stages) * 100.0)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Job:
    """The canonical job record.

    Only :class:`JobManager` is expected to construct or mutate jobs.
    """

    # --- Identity --------------------------------------------------------
    id: str

    # --- Input -----------------------------------------------------------
    prompt: str
    priority: JobPriority

    # --- Lifecycle -------------------------------------------------------
    status: JobStatus
    created_at: str
    updated_at: str

    # --- Runtime timestamps (None until reached) ------------------------
    queued_at: str | None = None
    started_at: str | None = None
    paused_at: str | None = None
    finished_at: str | None = None

    # --- Progress --------------------------------------------------------
    progress: JobProgress = field(default_factory=JobProgress)
    current_stage: str | None = None

    # --- Retry / error state --------------------------------------------
    retry_count: int = 0
    max_retries: int = 0
    last_error: str | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    # --- Execution artifacts --------------------------------------------
    pipeline_context: PipelineContext | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    # ----- Serialization -------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        data["priority"] = int(self.priority)
        data["progress"] = self.progress.to_dict()
        data["pipeline_context"] = (
            self.pipeline_context.to_dict()
            if self.pipeline_context is not None
            else None
        )
        return data


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class JobMetrics:
    """Aggregate metrics for a :class:`JobManager` instance."""

    created: int = 0
    completed: int = 0
    failed: int = 0
    cancelled: int = 0
    retried: int = 0
    total_execution_time_ms: int = 0
    total_queue_wait_ms: int = 0
    in_flight: int = 0

    def snapshot(self) -> dict[str, int]:
        return {
            "created": self.created,
            "completed": self.completed,
            "failed": self.failed,
            "cancelled": self.cancelled,
            "retried": self.retried,
            "in_flight": self.in_flight,
            "total_execution_time_ms": self.total_execution_time_ms,
            "total_queue_wait_ms": self.total_queue_wait_ms,
            "average_execution_time_ms": self._avg(
                self.total_execution_time_ms, self.completed
            ),
            "average_queue_wait_ms": self._avg(
                self.total_queue_wait_ms, self.completed
            ),
        }

    @staticmethod
    def _avg(total: int, n: int) -> int:
        return int(total / n) if n else 0


# ---------------------------------------------------------------------------
# Protocols
# ---------------------------------------------------------------------------


@runtime_checkable
class JobStore(Protocol):
    """Persistence boundary for :class:`Job` records.

    The default implementation is in-memory. A future implementation
    could back onto Redis, Postgres, or DynamoDB.
    """

    def save(self, job: Job) -> None: ...
    def get(self, job_id: str) -> Job: ...
    def try_get(self, job_id: str) -> Job | None: ...
    def list(
        self,
        *,
        status: JobStatus | None = None,
        limit: int | None = None,
    ) -> list[Job]: ...
    def delete(self, job_id: str) -> None: ...


@runtime_checkable
class JobQueue(Protocol):
    """Queue boundary for jobs waiting to be picked up by a worker.

    The default is an in-memory priority queue. A future
    implementation could back onto Celery, RabbitMQ, SQS, or Kafka.
    """

    def enqueue(self, job: Job) -> None: ...
    def dequeue(self) -> Job | None: ...
    def remove(self, job_id: str) -> None: ...
    def size(self) -> int: ...


@runtime_checkable
class JobEventBus(Protocol):
    """Publish/subscribe boundary for job lifecycle events."""

    def publish(self, event: "JobEvent") -> None: ...


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


class JobEventType(str, Enum):
    """The full set of lifecycle events the manager emits."""

    JOB_CREATED = "job_created"
    JOB_QUEUED = "job_queued"
    JOB_STARTED = "job_started"
    JOB_PAUSED = "job_paused"
    JOB_RESUMED = "job_resumed"
    JOB_COMPLETED = "job_completed"
    JOB_FAILED = "job_failed"
    JOB_CANCELLED = "job_cancelled"
    JOB_RETRIED = "job_retried"
    STAGE_STARTED = "stage_started"
    STAGE_COMPLETED = "stage_completed"


@dataclass(slots=True, frozen=True)
class JobEvent:
    """A single lifecycle event."""

    event_type: JobEventType
    job_id: str
    occurred_at: str
    data: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_type": self.event_type.value,
            "job_id": self.job_id,
            "occurred_at": self.occurred_at,
            "data": dict(self.data),
        }


# ---------------------------------------------------------------------------
# Clock
# ---------------------------------------------------------------------------


class SystemClock:
    """Wrapper around the system clock so tests can inject a fake."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def iso(self) -> str:
        return self.now().isoformat()

    def perf_counter(self) -> float:
        return time.perf_counter()


def build_default_clock() -> SystemClock:
    """Return the production clock."""
    return SystemClock()


# ---------------------------------------------------------------------------
# Default in-memory implementations
# ---------------------------------------------------------------------------


class InMemoryJobStore:
    """Thread-safe in-memory :class:`JobStore`.

    Backed by a dict plus an :class:`RLock`. Safe to share across
    threads within a single process.
    """

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()

    def save(self, job: Job) -> None:
        with self._lock:
            self._jobs[job.id] = job

    def get(self, job_id: str) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise JobNotFoundError(job_id)
        return job

    def try_get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(
        self,
        *,
        status: JobStatus | None = None,
        limit: int | None = None,
    ) -> list[Job]:
        with self._lock:
            jobs = list(self._jobs.values())
        if status is not None:
            jobs = [j for j in jobs if j.status == status]
        # Newest first - the canonical ordering for an audit log.
        jobs.sort(key=lambda j: j.created_at, reverse=True)
        if limit is not None:
            jobs = jobs[:limit]
        return jobs

    def delete(self, job_id: str) -> None:
        with self._lock:
            self._jobs.pop(job_id, None)


class InMemoryJobQueue:
    """Thread-safe priority queue.

    Ordering: (priority desc, enqueued_at asc, id asc) so that
    higher-priority jobs come out first and ties are FIFO.
    """

    def __init__(self) -> None:
        self._items: list[Job] = []
        self._lock = threading.RLock()
        self._counter = 0  # monotonic tie-breaker

    def enqueue(self, job: Job) -> None:
        with self._lock:
            self._counter += 1
            job = replace(job, metadata={
                **job.metadata, "_queue_seq": self._counter,
            })
            self._items.append(job)
            self._sort_locked()

    def dequeue(self) -> Job | None:
        with self._lock:
            if not self._items:
                return None
            return self._items.pop(0)

    def remove(self, job_id: str) -> None:
        with self._lock:
            self._items = [j for j in self._items if j.id != job_id]

    def size(self) -> int:
        with self._lock:
            return len(self._items)

    def _sort_locked(self) -> None:
        self._items.sort(
            key=lambda j: (
                -int(j.priority),
                int(j.metadata.get("_queue_seq", 0)),
                j.id,
            )
        )


class NullJobEventBus:
    """Default no-op event bus. Used when observability is not wired."""

    def publish(self, event: JobEvent) -> None:  # noqa: D401
        """Discard the event."""
        return None


# ---------------------------------------------------------------------------
# JobManager
# ---------------------------------------------------------------------------


class JobManager:
    """The execution manager.

    Owns the lifecycle of :class:`Job` records. Delegates the actual
    work to an injected :class:`Pipeline`. Never knows what a stage is
    or how the pipeline is wired.
    """

    def __init__(
        self,
        pipeline: Pipeline,
        *,
        config: JobManagerConfig | None = None,
        store: JobStore | None = None,
        queue: JobQueue | None = None,
        event_bus: JobEventBus | None = None,
        clock: SystemClock | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        if pipeline is None:
            raise JobManagerError("JobManager requires a Pipeline instance")
        self._pipeline = pipeline
        self._config = config or JobManagerConfig()
        self._store: JobStore = store or InMemoryJobStore()
        self._queue: JobQueue = queue or InMemoryJobQueue()
        self._events: JobEventBus = event_bus or NullJobEventBus()
        self._clock = clock or build_default_clock()
        self._log = logger or _LOG
        self._metrics = JobMetrics()
        self._metrics_lock = threading.Lock()
        self._log.debug(
            "JobManager initialised max_retries=%d default_priority=%s",
            self._config.max_retries, self._config.default_priority,
        )

    # ----- Properties ----------------------------------------------------

    @property
    def config(self) -> JobManagerConfig:
        return self._config

    @property
    def pipeline(self) -> Pipeline:
        return self._pipeline

    @property
    def store(self) -> JobStore:
        return self._store

    @property
    def queue(self) -> JobQueue:
        return self._queue

    @property
    def event_bus(self) -> JobEventBus:
        return self._events

    # ----- Public API ----------------------------------------------------

    def create_job(
        self,
        prompt: str,
        *,
        priority: JobPriority | None = None,
        max_retries: int | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> Job:
        """Create a new job in the ``CREATED`` state."""
        if not isinstance(prompt, str) or not prompt.strip():
            raise JobManagerError("Job prompt must be a non-empty string")

        job_id = self._new_job_id()
        now = self._clock.iso()
        job = Job(
            id=job_id,
            prompt=prompt.strip(),
            priority=priority or self._config.default_priority,
            status=JobStatus.CREATED,
            created_at=now,
            updated_at=now,
            max_retries=(
                max_retries
                if max_retries is not None
                else self._config.max_retries
            ),
            metadata=dict(metadata or {}),
        )
        self._store.save(job)
        self._bump_metric("created")
        self._log.info(
            "job.created id=%s priority=%s max_retries=%d prompt_len=%d",
            job_id, int(job.priority), job.max_retries, len(prompt),
        )
        self._emit(JobEventType.JOB_CREATED, job_id, {
            "priority": int(job.priority),
            "max_retries": job.max_retries,
        })
        return job

    def enqueue_job(self, job_id: str) -> Job:
        """Move a job from ``CREATED`` (or ``FAILED`` retry path) to
        ``QUEUED`` and add it to the queue.
        """
        job = self._require_job(job_id)
        job = self._transition(job, JobStatus.QUEUED, set_queued_at=True)
        self._store.save(job)
        self._queue.enqueue(job)
        self._log.info("job.queued id=%s", job_id)
        self._emit(JobEventType.JOB_QUEUED, job_id, {
            "queue_size": self._queue.size(),
        })
        return job

    def start_job(self, job_id: str) -> Job:
        """Start a job. If the job is not yet queued, this also enqueues
        and dequeues it. If it is in flight, this is a no-op state
        touch.
        """
        job = self._require_job(job_id)
        if job.status == JobStatus.CREATED:
            job = self.enqueue_job(job_id)
        if job.status == JobStatus.QUEUED:
            # Pull from the queue so the queue size stays accurate.
            dequeued = self._queue.dequeue()
            if dequeued is not None and dequeued.id != job_id:
                # Re-queue the unrelated job and proceed.
                self._queue.enqueue(dequeued)
        job = self._transition(job, JobStatus.RUNNING, set_started_at=True)
        self._store.save(job)
        self._bump_metric("in_flight", +1)
        self._log.info("job.started id=%s", job_id)
        self._emit(JobEventType.JOB_STARTED, job_id, {})
        return self._execute(job)

    def pause_job(self, job_id: str) -> Job:
        """Pause a ``RUNNING`` job. The job is recorded as ``PAUSED``;
        the actual underlying pipeline is not interrupted (the manager
        does not own stage-level execution). Resuming re-issues the
        pipeline with the same context.
        """
        job = self._require_job(job_id)
        if job.status != JobStatus.RUNNING:
            raise JobCancellationError(
                f"Job {job_id!r} is not running (status={job.status.value})"
            )
        job = self._transition(
            job, JobStatus.PAUSED, set_paused_at=True, bump_inflight=-1,
        )
        self._store.save(job)
        self._log.info("job.paused id=%s current_stage=%s",
                       job_id, job.current_stage)
        self._emit(JobEventType.JOB_PAUSED, job_id, {
            "current_stage": job.current_stage,
        })
        return job

    def resume_job(self, job_id: str) -> Job:
        """Resume a ``PAUSED`` job."""
        job = self._require_job(job_id)
        if job.status != JobStatus.PAUSED:
            raise JobManagerError(
                f"Job {job_id!r} is not paused (status={job.status.value})"
            )
        # Re-queue and start. The pipeline will re-execute with
        # start_stage set to the previously-running stage so we don't
        # redo work.
        start_stage = job.current_stage
        self._log.info(
            "job.resumed id=%s restart_stage=%s", job_id, start_stage,
        )
        self._emit(JobEventType.JOB_RESUMED, job_id, {
            "restart_stage": start_stage,
        })
        job = self._transition(job, JobStatus.QUEUED)
        self._store.save(job)
        self._queue.enqueue(job)
        # Re-enter start_job but pass through the desired start_stage.
        return self._execute(job, start_stage=start_stage, is_resume=True)

    def cancel_job(self, job_id: str) -> Job:
        """Cancel a job. Allowed from any non-terminal state."""
        job = self._require_job(job_id)
        if job.status.is_terminal():
            raise JobCancellationError(
                f"Job {job_id!r} is already {job.status.value}"
            )
        previous = job.status
        if previous == JobStatus.QUEUED:
            # Make sure it is not still in the queue.
            self._queue.remove(job_id)
        was_in_flight = previous == JobStatus.RUNNING
        job = self._transition(
            job, JobStatus.CANCELLED,
            set_finished_at=True,
            bump_inflight=-1 if was_in_flight else 0,
        )
        self._store.save(job)
        if was_in_flight:
            self._bump_metric("in_flight", -1)
        self._bump_metric("cancelled")
        self._log.info("job.cancelled id=%s previous_status=%s",
                       job_id, previous.value)
        self._emit(JobEventType.JOB_CANCELLED, job_id, {
            "previous_status": previous.value,
        })
        return job

    def retry_job(self, job_id: str) -> Job:
        """Retry a ``FAILED`` job. No-op if the job is not failed."""
        job = self._require_job(job_id)
        if job.status != JobStatus.FAILED:
            raise JobManagerError(
                f"Job {job_id!r} cannot be retried "
                f"(status={job.status.value})"
            )
        if job.retry_count >= job.max_retries:
            raise JobManagerError(
                f"Job {job_id!r} has exhausted its retries "
                f"({job.retry_count}/{job.max_retries})"
            )
        retry_count = job.retry_count + 1
        job = replace(
            job,
            retry_count=retry_count,
            updated_at=self._clock.iso(),
            last_error=None,
            status=JobStatus.QUEUED,
            warnings=[
                *job.warnings,
                f"retry {retry_count}/{job.max_retries}",
            ],
        )
        self._store.save(job)
        self._queue.enqueue(job)
        self._bump_metric("retried")
        self._log.info(
            "job.retried id=%s retry=%d/%d", job_id, retry_count, job.max_retries,
        )
        self._emit(JobEventType.JOB_RETRIED, job_id, {
            "retry_count": retry_count,
            "max_retries": job.max_retries,
        })
        return self._execute(job)

    def get_job(self, job_id: str) -> Job:
        """Return the canonical record for a job."""
        return self._require_job(job_id)

    def list_jobs(
        self,
        *,
        status: JobStatus | None = None,
        limit: int | None = None,
    ) -> list[Job]:
        return self._store.list(status=status, limit=limit)

    def get_metrics(self) -> dict[str, int]:
        """Return a snapshot of aggregate metrics."""
        with self._metrics_lock:
            return self._metrics.snapshot()

    # ----- Internals -----------------------------------------------------

    def _execute(
        self,
        job: Job,
        *,
        start_stage: str | None = None,
        is_resume: bool = False,
    ) -> Job:
        """Run the pipeline and update the job record."""
        queue_wait_ms = self._queue_wait_ms(job)
        self._add_metric("total_queue_wait_ms", queue_wait_ms)

        t0 = self._clock.perf_counter()
        try:
            context = self._pipeline.run(
                job.prompt,
                start_stage=start_stage,
                resume=is_resume,
            )
        except PlannerError as exc:
            return self._mark_failed(job, exc)
        except Exception as exc:  # noqa: BLE001 - we rewrap
            return self._mark_failed(job, exc)
        execution_ms = int((self._clock.perf_counter() - t0) * 1000)
        return self._mark_completed(job, context, execution_ms)

    def _mark_completed(
        self,
        job: Job,
        context: PipelineContext,
        execution_ms: int,
    ) -> Job:
        progress = self._build_progress(context)
        job = replace(
            job,
            status=JobStatus.COMPLETED,
            updated_at=self._clock.iso(),
            finished_at=self._clock.iso(),
            pipeline_context=context,
            progress=progress,
            current_stage=None,
            warnings=[*job.warnings, *context.warnings],
            errors=[*job.errors, *context.errors],
        )
        self._store.save(job)
        self._bump_metric("in_flight", -1)
        self._bump_metric("completed")
        self._add_metric("total_execution_time_ms", execution_ms)
        self._log.info(
            "job.completed id=%s duration_ms=%d completed_stages=%d",
            job.id, execution_ms, len(progress.completed_stages),
        )
        self._emit(JobEventType.JOB_COMPLETED, job.id, {
            "duration_ms": execution_ms,
            "completed_stages": list(progress.completed_stages),
            "warnings": len(context.warnings),
            "errors": len(context.errors),
        })
        return job

    def _mark_failed(self, job: Job, exc: BaseException) -> Job:
        err = f"{type(exc).__name__}: {exc}"
        job = replace(
            job,
            status=JobStatus.FAILED,
            updated_at=self._clock.iso(),
            finished_at=self._clock.iso(),
            last_error=err,
            errors=[*job.errors, err],
        )
        self._store.save(job)
        self._bump_metric("in_flight", -1)
        self._bump_metric("failed")
        self._log.error(
            "job.failed id=%s retry_count=%d max_retries=%d error=%s",
            job.id, job.retry_count, job.max_retries, err,
        )
        self._emit(JobEventType.JOB_FAILED, job.id, {
            "error": err,
            "retry_count": job.retry_count,
            "max_retries": job.max_retries,
        })
        if isinstance(exc, PlannerError):
            raise JobExecutionError(
                f"Planner failed for job {job.id}: {exc}",
                job_id=job.id,
                cause=exc,
            ) from exc
        raise JobExecutionError(
            f"Pipeline failed for job {job.id}: {exc}",
            job_id=job.id,
            cause=exc,
        ) from exc

    def _build_progress(self, context: PipelineContext) -> JobProgress:
        return JobProgress(
            current_stage=context.current_stage,
            completed_stages=tuple(context.completed_stages),
            total_stages=len(self._pipeline.stages),
        )

    def _queue_wait_ms(self, job: Job) -> int:
        if not job.queued_at or not job.started_at:
            return 0
        try:
            t_queue = datetime.fromisoformat(job.queued_at)
            t_start = datetime.fromisoformat(job.started_at)
        except ValueError:
            return 0
        return max(0, int((t_start - t_queue).total_seconds() * 1000))

    def _require_job(self, job_id: str) -> Job:
        job = self._store.try_get(job_id)
        if job is None:
            raise JobNotFoundError(job_id)
        return job

    def _transition(
        self,
        job: Job,
        target: JobStatus,
        *,
        set_queued_at: bool = False,
        set_started_at: bool = False,
        set_paused_at: bool = False,
        set_finished_at: bool = False,
        bump_inflight: int = 0,
    ) -> Job:
        if not _is_legal_transition(job.status, target):
            raise InvalidJobStateError(
                f"Illegal transition for job {job.id!r}: "
                f"{job.status.value} -> {target.value}"
            )
        now = self._clock.iso()
        new_job = replace(
            job,
            status=target,
            updated_at=now,
            queued_at=job.queued_at if not set_queued_at else now,
            started_at=job.started_at if not set_started_at else now,
            paused_at=job.paused_at if not set_paused_at else now,
            finished_at=job.finished_at if not set_finished_at else now,
        )
        if bump_inflight:
            self._bump_metric("in_flight", bump_inflight)
        return new_job

    def _bump_metric(self, name: str, delta: int = 1) -> None:
        with self._metrics_lock:
            current = getattr(self._metrics, name)
            setattr(self._metrics, name, current + delta)

    def _add_metric(self, name: str, value: int) -> None:
        with self._metrics_lock:
            current = getattr(self._metrics, name)
            setattr(self._metrics, name, current + value)

    def _emit(
        self,
        event_type: JobEventType,
        job_id: str,
        data: Mapping[str, Any],
    ) -> None:
        event = JobEvent(
            event_type=event_type,
            job_id=job_id,
            occurred_at=self._clock.iso(),
            data=dict(data),
        )
        try:
            self._events.publish(event)
        except Exception:  # noqa: BLE001 - defensive
            # A faulty event bus must never break job execution.
            self._log.exception(
                "event.publish_failed type=%s id=%s", event_type.value, job_id,
            )

    def _new_job_id(self) -> str:
        return f"job_{uuid.uuid4().hex}"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _is_legal_transition(
    current: JobStatus, target: JobStatus
) -> bool:
    return target in VALID_TRANSITIONS.get(current, frozenset())
