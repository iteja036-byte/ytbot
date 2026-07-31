from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator, Mapping
from typing import TYPE_CHECKING, Any

from app.orchestrator.config import OrchestratorConfig
from app.orchestrator.engine import Engine
from app.orchestrator.memory import Memory
from app.orchestrator.registry import ModelRegistry
from app.orchestrator.router import RequestRouter, RoutedRequest
from app.orchestrator.scheduler import Scheduler
from app.orchestrator.telemetry import Telemetry
from app.providers.factory import ProviderFactory
from app.providers.interfaces import ProviderInterface
from app.providers.models import GenerationResponse, StreamingChunk

if TYPE_CHECKING:
    from app.pipeline.job_manager import (
        InvalidJobStateError,
        Job,
        JobExecutionError,
        JobManager,
        JobPriority,
        JobStatus,
    )


class Application:

    def __init__(
        self,
        config: OrchestratorConfig | None = None,
        registry: ModelRegistry | None = None,
        router: RequestRouter | None = None,
        scheduler: Scheduler | None = None,
        factory: ProviderFactory | None = None,
        engine: Engine | None = None,
        memory: Memory | None = None,
        telemetry: Telemetry | None = None,
        job_manager: JobManager | None = None,
    ) -> None:
        self.config = config or OrchestratorConfig.from_env()
        self.registry = registry or ModelRegistry()
        self.router = router or RequestRouter(config=self.config.providers)
        self.scheduler = scheduler or Scheduler()
        self.factory = factory or ProviderFactory(self.config.providers)
        self.telemetry = telemetry or Telemetry(level=self.config.log_level)
        self.engine = engine or Engine(self.factory, self.telemetry)
        mem_path = self._memory_path()
        self.memory = memory or Memory.from_path(mem_path)
        self._initialized = False
        self._providers_opened: list[ProviderInterface] = []
        self._memory_lock = asyncio.Lock()
        self._request_condition = asyncio.Condition()
        self._active_requests = 0
        self._shutdown_event = asyncio.Event()
        self._job_manager = job_manager
        self._worker_started = False
        self._worker_tasks: set[asyncio.Task] = set()
        self._worker_concurrency = self.config.worker_concurrency

    @staticmethod
    def _memory_path() -> str:
        base = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "..", "data",
        )
        return os.path.join(base, "memory", "runs.json")

    # -- lifecycle ---------------------------------------------------------

    async def initialize(self) -> None:
        if self._initialized:
            return
        self.telemetry.trace("application.initialize")
        await self._init_providers()
        self._initialized = True
        self.telemetry.trace("application.initialize.complete")

    async def shutdown(self) -> None:
        self.telemetry.trace("application.shutdown")
        self._shutdown_event.set()

        await self.stop_worker()

        async with self._request_condition:
            while self._active_requests > 0:
                await self._request_condition.wait()
        if self._job_manager is not None:
            try:
                store = getattr(self._job_manager, "store", None)
                if store is not None and hasattr(store, "close"):
                    store.close()
            except Exception as exc:
                self.telemetry.trace(
                    "application.shutdown.store_error", error=str(exc),
                )
        try:
            self.memory.close()
        except Exception as exc:
            self.telemetry.trace("application.shutdown.memory_error", error=str(exc))
        try:
            self.telemetry.flush()
        except Exception as exc:
            pass
        try:
            self.telemetry.close()
        except Exception as exc:
            pass
        try:
            await self._close_providers()
        except Exception as exc:
            self.telemetry.trace("application.shutdown.provider_error", error=str(exc))
        self._initialized = False
        self.telemetry.trace("application.shutdown.complete")

    # -- commands -----------------------------------------------------------

    async def run(
        self,
        prompt: str,
        *,
        model: str | None = None,
        provider: str | None = None,
        system: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        top_p: float = 1.0,
        stop: list[str] | None = None,
        stream: bool = False,
        json_mode: bool = False,
    ) -> GenerationResponse | AsyncIterator[StreamingChunk]:
        routed = self.router.resolve(
            prompt=prompt,
            model=model,
            provider=provider,
            system=system,
            temperature=temperature,
            max_tokens=max_tokens,
            top_p=top_p,
            stop=stop,
            json_mode=json_mode,
        )

        if stream:
            return self._execute_stream(routed)

        await self._begin_request()
        try:
            start = time.perf_counter()
            response = await self.engine.execute(routed)
            elapsed = (time.perf_counter() - start) * 1000
            async with self._memory_lock:
                self.memory = self.memory.record(
                    prompt=prompt,
                    model=routed.route.model,
                    provider=routed.route.provider,
                    response=response.content,
                    duration_ms=elapsed,
                    metadata={"json_mode": json_mode},
                )
            return response
        finally:
            await self._end_request()

    async def _execute_stream(
        self,
        routed: RoutedRequest,
    ) -> AsyncIterator[StreamingChunk]:
        await self._begin_request()
        try:
            start = time.perf_counter()
            content_parts: list[str] = []
            async for chunk in self.engine.execute_stream(routed):
                content_parts.append(chunk.content)
                yield chunk
            elapsed = (time.perf_counter() - start) * 1000
            full_content = "".join(content_parts)
            async with self._memory_lock:
                self.memory = self.memory.record(
                    prompt=routed.request.messages[-1].content if routed.request.messages else "",
                    model=routed.route.model,
                    provider=routed.route.provider,
                    response=full_content,
                    duration_ms=elapsed,
                    metadata={"stream": True},
                )
        finally:
            await self._end_request()

    async def health(self) -> dict[str, Any]:
        results: dict[str, Any] = {}

        results["config"] = {"status": "ok"}
        results["registry"] = {
            "status": "ok",
            "model_count": len(self.registry.all()),
        }
        results["providers"] = {}
        for pname in self.registry.providers():
            try:
                provider = self.factory.create(pname)
                hc = await provider.health_check()
                results["providers"][pname] = {
                    "healthy": hc.healthy,
                    "latency_ms": hc.latency_ms,
                    "error": hc.error,
                }
            except Exception as exc:
                results["providers"][pname] = {
                    "healthy": False,
                    "latency_ms": None,
                    "error": str(exc),
                }
        results["memory"] = {
            "status": "ok",
            "record_count": len(self.memory.records),
        }
        results["telemetry"] = {"status": "ok"}

        all_healthy = all(
            v.get("healthy", True) if isinstance(v, dict) else True
            for v in results["providers"].values()
        )
        results["healthy"] = all_healthy
        return results

    # -- job management ----------------------------------------------------

    @property
    def job_manager(self) -> JobManager:
        if self._job_manager is None:
            self._job_manager = self._build_default_job_manager()
        return self._job_manager

    def _build_default_job_manager(self) -> JobManager:
        from app.agents.planner import Planner, PlannerConfig
        from app.orchestrator._file_event_bus import FileEventBus
        from app.orchestrator._sqlite_store import SqliteJobStore
        from app.pipeline.job_manager import JobManager, JobManagerConfig
        from app.pipeline.pipeline import (
            Pipeline,
            PipelineConfig,
            build_default_stages,
        )

        planner = Planner(config=PlannerConfig())
        stages = build_default_stages(planner)
        pipeline = Pipeline(
            stages=stages,
            config=PipelineConfig(workspace_dir=self.config.db_path),
        )
        store = SqliteJobStore(self.config.db_path)
        event_bus = FileEventBus(self.config.event_log_path)
        return JobManager(
            pipeline=pipeline,
            config=JobManagerConfig(),
            store=store,
            event_bus=event_bus,
        )

    def submit_job(
        self,
        prompt: str,
        *,
        priority: JobPriority | None = None,
        max_retries: int | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> Job:
        from app.pipeline.job_manager import JobPriority as _JobPriority
        job = self.job_manager.create_job(
            prompt=prompt,
            priority=priority or _JobPriority.NORMAL,
            max_retries=max_retries,
            metadata=metadata,
        )
        self.job_manager.enqueue_job(job.id)
        return job

    def get_job(self, job_id: str) -> Job:
        return self.job_manager.get_job(job_id)

    def list_jobs(
        self,
        *,
        status: JobStatus | None = None,
        limit: int | None = None,
    ) -> list[Job]:
        return self.job_manager.list_jobs(status=status, limit=limit)

    def cancel_job(self, job_id: str) -> Job:
        return self.job_manager.cancel_job(job_id)

    def enqueue_job(self, job_id: str) -> Job:
        return self.job_manager.enqueue_job(job_id)

    # -- worker lifecycle --------------------------------------------------

    async def start_worker(self) -> None:
        if self._worker_started:
            return
        self._worker_started = True
        self._recover_running_jobs()
        self._recover_queued_jobs()
        self._worker_tasks.clear()
        for i in range(self._worker_concurrency):
            task = asyncio.create_task(
                self._worker_task(),
                name=f"worker-{i}",
            )
            self._worker_tasks.add(task)
            task.add_done_callback(self._worker_tasks.discard)
        self.telemetry.trace(
            "worker.started",
            concurrency=self._worker_concurrency,
        )

    async def stop_worker(self) -> None:
        if not self._worker_started:
            return
        self._worker_started = False

        if self._worker_tasks:
            for task in list(self._worker_tasks):
                task.cancel()
            await asyncio.gather(
                *self._worker_tasks,
                return_exceptions=True,
            )
            self._worker_tasks.clear()

        self.telemetry.trace("worker.stopped")

    def _recover_running_jobs(self) -> None:
        """Reconcile jobs that were RUNNING at the time of a crash.

        Since the in-memory execution context is lost, each running job
        is cancelled so it reaches a terminal state and does not remain
        stuck. Callers may retry as needed.
        """
        if self._job_manager is None:
            return
        from app.pipeline.job_manager import JobStatus
        try:
            for job in self.job_manager.list_jobs(status=JobStatus.RUNNING):
                self.job_manager.cancel_job(job.id)
                self.telemetry.trace(
                    "worker.reconciled",
                    job_id=job.id,
                    previous=JobStatus.RUNNING.value,
                )
        except Exception as exc:
            self.telemetry.trace(
                "worker.reconciliation_error",
                error=str(exc),
            )

    def _recover_queued_jobs(self) -> None:
        """Re-enqueue jobs that were QUEUED at the time of a crash.

        The in-memory queue is lost on restart; we re-populate it from
        the persisted store so those jobs are picked up by the worker.
        """
        if self._job_manager is None:
            return
        from app.pipeline.job_manager import JobStatus
        try:
            for job in self.job_manager.list_jobs(status=JobStatus.QUEUED):
                if job.status == JobStatus.QUEUED:
                    self.job_manager.queue.enqueue(job)
                    self.telemetry.trace(
                        "worker.recovered",
                        job_id=job.id,
                    )
        except Exception as exc:
            self.telemetry.trace(
                "worker.recovery_error",
                error=str(exc),
            )

    async def _worker_task(self) -> None:
        """One consumer coroutine in the worker pool.

        Continuously dequeues jobs, claims them atomically, and
        processes them.
        """
        while self._worker_started:
            try:
                job = await asyncio.to_thread(
                    self._job_manager.queue.dequeue,
                )
                if job is None:
                    await asyncio.sleep(0.1)
                    continue
                await self._process_job(job.id)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.telemetry.trace("worker.error", error=str(exc))

    async def _process_job(self, job_id: str) -> None:
        """Claim and execute a single job, then record the outcome."""
        self.telemetry.trace("worker.dequeued", job_id=job_id)

        try:
            final_job = await asyncio.to_thread(
                self._job_manager.start_job,
                job_id,
            )
            self.telemetry.trace(
                "job.completed",
                job_id=job_id,
                status=final_job.status.value,
            )
        except InvalidJobStateError as exc:
            self.telemetry.trace(
                "worker.duplicate",
                job_id=job_id,
                error=str(exc),
            )
        except JobExecutionError as exc:
            self.telemetry.trace(
                "job.failed",
                job_id=job_id,
                error=str(exc.cause or exc),
            )
        except Exception as exc:
            self.telemetry.trace(
                "job.error",
                job_id=job_id,
                error=str(exc),
            )

    # -- internal ----------------------------------------------------------

    async def _begin_request(self) -> None:
        async with self._request_condition:
            if self._shutdown_event.is_set():
                raise RuntimeError("Application is shutting down")
            self._active_requests += 1

    async def _end_request(self) -> None:
        async with self._request_condition:
            self._active_requests -= 1
            self._request_condition.notify()

    async def _init_providers(self) -> None:
        for name in self.registry.providers():
            try:
                provider = self.factory.create(name)
                await provider.health_check()
                self._providers_opened.append(provider)
            except Exception as exc:
                self.telemetry.trace(
                    "application.init_provider.warning",
                    provider=name,
                    error=str(exc),
                )

    async def _close_providers(self) -> None:
        for provider in self._providers_opened:
            try:
                if hasattr(provider, "close"):
                    await provider.close()  # type: ignore[union-attr]
            except Exception:
                pass
