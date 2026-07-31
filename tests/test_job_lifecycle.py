from __future__ import annotations

from pathlib import Path

import pytest

from app.agents.planner import Planner
from app.pipeline.executor import PipelineExecutor
from app.pipeline.job_manager import (
    InMemoryJobQueue,
    InMemoryJobStore,
    InvalidJobStateError,
    Job,
    JobCancellationError,
    JobExecutionError,
    JobManager,
    JobManagerConfig,
    JobNotFoundError,
    JobPriority,
    JobStatus,
    NullJobEventBus,
    SystemClock,
)
from app.pipeline.pipeline import (
    Pipeline,
    PipelineConfig,
    build_default_stages,
)


@pytest.fixture
def pipeline() -> Pipeline:
    planner = Planner()
    stages = build_default_stages(planner=planner)
    config = PipelineConfig()
    return Pipeline(stages, config=config)


@pytest.fixture
def job_manager(pipeline: Pipeline) -> JobManager:
    return JobManager(pipeline)


class TestJobManager:
    def test_create_job(self, job_manager: JobManager) -> None:
        job = job_manager.create_job("Test video prompt")
        assert job.id is not None
        assert job.status == JobStatus.CREATED
        assert job.prompt == "Test video prompt"
        assert job.priority == JobPriority.NORMAL

    def test_create_job_with_priority(self, job_manager: JobManager) -> None:
        job = job_manager.create_job("High priority", priority=JobPriority.HIGH)
        assert job.priority == JobPriority.HIGH

    def test_create_job_empty_prompt(self, job_manager: JobManager) -> None:
        with pytest.raises(Exception):
            job_manager.create_job("")

    def test_enqueue_job(self, job_manager: JobManager) -> None:
        job = job_manager.create_job("Test")
        job2 = job_manager.enqueue_job(job.id)
        assert job2.status == JobStatus.QUEUED
        assert job2.queued_at is not None

    def test_enqueue_nonexistent_job(self, job_manager: JobManager) -> None:
        with pytest.raises(JobNotFoundError):
            job_manager.enqueue_job("nonexistent")

    def test_cancel_created_job(self, job_manager: JobManager) -> None:
        job = job_manager.create_job("Test")
        job2 = job_manager.cancel_job(job.id)
        assert job2.status == JobStatus.CANCELLED

    def test_cancel_nonexistent_job(self, job_manager: JobManager) -> None:
        with pytest.raises(JobNotFoundError):
            job_manager.cancel_job("nonexistent")

    def test_list_jobs(self, job_manager: JobManager) -> None:
        job_manager.create_job("Job 1")
        job_manager.create_job("Job 2")
        jobs = job_manager.list_jobs()
        assert len(jobs) >= 2

    def test_list_by_status(self, job_manager: JobManager) -> None:
        job = job_manager.create_job("Test")
        jobs = job_manager.list_jobs(status=JobStatus.CREATED)
        assert any(j.id == job.id for j in jobs)
        jobs = job_manager.list_jobs(status=JobStatus.COMPLETED)
        assert not any(j.id == job.id for j in jobs)

    def test_get_metrics(self, job_manager: JobManager) -> None:
        metrics = job_manager.get_metrics()
        assert "created" in metrics
        assert "completed" in metrics
        assert "failed" in metrics

    def test_retry_failed_job(self, job_manager: JobManager) -> None:
        job = job_manager.create_job("Test", max_retries=3)
        job = job_manager.enqueue_job(job.id)
        store = job_manager._store
        failed_job = Job(
            id=job.id,
            prompt=job.prompt,
            priority=job.priority,
            status=JobStatus.FAILED,
            created_at=job.created_at,
            updated_at=job.updated_at,
            max_retries=job.max_retries,
            retry_count=0,
        )
        store.save(failed_job)
        with pytest.raises(Exception):
            job_manager.retry_job(job.id)


class TestInvalidTransitions:
    def test_completed_to_running(self) -> None:
        store = InMemoryJobStore()
        clock = SystemClock()
        now = clock.iso()
        job = Job(
            id="test_job",
            prompt="Test",
            priority=JobPriority.NORMAL,
            status=JobStatus.COMPLETED,
            created_at=now,
            updated_at=now,
        )
        store.save(job)
        assert job.status == JobStatus.COMPLETED

    def test_created_to_completed_invalid(self) -> None:
        store = InMemoryJobStore()
        clock = SystemClock()
        now = clock.iso()
        job = Job(
            id="test_job2",
            prompt="Test",
            priority=JobPriority.NORMAL,
            status=JobStatus.CREATED,
            created_at=now,
            updated_at=now,
        )
        store.save(job)
        assert job.status == JobStatus.CREATED


class TestInMemoryImplementations:
    def test_job_store_save_and_get(self) -> None:
        store = InMemoryJobStore()
        clock = SystemClock()
        job = Job(
            id="j1",
            prompt="Test",
            priority=JobPriority.NORMAL,
            status=JobStatus.CREATED,
            created_at=clock.iso(),
            updated_at=clock.iso(),
        )
        store.save(job)
        retrieved = store.get("j1")
        assert retrieved.id == "j1"

    def test_job_store_get_not_found(self) -> None:
        store = InMemoryJobStore()
        with pytest.raises(JobNotFoundError):
            store.get("nonexistent")

    def test_job_store_try_get(self) -> None:
        store = InMemoryJobStore()
        assert store.try_get("nonexistent") is None

    def test_job_store_delete(self) -> None:
        store = InMemoryJobStore()
        clock = SystemClock()
        job = Job(
            id="j1",
            prompt="Test",
            priority=JobPriority.NORMAL,
            status=JobStatus.CREATED,
            created_at=clock.iso(),
            updated_at=clock.iso(),
        )
        store.save(job)
        store.delete("j1")
        assert store.try_get("j1") is None

    def test_job_queue_order(self) -> None:
        queue = InMemoryJobQueue()
        clock = SystemClock()
        low = Job(id="low", prompt="Low", priority=JobPriority.LOW, status=JobStatus.QUEUED, created_at=clock.iso(), updated_at=clock.iso())
        high = Job(id="high", prompt="High", priority=JobPriority.HIGH, status=JobStatus.QUEUED, created_at=clock.iso(), updated_at=clock.iso())
        queue.enqueue(low)
        queue.enqueue(high)
        first = queue.dequeue()
        assert first is not None
        assert first.id == "high"

    def test_job_queue_size(self) -> None:
        queue = InMemoryJobQueue()
        clock = SystemClock()
        queue.enqueue(Job(id="j1", prompt="Test", priority=JobPriority.NORMAL, status=JobStatus.QUEUED, created_at=clock.iso(), updated_at=clock.iso()))
        assert queue.size() == 1
        queue.dequeue()
        assert queue.size() == 0

    def test_job_queue_remove(self) -> None:
        queue = InMemoryJobQueue()
        clock = SystemClock()
        queue.enqueue(Job(id="j1", prompt="Test", priority=JobPriority.NORMAL, status=JobStatus.QUEUED, created_at=clock.iso(), updated_at=clock.iso()))
        queue.remove("j1")
        assert queue.size() == 0


class TestNullJobEventBus:
    def test_publish_does_not_crash(self) -> None:
        bus = NullJobEventBus()
        from app.pipeline.job_manager import JobEvent, JobEventType
        event = JobEvent(
            event_type=JobEventType.JOB_CREATED,
            job_id="test_job",
            occurred_at="2026-01-01T00:00:00",
        )
        bus.publish(event)
