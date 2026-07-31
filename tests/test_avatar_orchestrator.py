from __future__ import annotations

from typing import Any

import pytest

from app.pipeline.avatar_orchestrator import (
    AvatarOrchestrator,
    AvatarTransport,
    LoggingTransport,
    _lookup_stage,
    _lookup_valence,
    _extract_subtask,
)
from app.pipeline.avatar_state import (
    AvatarAnimationState,
    AvatarRoom,
    AvatarVisualState,
)
from app.pipeline.event_bus import EventBus, EventType, PipelineEvent

# ---------------------------------------------------------------------------
# Spy transport for testing
# ---------------------------------------------------------------------------


class SpyTransport:
    """Records every emitted ``AvatarVisualState`` for later inspection."""

    def __init__(self) -> None:
        self.emitted: list[AvatarVisualState] = []

    def emit(self, state: AvatarVisualState) -> None:
        self.emitted.append(state)


# ---------------------------------------------------------------------------
# Helper: construct a minimal PipelineEvent
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Pure helper unit tests
# ---------------------------------------------------------------------------


class TestLookupStage:
    def test_research(self) -> None:
        anim, room = _lookup_stage("research")
        assert anim == AvatarAnimationState.DEEP_THINKING
        assert room == AvatarRoom.LAB

    def test_planner(self) -> None:
        anim, room = _lookup_stage("planner")
        assert anim == AvatarAnimationState.DEEP_THINKING
        assert room == AvatarRoom.LAB

    def test_script(self) -> None:
        anim, room = _lookup_stage("script")
        assert anim == AvatarAnimationState.CRAFTING_ASSETS
        assert room == AvatarRoom.HOVER_TIMELINE

    def test_voiceover(self) -> None:
        anim, room = _lookup_stage("voiceover")
        assert anim == AvatarAnimationState.CRAFTING_ASSETS
        assert room == AvatarRoom.HOVER_TIMELINE

    def test_video(self) -> None:
        anim, room = _lookup_stage("video")
        assert anim == AvatarAnimationState.RENDERING_CHARGING
        assert room == AvatarRoom.CONTROL_ROOM

    def test_editing(self) -> None:
        anim, room = _lookup_stage("editing")
        assert anim == AvatarAnimationState.RENDERING_CHARGING
        assert room == AvatarRoom.CONTROL_ROOM

    def test_publish(self) -> None:
        anim, room = _lookup_stage("publish")
        assert anim == AvatarAnimationState.RENDERING_CHARGING
        assert room == AvatarRoom.SAT_STATION

    def test_upload(self) -> None:
        anim, room = _lookup_stage("upload")
        assert anim == AvatarAnimationState.RENDERING_CHARGING
        assert room == AvatarRoom.SAT_STATION

    def test_unknown_stage(self) -> None:
        anim, room = _lookup_stage("unknown_garbage")
        assert anim == AvatarAnimationState.IDLE_AMBIENT
        assert room == AvatarRoom.CONTROL_ROOM

    def test_case_insensitive(self) -> None:
        anim, room = _lookup_stage("Script")
        assert anim == AvatarAnimationState.CRAFTING_ASSETS

    def test_whitespace_trimmed(self) -> None:
        anim, room = _lookup_stage("  planner  ")
        assert anim == AvatarAnimationState.DEEP_THINKING

    def test_prefix_fallback(self) -> None:
        """Compound stage names like 'video_gen/720p' match via prefix."""
        anim, room = _lookup_stage("video_gen/720p")
        assert anim == AvatarAnimationState.RENDERING_CHARGING
        assert room == AvatarRoom.CONTROL_ROOM


class TestLookupValence:
    def test_unknown_event_returns_neutral(self) -> None:
        assert _lookup_valence(EventType.JOB_LIFECYCLE) == 0.0

    def test_pipeline_completed(self) -> None:
        assert _lookup_valence(EventType.PIPELINE_COMPLETED) == 1.0

    def test_pipeline_failed(self) -> None:
        assert _lookup_valence(EventType.PIPELINE_FAILED) == -0.9

    def test_stage_retrying(self) -> None:
        assert _lookup_valence(EventType.STAGE_RETRYING) == -0.4


class TestExtractSubtask:
    def test_from_metadata_subtask(self) -> None:
        event = _event(stage="planner", metadata={
            "current_subtask_description": "Analyzing retention spikes",
        })
        assert _extract_subtask(event, "planner") == "Analyzing retention spikes"

    def test_from_metadata_stage_name(self) -> None:
        event = _event(stage="script", metadata={
            "stage_name": "Drafting voiceover script",
        })
        assert _extract_subtask(event, "script") == "Drafting voiceover script"

    def test_from_event_message(self) -> None:
        event = _event(stage="render", message="Rendering frame 47 of 230")
        assert _extract_subtask(event, "render") == "Rendering frame 47 of 230"

    def test_fallback_to_type_stage(self) -> None:
        event = _event(EventType.STAGE_STARTED, stage="planner")
        result = _extract_subtask(event, "planner")
        assert "stage.started" in result
        assert "planner" in result

    def test_blank_message_uses_fallback(self) -> None:
        event = _event(
            EventType.STAGE_STARTED,
            stage="planner",
            message="   ",
        )
        result = _extract_subtask(event, "planner")
        assert result.startswith("stage.started")


