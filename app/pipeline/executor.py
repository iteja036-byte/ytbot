from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from app.pipeline.event_bus import (
    EventBus,
    EventType,
    LoggingEventBus,
    MetricsCollector,
    PipelineEvent,
    TelemetryEventBus,
)
from app.pipeline.pipeline import (
    BaseStage,
    CheckpointRecord,
    Pipeline,
    PipelineConfig,
    PipelineContext,
    PipelineStage,
    StageExecutionError,
    StageStatus,
)

_LOG = logging.getLogger("app.pipeline.executor")


class RetryPolicy(str, Enum):
    FIXED = "fixed"
    EXPONENTIAL = "exponential"
    LINEAR = "linear"
    NONE = "none"


class RollbackStrategy(str, Enum):
    NONE = "none"
    RESTART = "restart"
    SKIP = "skip"
    ABORT = "abort"


@dataclass(frozen=True, slots=True)
class StageRetryConfig:
    max_retries: int = 2
    policy: RetryPolicy = RetryPolicy.EXPONENTIAL
    base_delay_sec: float = 1.0
    max_delay_sec: float = 60.0


@dataclass(frozen=True, slots=True)
class ExecutionReport:
    execution_id: str
    started_at: str
    finished_at: str
    total_duration_ms: int
    stages_completed: list[str]
    stages_failed: list[str]
    stages_skipped: list[str]
    stages_retried: dict[str, int]
    errors: list[str]
    warnings: list[str]
    status: str
    context: PipelineContext | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "execution_id": self.execution_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "total_duration_ms": self.total_duration_ms,
            "stages_completed": list(self.stages_completed),
            "stages_failed": list(self.stages_failed),
            "stages_skipped": list(self.stages_skipped),
            "stages_retried": dict(self.stages_retried),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "status": self.status,
        }


@dataclass(frozen=True, slots=True)
class ExecutorConfig:
    workspace_dir: Path = field(default_factory=lambda: Path("workspace"))
    checkpoint_dirname: str = ".checkpoints"
    stage_timeout_sec: float = 300.0
    fail_fast: bool = True
    retry_config: StageRetryConfig = field(default_factory=StageRetryConfig)
    rollback_strategy: RollbackStrategy = RollbackStrategy.NONE
    enable_telemetry: bool = True
    save_checkpoints: bool = True
    checkpoint_filename: str = "checkpoint.json"


class CheckpointStore:
    def __init__(self, workspace_dir: Path, checkpoint_dirname: str = ".checkpoints") -> None:
        self._dir = workspace_dir / checkpoint_dirname
        self._dir.mkdir(parents=True, exist_ok=True)

    def save(self, execution_id: str, context: PipelineContext) -> Path:
        path = self._dir / f"{execution_id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(context.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, path)
        return path

    def load(self, execution_id: str) -> PipelineContext | None:
        path = self._dir / f"{execution_id}.json"
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return _context_from_dict(data)
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            _LOG.error("checkpoint.load_failed execution_id=%s error=%s", execution_id, exc)
            return None

    def delete(self, execution_id: str) -> None:
        path = self._dir / f"{execution_id}.json"
        if path.exists():
            path.unlink()

    def list_checkpoints(self) -> list[str]:
        if not self._dir.exists():
            return []
        return sorted(
            p.stem for p in self._dir.iterdir() if p.suffix == ".json"
        )


def _context_from_dict(data: dict[str, Any]) -> PipelineContext:
    from app.agents.planner import ProductionPlan
    from app.pipeline.domain_models import GeneratedVideo
    plan_data = data.get("plan")
    plan = ProductionPlan.from_dict(plan_data) if plan_data and isinstance(plan_data, dict) else None
    generated_videos = tuple(
        GeneratedVideo.from_dict(v)
        for v in data.get("generated_videos", [])
        if isinstance(v, dict)
    )
    ctx = PipelineContext(
        execution_id=data["execution_id"],
        workspace_dir=Path(data["workspace_dir"]),
        started_at=data.get("started_at", ""),
        original_prompt=data.get("original_prompt", ""),
        plan=plan,
        generated_videos=generated_videos,
        current_stage=data.get("current_stage"),
        completed_stages=list(data.get("completed_stages", [])),
        stage_durations_ms=dict(data.get("stage_durations_ms", {})),
        last_completed_at=data.get("last_completed_at"),
        stage_status={
            k: StageStatus(v) for k, v in data.get("stage_status", {}).items()
        },
        errors=list(data.get("errors", [])),
        warnings=list(data.get("warnings", [])),
        updated_at=data.get("updated_at", ""),
    )
    return ctx


class TimeoutError(Exception):
    pass


class CancellationError(Exception):
    pass


