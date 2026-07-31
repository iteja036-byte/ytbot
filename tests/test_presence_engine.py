from __future__ import annotations

import json
import threading
from typing import Any

import pytest

from app.pipeline.event_bus import EventBus, EventType, PipelineEvent
from app.pipeline.presence_engine import PresenceEngine, _map_stage
from app.pipeline.presence_protocol import (
    OperationalStatus,
    ProductionStage,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_DEFAULT_META: dict[str, Any] = {}


def _event(
    event_type: EventType = EventType.STAGE_STARTED,
    *,
    stage: str = "",
    execution_id: str = "exec_test",
    message: str = "",
    metadata: dict[str, Any] | None = None,
) -> PipelineEvent:
    return PipelineEvent(
        event_type=event_type,
        execution_id=execution_id,
        stage=stage,
        message=message,
        metadata=metadata or {},
    )


def _state_packet(engine: PresenceEngine) -> dict[str, Any]:
    """Helper — calls get_state_packet and returns the raw dict."""
    return engine.get_state_packet()


# ---------------------------------------------------------------------------
# Stage mapping
# ---------------------------------------------------------------------------


class TestStageMapping:
    def test_research(self) -> None:
        assert _map_stage("research") == ProductionStage.RESEARCH

    def test_planner(self) -> None:
        assert _map_stage("planner") == ProductionStage.PLANNING

    def test_script(self) -> None:
        assert _map_stage("script") == ProductionStage.SCRIPTING

    def test_voiceover(self) -> None:
        assert _map_stage("voiceover") == ProductionStage.SCRIPTING

    def test_asset_collection(self) -> None:
        assert _map_stage("asset_collection") == ProductionStage.GENERATING

    def test_video(self) -> None:
        assert _map_stage("video") == ProductionStage.GENERATING

    def test_editing(self) -> None:
        assert _map_stage("editing") == ProductionStage.EDITING

    def test_rendering(self) -> None:
        assert _map_stage("render") == ProductionStage.EDITING

    def test_publish(self) -> None:
        assert _map_stage("publish") == ProductionStage.PUBLISHING

    def test_upload(self) -> None:
        assert _map_stage("upload") == ProductionStage.PUBLISHING

    def test_prefix_fallback(self) -> None:
        assert _map_stage("video_gen/720p") == ProductionStage.GENERATING

    def test_unknown_returns_none(self) -> None:
        assert _map_stage("bogus_stage") is None

    def test_case_insensitive(self) -> None:
        assert _map_stage("Script") == ProductionStage.SCRIPTING

    def test_whitespace_trimmed(self) -> None:
        assert _map_stage("  planner  ") == ProductionStage.PLANNING

    def test_empty_string(self) -> None:
        assert _map_stage("") is None


# ---------------------------------------------------------------------------
# Pipeline lifecycle
# ---------------------------------------------------------------------------


class TestPipelineLifecycle:
    def test_initial_state(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        packet = _state_packet(engine)
        assert packet["cognitive"]["current_stage"] == "research"
        assert packet["cognitive"]["operational_status"] == "idle"
        assert packet["cognitive"]["urgency_index"] == 0.0
        assert packet["cognitive"]["confidence_score"] == 0.5
        assert packet["telemetry"]["items_processed"] == 0
        assert packet["telemetry"]["items_rejected"] == 0
        assert packet["telemetry"]["items_accepted"] == 0
        assert packet["vibe"]["energy"] == 0.3
        assert packet["vibe"]["focus_density"] == 0.3
        assert packet["vibe"]["health"] == 1.0

    def test_pipeline_started(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        packet = _state_packet(engine)
        assert packet["cognitive"]["operational_status"] == "processing"
        assert packet["telemetry"]["items_processed"] == 0  # reset
        assert packet["telemetry"]["activity_log_string"] == "Pipeline initiated"

    def test_pipeline_completed(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.PIPELINE_COMPLETED))
        packet = _state_packet(engine)
        assert packet["cognitive"]["operational_status"] == "idle"
        assert packet["cognitive"]["urgency_index"] == 0.0
        assert packet["telemetry"]["estimated_remaining_seconds"] == 0.0

    def test_pipeline_failed(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_FAILED, metadata={"message": "GPU OOM"}))
        packet = _state_packet(engine)
        assert packet["cognitive"]["operational_status"] == "recovering_from_error"
        assert "GPU OOM" in packet["telemetry"]["activity_log_string"]
        assert packet["vibe"]["health"] < 0.8  # dropped by 0.25 from 1.0

    def test_pipeline_cancelled(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.PIPELINE_CANCELLED))
        packet = _state_packet(engine)
        assert packet["cognitive"]["operational_status"] == "idle"


