from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from app.pipeline.event_bus import (
    CompositeEventBus,
    EventBus,
    EventType,
    FileEventBus,
    LoggingEventBus,
    MetricsCollector,
    PipelineEvent,
    TelemetryEventBus,
)


class TestEventBus:
    def test_publish_and_subscribe(self) -> None:
        bus = EventBus()
        received: list[PipelineEvent] = []
        bus.subscribe(EventType.STAGE_STARTED, lambda e: received.append(e))
        event = PipelineEvent(
            event_type=EventType.STAGE_STARTED,
            execution_id="exec_1",
            stage="test_stage",
        )
        bus.publish(event)
        assert len(received) == 1
        assert received[0].stage == "test_stage"
        assert received[0].execution_id == "exec_1"

    def test_wildcard_subscriber(self) -> None:
        bus = EventBus()
        received: list[PipelineEvent] = []
        bus.subscribe(handler=lambda e: received.append(e))
        bus.publish(PipelineEvent(
            event_type=EventType.STAGE_COMPLETED, execution_id="e1",
        ))
        bus.publish(PipelineEvent(
            event_type=EventType.PIPELINE_STARTED, execution_id="e2",
        ))
        assert len(received) == 2

    def test_unsubscribe_all(self) -> None:
        bus = EventBus()
        received: list[PipelineEvent] = []
        bus.subscribe(EventType.STAGE_STARTED, lambda e: received.append(e))
        bus.publish(PipelineEvent(
            event_type=EventType.STAGE_STARTED, execution_id="e1",
        ))
        assert len(received) == 1
        bus.unsubscribe_all(EventType.STAGE_STARTED)
        bus.publish(PipelineEvent(
            event_type=EventType.STAGE_STARTED, execution_id="e2",
        ))
        assert len(received) == 1

    def test_handler_exception_does_not_crash(self) -> None:
        bus = EventBus()
        def failing(_e: PipelineEvent) -> None:
            raise RuntimeError("handler failed")
        bus.subscribe(EventType.STAGE_STARTED, failing)
        bus.subscribe(EventType.STAGE_STARTED, lambda e: None)
        bus.publish(PipelineEvent(
            event_type=EventType.STAGE_STARTED, execution_id="e1",
        ))

    def test_to_dict(self) -> None:
        event = PipelineEvent(
            event_type=EventType.STAGE_COMPLETED,
            execution_id="exec_1",
            stage="render",
            duration_ms=1500,
            status="completed",
        )
        d = event.to_dict()
        assert d["event_type"] == "stage.completed"
        assert d["execution_id"] == "exec_1"
        assert d["stage"] == "render"
        assert d["duration_ms"] == 1500


class TestFileEventBus:
    def test_writes_to_file(self) -> None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            path = f.name
        try:
            bus = FileEventBus(path)
            event = PipelineEvent(
                event_type=EventType.STAGE_STARTED,
                execution_id="exec_1",
                stage="planner",
                duration_ms=50,
            )
            bus.publish(event)
            bus.publish(event)
            events = bus.replay()
            assert len(events) == 2
            assert events[0].stage == "planner"
        finally:
            Path(path).unlink(missing_ok=True)

    def test_replay_empty_file(self) -> None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            path = f.name
        try:
            bus = FileEventBus(path)
            events = bus.replay()
            assert events == []
        finally:
            Path(path).unlink(missing_ok=True)

    def test_replay_nonexistent_file(self, tmp_path: Path) -> None:
        bus = FileEventBus(str(tmp_path / "events.jsonl"))
        events = bus.replay()
        assert events == []


class TestMetricsCollector:
    def test_record_stage(self) -> None:
        mc = MetricsCollector()
        mc.record_stage("planner", 100, "completed")
        mc.record_stage("render", 500, "completed")
        mc.record_stage("render", 200, "failed")
        snap = mc.snapshot()
        assert snap["total_stages"] == 3
        assert snap["completed_stages"] == 2
        assert snap["failed_stages"] == 1
        assert snap["stage_errors"]["render"] == 1

    def test_record_retry(self) -> None:
        mc = MetricsCollector()
        mc.record_retry("render")
        mc.record_retry("render")
        snap = mc.snapshot()
        assert snap["stage_retries"]["render"] == 2


class TestCompositeEventBus:
    def test_fans_out(self) -> None:
        bus1 = EventBus()
        bus2 = EventBus()
        received: list[PipelineEvent] = []
        bus1.subscribe(EventType.STAGE_STARTED, lambda e: received.append(e))
        bus2.subscribe(EventType.STAGE_STARTED, lambda e: received.append(e))
        composite = CompositeEventBus([bus1, bus2])
        composite.publish(PipelineEvent(
            event_type=EventType.STAGE_STARTED, execution_id="e1",
        ))
        assert len(received) == 2


class TestTelemetryEventBus:
    def test_records_metrics(self) -> None:
        mc = MetricsCollector()
        bus = TelemetryEventBus(mc)
        bus.publish(PipelineEvent(
            event_type=EventType.STAGE_COMPLETED,
            execution_id="e1", stage="planner", duration_ms=50, status="completed",
        ))
        bus.publish(PipelineEvent(
            event_type=EventType.STAGE_FAILED,
            execution_id="e1", stage="render", duration_ms=100, status="failed",
        ))
        bus.publish(PipelineEvent(
            event_type=EventType.STAGE_RETRYING,
            execution_id="e1", stage="render",
        ))
        snap = mc.snapshot()
        assert snap["completed_stages"] == 1
        assert snap["failed_stages"] == 1
        assert snap["stage_retries"]["render"] == 1


class TestLoggingEventBus:
    def test_logging_does_not_crash(self) -> None:
        import logging
        logger = logging.getLogger("test_event_bus")
        bus = LoggingEventBus(logger=logger)
        bus.publish(PipelineEvent(
            event_type=EventType.STAGE_STARTED,
            execution_id="exec_1",
            stage="test",
        ))