# ---------------------------------------------------------------------------
# Core reduction — AvatarOrchestrator.reduce_pipeline_to_avatar_state
# ---------------------------------------------------------------------------


class TestReduce:
    """Pure, deterministic function — same inputs always produce same output."""

    def test_research_planning_to_deep_thinking_lab(self) -> None:
        state = AvatarOrchestrator.reduce_pipeline_to_avatar_state(
            _event(stage="planner"),
        )
        assert state.current_animation_state == AvatarAnimationState.DEEP_THINKING
        assert state.target_environment_room == AvatarRoom.LAB
        assert state.emotional_valence == 0.5

    def test_script_to_crafting_assets_hover_timeline(self) -> None:
        state = AvatarOrchestrator.reduce_pipeline_to_avatar_state(
            _event(stage="script"),
        )
        assert state.current_animation_state == AvatarAnimationState.CRAFTING_ASSETS
        assert state.target_environment_room == AvatarRoom.HOVER_TIMELINE

    def test_video_to_rendering_charging_control_room(self) -> None:
        state = AvatarOrchestrator.reduce_pipeline_to_avatar_state(
            _event(stage="video"),
        )
        assert state.current_animation_state == AvatarAnimationState.RENDERING_CHARGING
        assert state.target_environment_room == AvatarRoom.CONTROL_ROOM

    def test_publish_to_rendering_charging_sat_station(self) -> None:
        state = AvatarOrchestrator.reduce_pipeline_to_avatar_state(
            _event(stage="publish"),
        )
        assert state.current_animation_state == AvatarAnimationState.RENDERING_CHARGING
        assert state.target_environment_room == AvatarRoom.SAT_STATION

    def test_retry_preserves_current_room_with_negative_valence(self) -> None:
        state = AvatarOrchestrator.reduce_pipeline_to_avatar_state(
            _event(EventType.STAGE_RETRYING, stage="video"),
            current_room=AvatarRoom.SAT_STATION,
        )
        assert state.current_animation_state == AvatarAnimationState.SYSTEM_CRITICAL
        assert state.target_environment_room == AvatarRoom.SAT_STATION
        assert state.emotional_valence < 0

    def test_failure_preserves_current_room(self) -> None:
        state = AvatarOrchestrator.reduce_pipeline_to_avatar_state(
            _event(EventType.STAGE_FAILED, stage="script"),
            current_room=AvatarRoom.HOVER_TIMELINE,
        )
        assert state.current_animation_state == AvatarAnimationState.SYSTEM_CRITICAL
        assert state.target_environment_room == AvatarRoom.HOVER_TIMELINE
        assert state.emotional_valence < 0

    def test_pipeline_completed_celebrates(self) -> None:
        state = AvatarOrchestrator.reduce_pipeline_to_avatar_state(
            _event(EventType.PIPELINE_COMPLETED),
            current_room=AvatarRoom.CONTROL_ROOM,
        )
        assert state.current_animation_state == AvatarAnimationState.CELEBRATING
        assert state.emotional_valence == 1.0
        assert state.target_environment_room == AvatarRoom.CONTROL_ROOM

    def test_pipeline_failed_critical(self) -> None:
        state = AvatarOrchestrator.reduce_pipeline_to_avatar_state(
            _event(EventType.PIPELINE_FAILED),
            current_room=AvatarRoom.LAB,
        )
        assert state.current_animation_state == AvatarAnimationState.SYSTEM_CRITICAL
        assert state.emotional_valence == -0.9

    def test_pipeline_started_idle(self) -> None:
        state = AvatarOrchestrator.reduce_pipeline_to_avatar_state(
            _event(EventType.PIPELINE_STARTED),
        )
        assert state.current_animation_state == AvatarAnimationState.IDLE_AMBIENT
        assert state.target_environment_room == AvatarRoom.CONTROL_ROOM

    def test_pipeline_cancelled_idle_negative(self) -> None:
        state = AvatarOrchestrator.reduce_pipeline_to_avatar_state(
            _event(EventType.PIPELINE_CANCELLED),
        )
        assert state.current_animation_state == AvatarAnimationState.IDLE_AMBIENT
        assert state.emotional_valence == -0.3

    def test_completed_stage_uses_stage_mapping(self) -> None:
        state = AvatarOrchestrator.reduce_pipeline_to_avatar_state(
            _event(EventType.STAGE_COMPLETED, stage="planner"),
        )
        assert state.current_animation_state == AvatarAnimationState.DEEP_THINKING
        assert state.target_environment_room == AvatarRoom.LAB
        assert state.emotional_valence == 0.8

    def test_pure_determinism(self) -> None:
        """Same inputs produce byte-identical results."""
        event = _event(EventType.STAGE_STARTED, stage="planner")
        a = AvatarOrchestrator.reduce_pipeline_to_avatar_state(event)
        b = AvatarOrchestrator.reduce_pipeline_to_avatar_state(event)
        assert a == b

    def test_valence_default_for_unknown_event_type(self) -> None:
        state = AvatarOrchestrator.reduce_pipeline_to_avatar_state(
            _event(EventType.JOB_LIFECYCLE, stage="planner"),
        )
        assert state.emotional_valence == 0.0