# ---------------------------------------------------------------------------
# Stage transitions
# ---------------------------------------------------------------------------


class TestStageTransitions:
    def test_stage_started(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(
            EventType.STAGE_STARTED, stage="script",
            metadata={
                "expected_duration_ms": 5000,
                "current_subtask_description": "Drafting voiceover",
            },
        ))
        packet = _state_packet(engine)
        assert packet["cognitive"]["current_stage"] == "scripting"
        assert packet["cognitive"]["operational_status"] == "processing"
        assert packet["telemetry"]["items_processed"] == 1
        assert packet["telemetry"]["estimated_remaining_seconds"] == 5.0
        assert packet["telemetry"]["activity_log_string"] == "Drafting voiceover"

    def test_stage_completed_increments_accepted(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.STAGE_STARTED, stage="script"))
        bus.publish(_event(
            EventType.STAGE_COMPLETED, stage="script",
            metadata={"execution_time_ms": 3200, "asset_output_summary": "scenes=8"},
        ))
        packet = _state_packet(engine)
        assert packet["telemetry"]["items_accepted"] == 1
        assert packet["telemetry"]["activity_log_string"] == "scenes=8"
        assert packet["cognitive"]["confidence_score"] > 0.5  # increased

    def test_stage_failed_increments_rejected(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.STAGE_STARTED, stage="script"))
        bus.publish(_event(
            EventType.STAGE_FAILED, stage="script",
            metadata={"error_message": "API timeout"},
        ))
        packet = _state_packet(engine)
        assert packet["telemetry"]["items_rejected"] == 1
        assert packet["cognitive"]["operational_status"] == "recovering_from_error"
        assert packet["vibe"]["health"] < 0.95
        assert packet["vibe"]["energy"] < 0.35

    def test_stage_retrying_twice(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.STAGE_STARTED, stage="video"))
        bus.publish(_event(EventType.STAGE_RETRYING, stage="video"))
        bus.publish(_event(EventType.STAGE_RETRYING, stage="video"))
        packet = _state_packet(engine)
        assert packet["cognitive"]["operational_status"] == "recovering_from_error"
        assert packet["vibe"]["health"] < 0.95  # dropped twice

    def test_stage_skipped(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.STAGE_SKIPPED, stage="thumbnail"))
        packet = _state_packet(engine)
        assert packet["telemetry"]["items_rejected"] == 1
        assert "skipped" in packet["telemetry"]["activity_log_string"]


# ---------------------------------------------------------------------------
# Vibe dynamics
# ---------------------------------------------------------------------------