class StageRunner:
    def __init__(
        self,
        stage: PipelineStage,
        config: ExecutorConfig,
        event_bus: EventBus,
        metrics: MetricsCollector,
        logger: logging.Logger | None = None,
    ) -> None:
        self._stage = stage
        self._config = config
        self._event_bus = event_bus
        self._metrics = metrics
        self._log = logger or _LOG
        self._cancelled = threading.Event()

    @property
    def name(self) -> str:
        return getattr(self._stage, "name", "unknown")

    def cancel(self) -> None:
        self._cancelled.set()

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    def run(self, context: PipelineContext) -> PipelineContext:
        if self.is_cancelled:
            raise CancellationError(f"Stage {self.name!r} cancelled before start")

        stage_name = self.name
        self._log.info("stage.run.start stage=%s", stage_name)
        self._publish(EventType.STAGE_STARTED, context, stage_name)

        t0 = time.perf_counter()
        result: PipelineContext | None = None
        last_error: Exception | None = None

        retries_left = self._config.retry_config.max_retries + 1

        while retries_left > 0:
            retries_left -= 1
            if self.is_cancelled:
                raise CancellationError(f"Stage {stage_name!r} cancelled during execution")

            try:
                result = self._execute_with_timeout(context)
                break
            except CancellationError:
                raise
            except TimeoutError as exc:
                last_error = exc
                self._log.warning(
                    "stage.timeout stage=%s timeout_sec=%s retries_left=%d",
                    stage_name, self._config.stage_timeout_sec, retries_left,
                )
                self._publish(EventType.STAGE_RETRYING, context, stage_name, message=f"timeout: {exc}", duration_ms=int((time.perf_counter() - t0) * 1000))
                if retries_left == 0:
                    raise StageExecutionError(
                        f"Stage {stage_name!r} timed out after {self._config.stage_timeout_sec}s",
                        stage=stage_name, cause=exc,
                    ) from exc
                self._sleep_before_retry(self._config.retry_config.max_retries - retries_left)
            except StageExecutionError:
                raise
            except Exception as exc:
                last_error = exc
                self._log.warning(
                    "stage.error stage=%s error=%s retries_left=%d",
                    stage_name, exc, retries_left,
                )
                self._publish(EventType.STAGE_RETRYING, context, stage_name, message=str(exc), duration_ms=int((time.perf_counter() - t0) * 1000))
                if retries_left == 0:
                    self._publish(EventType.STAGE_FAILED, context, stage_name, message=str(exc), duration_ms=int((time.perf_counter() - t0) * 1000))
                    raise StageExecutionError(
                        f"Stage {stage_name!r} failed: {exc}",
                        stage=stage_name, cause=exc,
                    ) from exc
                self._sleep_before_retry(self._config.retry_config.max_retries - retries_left)

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if result is None:
            raise StageExecutionError(f"Stage {stage_name!r} returned no result", stage=stage_name)

        self._publish(EventType.STAGE_COMPLETED, context, stage_name, duration_ms=elapsed_ms)
        return result

    def _execute_with_timeout(self, context: PipelineContext) -> PipelineContext:
        stage_name = self.name
        result_holder: list[PipelineContext | Exception] = []
        thread = threading.Thread(target=self._run_in_thread, args=(context, result_holder), daemon=True)
        thread.start()
        thread.join(timeout=self._config.stage_timeout_sec)
        if thread.is_alive():
            raise TimeoutError(f"Stage {stage_name!r} exceeded timeout {self._config.stage_timeout_sec}s")
        if not result_holder:
            raise StageExecutionError(f"Stage {stage_name!r} produced no result", stage=stage_name)
        r = result_holder[0]
        if isinstance(r, Exception):
            raise r
        return r

    def _run_in_thread(self, context: PipelineContext, result_holder: list) -> None:
        try:
            result = self._stage.execute(context)
            result_holder.append(result)
        except Exception as exc:
            result_holder.append(exc)

    def _sleep_before_retry(self, attempt: int) -> None:
        config = self._config.retry_config
        if config.policy == RetryPolicy.NONE:
            return
        if config.policy == RetryPolicy.FIXED:
            delay = config.base_delay_sec
        elif config.policy == RetryPolicy.LINEAR:
            delay = config.base_delay_sec * (attempt + 1)
        else:
            delay = min(config.base_delay_sec * (2 ** attempt), config.max_delay_sec)
        self._log.info("stage.retry_sleep stage=%s delay_sec=%.2f attempt=%d", self.name, delay, attempt)
        if self._cancelled.wait(timeout=delay):
            raise CancellationError(f"Stage {self.name!r} cancelled during retry delay")

    def _publish(self, event_type: EventType, context: PipelineContext, stage: str, message: str = "", duration_ms: int = 0) -> None:
        self._event_bus.publish(PipelineEvent(
            event_type=event_type,
            execution_id=context.execution_id,
            stage=stage,
            duration_ms=duration_ms,
            status=event_type.value.split(".")[-1],
            message=message,
        ))