# ---------------------------------------------------------------------------
# Orchestrator integration
# ---------------------------------------------------------------------------


class TestOrchestratorEventBus:
    def test_subscribes_on_init_and_emits(self) -> None:
        bus = EventBus()
        spy = SpyTransport()
        AvatarOrchestrator(event_bus=bus, transport=spy)

        bus.publish(_event(EventType.STAGE_STARTED, stage="planner"))

        assert len(spy.emitted) == 1
        state = spy.emitted[0]
        assert state.current_animation_state == AvatarAnimationState.DEEP_THINKING
        assert state.target_environment_room == AvatarRoom.LAB

    def test_ignores_avatar_events_no_feedback_loop(self) -> None:
        bus = EventBus()
        spy = SpyTransport()
        AvatarOrchestrator(event_bus=bus, transport=spy)

        bus.publish(PipelineEvent(
            event_type=EventType.AVATAR_VISUAL_STATE,
            execution_id="loop_test",
        ))

        assert len(spy.emitted) == 0

    def test_ignores_avatar_speech_events(self) -> None:
        bus = EventBus()
        spy = SpyTransport()
        AvatarOrchestrator(event_bus=bus, transport=spy)

        bus.publish(PipelineEvent(
            event_type=EventType.AVATAR_SPEECH,
            execution_id="loop_test",
        ))

        assert len(spy.emitted) == 0

    def test_multiple_events_accumulate(self) -> None:
        bus = EventBus()
        spy = SpyTransport()
        AvatarOrchestrator(event_bus=bus, transport=spy)

        bus.publish(_event(EventType.STAGE_STARTED, stage="planner"))
        bus.publish(_event(EventType.STAGE_STARTED, stage="script"))

        assert len(spy.emitted) == 2
        assert spy.emitted[0].target_environment_room == AvatarRoom.LAB
        assert spy.emitted[1].target_environment_room == AvatarRoom.HOVER_TIMELINE

    def test_empty_transport_no_error(self) -> None:
        bus = EventBus()
        AvatarOrchestrator(event_bus=bus, transport=None)

        bus.publish(_event(EventType.STAGE_STARTED, stage="planner"))
        # No crash


class TestRoomTracking:
    """Room is sticky through retry and updated on normal transitions."""

    def test_retry_preserves_previous_room(self) -> None:
        bus = EventBus()
        spy = SpyTransport()
        AvatarOrchestrator(event_bus=bus, transport=spy)

        bus.publish(_event(EventType.STAGE_STARTED, stage="planner"))
        assert spy.emitted[0].target_environment_room == AvatarRoom.LAB

        bus.publish(_event(EventType.STAGE_RETRYING, stage="planner"))
        assert spy.emitted[1].current_animation_state == AvatarAnimationState.SYSTEM_CRITICAL
        assert spy.emitted[1].target_environment_room == AvatarRoom.LAB

    def test_room_updates_on_stage_transition(self) -> None:
        bus = EventBus()
        spy = SpyTransport()
        AvatarOrchestrator(event_bus=bus, transport=spy)

        bus.publish(_event(EventType.STAGE_STARTED, stage="planner"))
        assert spy.emitted[0].target_environment_room == AvatarRoom.LAB

        bus.publish(_event(EventType.STAGE_STARTED, stage="video"))
        assert spy.emitted[1].target_environment_room == AvatarRoom.CONTROL_ROOM

    def test_initial_room_custom(self) -> None:
        bus = EventBus()
        spy = SpyTransport()
        AvatarOrchestrator(
            event_bus=bus,
            transport=spy,
            initial_room=AvatarRoom.SAT_STATION,
        )

        bus.publish(_event(EventType.STAGE_RETRYING, stage="planner"))
        assert spy.emitted[0].target_environment_room == AvatarRoom.SAT_STATION


class TestCurrentRoomProperty:
    def test_reflects_last_state(self) -> None:
        bus = EventBus()
        spy = SpyTransport()
        orch = AvatarOrchestrator(event_bus=bus, transport=spy)

        assert orch.current_room == AvatarRoom.CONTROL_ROOM

        bus.publish(_event(EventType.STAGE_STARTED, stage="publish"))
        assert orch.current_room == AvatarRoom.SAT_STATION


# ---------------------------------------------------------------------------
# LoggingTransport
# ---------------------------------------------------------------------------


class TestLoggingTransport:
    def test_emit_does_not_raise(self) -> None:
        transport = LoggingTransport()
        state = AvatarVisualState(
            current_animation_state=AvatarAnimationState.IDLE_AMBIENT,
            emotional_valence=0.0,
            processing_subtask="testing",
            target_environment_room=AvatarRoom.CONTROL_ROOM,
        )
        transport.emit(state)  # no error