class TestVibeDynamics:
    def test_energy_rises_on_stage_start_drops_on_complete(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.STAGE_STARTED, stage="research"))
        energy_after_start = _state_packet(engine)["vibe"]["energy"]
        bus.publish(_event(EventType.STAGE_COMPLETED, stage="research"))
        energy_after_complete = _state_packet(engine)["vibe"]["energy"]
        assert energy_after_complete < energy_after_start

    def test_focus_density_increases_on_processing(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        focus_before = _state_packet(engine)["vibe"]["focus_density"]
        bus.publish(_event(EventType.STAGE_STARTED, stage="script"))
        focus_after = _state_packet(engine)["vibe"]["focus_density"]
        assert focus_after > focus_before

    def test_health_decreases_on_errors(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        for _ in range(3):
            bus.publish(_event(EventType.STAGE_FAILED, stage="video"))
        packet = _state_packet(engine)
        assert packet["vibe"]["health"] < 0.8

    def test_values_clamped_to_unit_interval(self) -> None:
        """Many sequential positive events should not push values past 1.0."""
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        for _ in range(50):
            bus.publish(_event(EventType.STAGE_STARTED, stage="script"))
        packet = _state_packet(engine)
        assert packet["vibe"]["energy"] <= 1.0
        assert packet["vibe"]["focus_density"] <= 1.0
        assert packet["vibe"]["health"] <= 1.0
        assert packet["cognitive"]["urgency_index"] <= 1.0
        assert packet["cognitive"]["confidence_score"] <= 1.0

    def test_values_clamped_to_zero(self) -> None:
        """Many sequential failures should not push values below 0.0."""
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        for _ in range(50):
            bus.publish(_event(EventType.STAGE_FAILED, stage="script"))
        packet = _state_packet(engine)
        assert packet["vibe"]["energy"] >= 0.0
        assert packet["vibe"]["focus_density"] >= 0.0
        assert packet["vibe"]["health"] >= 0.0
        assert packet["vibe"]["health"] == 0.0  # should bottom out
        assert packet["cognitive"]["urgency_index"] >= 0.0
        assert packet["cognitive"]["confidence_score"] >= 0.0


# ---------------------------------------------------------------------------
# State packet integrity
# ---------------------------------------------------------------------------


class TestStatePacketIntegrity:
    def test_all_three_keys_present(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        packet = _state_packet(engine)
        assert set(packet.keys()) == {"cognitive", "telemetry", "vibe"}

    def test_json_serialisable(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.STAGE_STARTED, stage="script"))
        bus.publish(_event(
            EventType.STAGE_COMPLETED, stage="script",
            metadata={"execution_time_ms": 1200},
        ))
        packet = _state_packet(engine)
        dumped = json.dumps(packet, ensure_ascii=False)
        assert isinstance(dumped, str)
        recovered = json.loads(dumped)
        assert recovered["cognitive"]["current_stage"] == "scripting"

    def test_round_trip_preserves_values(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.STAGE_STARTED, stage="publish"))
        bus.publish(_event(
            EventType.STAGE_COMPLETED, stage="publish",
            metadata={"execution_time_ms": 800},
        ))
        packet = _state_packet(engine)
        assert packet["cognitive"]["current_stage"] == "publishing"
        assert packet["telemetry"]["items_processed"] >= 1
        assert packet["telemetry"]["items_accepted"] >= 1


# ---------------------------------------------------------------------------
# Executor events
# ---------------------------------------------------------------------------


class TestExecutorEvents:
    def test_executor_completed_increments_accepted(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.EXECUTOR_STARTED))
        bus.publish(_event(EventType.EXECUTOR_COMPLETED))
        packet = _state_packet(engine)
        assert packet["telemetry"]["items_accepted"] >= 1

    def test_executor_failed_increments_rejected(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.EXECUTOR_FAILED))
        packet = _state_packet(engine)
        assert packet["telemetry"]["items_rejected"] >= 1

    def test_executor_resumed_sets_processing(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.EXECUTOR_RESUMED))
        packet = _state_packet(engine)
        assert packet["cognitive"]["operational_status"] == "processing"

    def test_executor_cancelled_increments_rejected(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        bus.publish(_event(EventType.EXECUTOR_CANCELLED))
        packet = _state_packet(engine)
        assert packet["telemetry"]["items_rejected"] >= 1


# ---------------------------------------------------------------------------
# Reset
# ---------------------------------------------------------------------------


class TestReset:
    def test_reset_clears_all_counters(self) -> None:
        bus = EventBus()
        engine = PresenceEngine(bus)
        bus.publish(_event(EventType.PIPELINE_STARTED))
        for _ in range(5):
            bus.publish(_event(EventType.STAGE_STARTED, stage="script"))
            bus.publish(_event(EventType.STAGE_COMPLETED, stage="script"))
        bus.publish(_event(EventType.STAGE_FAILED, stage="render"))
        # Now reset
        engine.reset()
        packet = _state_packet(engine)
        assert packet["telemetry"]["items_processed"] == 0
        assert packet["telemetry"]["items_rejected"] == 0
        assert packet["telemetry"]["items_accepted"] == 0
        assert packet["vibe"]["health"] == 1.0
        assert packet["vibe"]["energy"] == 0.3


# ---------------------------------------------------------------------------
# Thread safety
# ---------------------------------------------------------------------------


class TestThreadSafety:
    def test_concurrent_reads_and_writes(self) -> None:
        """Publish events and read state packets from multiple threads."""
        bus = EventBus()
        engine = PresenceEngine(bus)

        errors: list[Exception] = []

        def publisher() -> None:
            for i in range(100):
                bus.publish(_event(
                    EventType.STAGE_STARTED, stage="script",
                    execution_id=f"pub_{i}",
                ))

        def reader() -> None:
            for _ in range(50):
                try:
                    packet = _state_packet(engine)
                    assert "cognitive" in packet
                    assert "telemetry" in packet
                    assert "vibe" in packet
                except Exception as e:
                    errors.append(e)

        threads = [
            threading.Thread(target=publisher),
            threading.Thread(target=reader),
            threading.Thread(target=reader),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors, f"Thread safety violations: {errors}"
        # At least some items were processed
        assert _state_packet(engine)["telemetry"]["items_processed"] > 0