class PipelineExecutor:
    def __init__(
        self,
        pipeline: Pipeline,
        *,
        config: ExecutorConfig | None = None,
        event_bus: EventBus | None = None,
        metrics: MetricsCollector | None = None,
        checkpoint_store: CheckpointStore | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._pipeline = pipeline
        self._config = config or ExecutorConfig()
        self._metrics = metrics or MetricsCollector()
        self._event_bus = event_bus or self._build_default_bus()
        self._checkpoint_store = checkpoint_store or CheckpointStore(
            self._config.workspace_dir, self._config.checkpoint_dirname,
        )
        self._log = logger or _LOG
        self._cancelled = threading.Event()

    def _build_default_bus(self) -> EventBus:
        buses: list[EventBus] = [LoggingEventBus()]
        if self._config.enable_telemetry:
            buses.append(TelemetryEventBus(self._metrics))
        from app.pipeline.event_bus import CompositeEventBus
        return CompositeEventBus(buses) if len(buses) > 1 else buses[0]

    @property
    def event_bus(self) -> EventBus:
        return self._event_bus

    @property
    def metrics(self) -> MetricsCollector:
        return self._metrics

    def cancel(self) -> None:
        self._cancelled.set()
        self._log.info("executor.cancelled")

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    def execute(
        self,
        prompt: str,
        *,
        start_stage: str | None = None,
        resume: bool = False,
        dry_run: bool = False,
    ) -> ExecutionReport:
        if self.is_cancelled:
            raise CancellationError("Executor was cancelled before execution started")

        for stage in self._pipeline.stages:
            inject = getattr(stage, "set_event_bus", None)
            if callable(inject):
                try:
                    inject(self._event_bus)
                except Exception:
                    self._log.exception(
                        "executor.inject_bus_failed stage=%s",
                        getattr(stage, "name", "?"),
                    )

        started_at = datetime.now(timezone.utc).isoformat()
        t0 = time.perf_counter()
        self._log.info(
            "executor.start prompt_len=%d resume=%s dry_run=%s start_stage=%s",
            len(prompt), resume, dry_run, start_stage,
        )
        self._event_bus.publish(PipelineEvent(
            event_type=EventType.EXECUTOR_STARTED,
            execution_id="",
            occurred_at=started_at,
            message=f"starting pipeline with prompt ({len(prompt)} chars)",
        ))

        result_context: PipelineContext | None = None
        report_errors: list[str] = []
        report_warnings: list[str] = []
        completed: list[str] = []
        failed: list[str] = []
        skipped: list[str] = []
        retry_counts: dict[str, int] = {}
        status = "completed"

        if resume:
            persisted = self._checkpoint_store.load(self._get_or_create_exec_id(prompt))
            if persisted is not None:
                self._log.info("executor.resume_from_checkpoint execution_id=%s", persisted.execution_id)
                self._event_bus.publish(PipelineEvent(
                    event_type=EventType.EXECUTOR_RESUMED,
                    execution_id=persisted.execution_id,
                    message=f"resuming from stage {persisted.current_stage}",
                ))
                start_stage = persisted.current_stage or start_stage

        try:
            result_context = self._pipeline.run(
                prompt,
                start_stage=start_stage,
                resume=resume,
                dry_run=dry_run,
            )
            completed = list(result_context.completed_stages)
            report_errors = list(result_context.errors)
            report_warnings = list(result_context.warnings)
            for s in result_context.stage_status:
                st = result_context.stage_status[s]
                if st == StageStatus.FAILED:
                    failed.append(s)
                elif st == StageStatus.SKIPPED:
                    skipped.append(s)

            if self._config.save_checkpoints and result_context is not None:
                self._checkpoint_store.save(result_context.execution_id, result_context)

        except CancellationError:
            status = "cancelled"
            self._event_bus.publish(PipelineEvent(
                event_type=EventType.EXECUTOR_CANCELLED,
                execution_id="",
                message="execution cancelled",
            ))
        except StageExecutionError as exc:
            status = "failed"
            report_errors.append(str(exc))
            self._event_bus.publish(PipelineEvent(
                event_type=EventType.EXECUTOR_FAILED,
                execution_id="",
                message=str(exc),
            ))
            if self._config.rollback_strategy == RollbackStrategy.RESTART:
                self._log.info("executor.rollback strategy=restart")
                return self.execute(prompt, resume=False)
            raise
        except Exception as exc:
            status = "failed"
            report_errors.append(f"{type(exc).__name__}: {exc}")
            self._event_bus.publish(PipelineEvent(
                event_type=EventType.EXECUTOR_FAILED,
                execution_id="",
                message=str(exc),
            ))
            raise

        total_ms = int((time.perf_counter() - t0) * 1000)
        finished_at = datetime.now(timezone.utc).isoformat()

        self._event_bus.publish(PipelineEvent(
            event_type=EventType.EXECUTOR_COMPLETED,
            execution_id=result_context.execution_id if result_context else "",
            duration_ms=total_ms,
            status=status,
            message=f"completed {len(completed)} stages in {total_ms}ms",
        ))

        return ExecutionReport(
            execution_id=result_context.execution_id if result_context else "",
            started_at=started_at,
            finished_at=finished_at,
            total_duration_ms=total_ms,
            stages_completed=completed,
            stages_failed=failed,
            stages_skipped=skipped,
            stages_retried=dict(retry_counts),
            errors=report_errors,
            warnings=report_warnings,
            status=status,
            context=result_context,
        )

    def _get_or_create_exec_id(self, prompt: str) -> str:
        import uuid
        from app.pipeline.pipeline import _new_execution_id
        return _new_execution_id()
