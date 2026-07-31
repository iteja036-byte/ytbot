from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

_LOG = logging.getLogger("app.pipeline.event_bus")


class EventType(str, Enum):
    STAGE_STARTED = "stage.started"
    STAGE_COMPLETED = "stage.completed"
    STAGE_FAILED = "stage.failed"
    STAGE_SKIPPED = "stage.skipped"
    STAGE_RETRYING = "stage.retrying"
    PIPELINE_STARTED = "pipeline.started"
    PIPELINE_COMPLETED = "pipeline.completed"
    PIPELINE_FAILED = "pipeline.failed"
    PIPELINE_CANCELLED = "pipeline.cancelled"
    CHECKPOINT_CREATED = "checkpoint.created"
    EXECUTOR_STARTED = "executor.started"
    EXECUTOR_COMPLETED = "executor.completed"
    EXECUTOR_FAILED = "executor.failed"
    EXECUTOR_RESUMED = "executor.resumed"
    EXECUTOR_CANCELLED = "executor.cancelled"
    JOB_LIFECYCLE = "job.lifecycle"
    AVATAR_VISUAL_STATE = "avatar.visual_state"
    AVATAR_SPEECH = "avatar.speech"
    LOG_LINE = "log.line"
    SCENE_PROGRESS = "scene.progress"
    SCENE_COMPLETED = "scene.completed"


@dataclass(frozen=True, slots=True)
class PipelineEvent:
    event_type: EventType
    execution_id: str
    stage: str | None = None
    occurred_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    duration_ms: int = 0
    status: str = ""
    message: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_type": self.event_type.value,
            "execution_id": self.execution_id,
            "stage": self.stage,
            "occurred_at": self.occurred_at,
            "duration_ms": self.duration_ms,
            "status": self.status,
            "message": self.message,
            "metadata": dict(self.metadata),
        }


class EventHandler(Protocol):
    def __call__(self, event: PipelineEvent) -> None: ...


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[EventType, list[EventHandler]] = {}
        self._wildcard: list[EventHandler] = []
        self._lock = threading.RLock()

    def subscribe(self, event_type: EventType | None = None, handler: EventHandler | None = None) -> Callable[[EventHandler], None]:
        def decorator(fn: EventHandler) -> None:
            with self._lock:
                if event_type is None:
                    self._wildcard.append(fn)
                else:
                    self._handlers.setdefault(event_type, []).append(fn)
        if handler is not None:
            decorator(handler)
            return lambda: None
        return decorator

    def publish(self, event: PipelineEvent) -> None:
        with self._lock:
            handlers = list(self._wildcard)
            handlers.extend(self._handlers.get(event.event_type, []))
        for handler in handlers:
            try:
                handler(event)
            except Exception:
                _LOG.exception("event_bus.handler_failed type=%s", event.event_type.value)

    def unsubscribe_all(self, event_type: EventType | None = None) -> None:
        with self._lock:
            if event_type is None:
                self._wildcard.clear()
                self._handlers.clear()
            else:
                self._handlers.pop(event_type, None)
                self._wildcard.clear()


class LoggingEventBus(EventBus):
    def __init__(self, logger: logging.Logger | None = None) -> None:
        super().__init__()
        self._log = logger or _LOG
        self.subscribe(handler=self._log_handler)

    def _log_handler(self, event: PipelineEvent) -> None:
        self._log.info(
            "event type=%s execution_id=%s stage=%s duration_ms=%d status=%s",
            event.event_type.value, event.execution_id, event.stage,
            event.duration_ms, event.status,
        )


class FileEventBus(EventBus):
    def __init__(self, path: str | Path = "pipeline_events.jsonl") -> None:
        super().__init__()
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self.subscribe(handler=self._file_handler)

    def _file_handler(self, event: PipelineEvent) -> None:
        line = json.dumps(event.to_dict(), ensure_ascii=False)
        with open(self._path, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def replay(self) -> list[PipelineEvent]:
        if not self._path.exists():
            return []
        events: list[PipelineEvent] = []
        with open(self._path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    events.append(PipelineEvent(
                        event_type=EventType(data["event_type"]),
                        execution_id=data["execution_id"],
                        stage=data.get("stage"),
                        occurred_at=data.get("occurred_at", ""),
                        duration_ms=data.get("duration_ms", 0),
                        status=data.get("status", ""),
                        message=data.get("message", ""),
                        metadata=data.get("metadata", {}),
                    ))
                except (json.JSONDecodeError, KeyError, ValueError):
                    _LOG.warning("event_bus.replay_skipped line=%r", line)
        return events


class CompositeEventBus(EventBus):
    def __init__(self, buses: list[EventBus]) -> None:
        super().__init__()
        self._buses = buses

    def publish(self, event: PipelineEvent) -> None:
        for bus in self._buses:
            try:
                bus.publish(event)
            except Exception:
                _LOG.exception("composite_bus.publish_failed")


class MetricsCollector:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stage_durations: dict[str, list[int]] = {}
        self._stage_errors: dict[str, int] = {}
        self._stage_retries: dict[str, int] = {}
        self._total_stages = 0
        self._completed_stages = 0
        self._failed_stages = 0
        self._total_duration_ms = 0

    def record_stage(self, stage: str, duration_ms: int, status: str) -> None:
        with self._lock:
            self._total_stages += 1
            self._stage_durations.setdefault(stage, []).append(duration_ms)
            if status == "completed":
                self._completed_stages += 1
            elif status == "failed":
                self._failed_stages += 1
                self._stage_errors[stage] = self._stage_errors.get(stage, 0) + 1

    def record_retry(self, stage: str) -> None:
        with self._lock:
            self._stage_retries[stage] = self._stage_retries.get(stage, 0) + 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "total_stages": self._total_stages,
                "completed_stages": self._completed_stages,
                "failed_stages": self._failed_stages,
                "total_duration_ms": self._total_duration_ms,
                "stage_durations": dict(self._stage_durations),
                "stage_errors": dict(self._stage_errors),
                "stage_retries": dict(self._stage_retries),
                "avg_duration_ms": (
                    self._total_duration_ms // self._total_stages
                    if self._total_stages else 0
                ),
            }


class TelemetryEventBus(EventBus):
    def __init__(self, metrics: MetricsCollector) -> None:
        super().__init__()
        self._metrics = metrics
        self.subscribe(EventType.STAGE_COMPLETED, self._on_stage_done)
        self.subscribe(EventType.STAGE_FAILED, self._on_stage_done)
        self.subscribe(EventType.STAGE_RETRYING, self._on_retry)

    def _on_stage_done(self, event: PipelineEvent) -> None:
        self._metrics.record_stage(
            event.stage or "unknown", event.duration_ms, event.status,
        )

    def _on_retry(self, event: PipelineEvent) -> None:
        self._metrics.record_retry(event.stage or "unknown")
