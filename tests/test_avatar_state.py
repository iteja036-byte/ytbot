from __future__ import annotations

import pytest

from app.pipeline.avatar_state import (
    AvatarAnimationState,
    AvatarRoom,
    AvatarVisualState,
    AvatarSpeechPayload,
    visual_state_to_dict,
    visual_state_from_dict,
    speech_payload_to_dict,
    speech_payload_from_dict,
    visual_state_to_event,
    speech_to_event,
)
from app.pipeline.event_bus import EventType

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def sample_visual() -> AvatarVisualState:
    return AvatarVisualState(
        current_animation_state=AvatarAnimationState.DEEP_THINKING,
        emotional_valence=0.65,
        processing_subtask="Analyzing retention spikes at second 45",
        target_environment_room=AvatarRoom.CONTROL_ROOM,
    )


@pytest.fixture
def sample_speech() -> AvatarSpeechPayload:
    return AvatarSpeechPayload(
        audio_stream_url_or_path="/tmp/tts/output_001.wav",
        text_transcript="Retention drops at second 45 indicate a pacing issue.",
        duration_ms=3200,
        mouth_cue_timestamps=(0.0, 0.3, 0.7, 1.2, 1.8, 2.5, 3.2),
    )


# ---------------------------------------------------------------------------
# AvatarVisualState — construction & validation
# ---------------------------------------------------------------------------


class TestAvatarVisualState:
    def test_valid_state(self, sample_visual: AvatarVisualState) -> None:
        assert sample_visual.current_animation_state == AvatarAnimationState.DEEP_THINKING
        assert sample_visual.emotional_valence == 0.65
        assert sample_visual.target_environment_room == AvatarRoom.CONTROL_ROOM

    def test_valence_clamp_below(self) -> None:
        with pytest.raises(ValueError, match="emotional_valence"):
            AvatarVisualState(
                current_animation_state=AvatarAnimationState.IDLE_AMBIENT,
                emotional_valence=-1.5,
                processing_subtask="testing",
                target_environment_room=AvatarRoom.LAB,
            )

    def test_valence_clamp_above(self) -> None:
        with pytest.raises(ValueError, match="emotional_valence"):
            AvatarVisualState(
                current_animation_state=AvatarAnimationState.IDLE_AMBIENT,
                emotional_valence=1.1,
                processing_subtask="testing",
                target_environment_room=AvatarRoom.LAB,
            )

    def test_valence_boundary_low(self) -> None:
        state = AvatarVisualState(
            current_animation_state=AvatarAnimationState.CELEBRATING,
            emotional_valence=-1.0,
            processing_subtask="testing",
            target_environment_room=AvatarRoom.HOVER_TIMELINE,
        )
        assert state.emotional_valence == -1.0

    def test_valence_boundary_high(self) -> None:
        state = AvatarVisualState(
            current_animation_state=AvatarAnimationState.CELEBRATING,
            emotional_valence=1.0,
            processing_subtask="testing",
            target_environment_room=AvatarRoom.HOVER_TIMELINE,
        )
        assert state.emotional_valence == 1.0

    def test_empty_subtask(self) -> None:
        with pytest.raises(ValueError, match="processing_subtask"):
            AvatarVisualState(
                current_animation_state=AvatarAnimationState.IDLE_AMBIENT,
                emotional_valence=0.0,
                processing_subtask="   ",
                target_environment_room=AvatarRoom.SAT_STATION,
            )

    def test_immutable(self, sample_visual: AvatarVisualState) -> None:
        with pytest.raises(AttributeError):
            sample_visual.emotional_valence = 0.0  # type: ignore[misc]


# ---------------------------------------------------------------------------
# AvatarSpeechPayload — construction & validation
# ---------------------------------------------------------------------------


class TestAvatarSpeechPayload:
    def test_valid_payload(self, sample_speech: AvatarSpeechPayload) -> None:
        assert sample_speech.audio_stream_url_or_path == "/tmp/tts/output_001.wav"
        assert sample_speech.duration_ms == 3200
        assert len(sample_speech.mouth_cue_timestamps) == 7

    def test_null_audio_url(self) -> None:
        payload = AvatarSpeechPayload(
            audio_stream_url_or_path=None,
            text_transcript="Hello",
            duration_ms=500,
            mouth_cue_timestamps=(),
        )
        assert payload.audio_stream_url_or_path is None

    def test_empty_audio_url_rejected(self) -> None:
        with pytest.raises(ValueError, match="audio_stream_url_or_path"):
            AvatarSpeechPayload(
                audio_stream_url_or_path="   ",
                text_transcript="Hello",
                duration_ms=500,
                mouth_cue_timestamps=(),
            )

    def test_empty_transcript(self) -> None:
        with pytest.raises(ValueError, match="text_transcript"):
            AvatarSpeechPayload(
                audio_stream_url_or_path=None,
                text_transcript="",
                duration_ms=500,
                mouth_cue_timestamps=(),
            )

    def test_negative_duration(self) -> None:
        with pytest.raises(ValueError, match="duration_ms"):
            AvatarSpeechPayload(
                audio_stream_url_or_path=None,
                text_transcript="Hello",
                duration_ms=-100,
                mouth_cue_timestamps=(),
            )

    def test_zero_duration(self) -> None:
        payload = AvatarSpeechPayload(
            audio_stream_url_or_path=None,
            text_transcript="Hello",
            duration_ms=0,
            mouth_cue_timestamps=(),
        )
        assert payload.duration_ms == 0

    def test_negative_timestamp(self) -> None:
        with pytest.raises(ValueError, match="mouth_cue_timestamps\\[0\\]"):
            AvatarSpeechPayload(
                audio_stream_url_or_path=None,
                text_transcript="Hello",
                duration_ms=500,
                mouth_cue_timestamps=(-0.1,),
            )

    def test_immutable(self, sample_speech: AvatarSpeechPayload) -> None:
        with pytest.raises(AttributeError):
            sample_speech.text_transcript = "edited"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Serialization round-trips
# ---------------------------------------------------------------------------


class TestVisualStateSerialization:
    def test_round_trip(self, sample_visual: AvatarVisualState) -> None:
        data = visual_state_to_dict(sample_visual)
        recovered = visual_state_from_dict(data)
        assert recovered == sample_visual
        assert recovered.current_animation_state == AvatarAnimationState.DEEP_THINKING
        assert recovered.target_environment_room == AvatarRoom.CONTROL_ROOM
        assert recovered.emotional_valence == 0.65

    def test_payload_type_discriminator(self, sample_visual: AvatarVisualState) -> None:
        data = visual_state_to_dict(sample_visual)
        assert data["_payload_type"] == "AvatarVisualState"

    def test_from_dict_maps_enums(self) -> None:
        state = visual_state_from_dict({
            "current_animation_state": "system_critical",
            "emotional_valence": -0.8,
            "processing_subtask": "Recovering from timeout",
            "target_environment_room": "sat_station",
            "_payload_type": "AvatarVisualState",
        })
        assert state.current_animation_state == AvatarAnimationState.SYSTEM_CRITICAL
        assert state.target_environment_room == AvatarRoom.SAT_STATION
        assert state.emotional_valence == -0.8


class TestSpeechPayloadSerialization:
    def test_round_trip(self, sample_speech: AvatarSpeechPayload) -> None:
        data = speech_payload_to_dict(sample_speech)
        recovered = speech_payload_from_dict(data)
        assert recovered == sample_speech
        assert recovered.duration_ms == 3200
        assert len(recovered.mouth_cue_timestamps) == 7

    def test_payload_type_discriminator(self, sample_speech: AvatarSpeechPayload) -> None:
        data = speech_payload_to_dict(sample_speech)
        assert data["_payload_type"] == "AvatarSpeechPayload"

    def test_null_audio_round_trip(self) -> None:
        payload = AvatarSpeechPayload(
            audio_stream_url_or_path=None,
            text_transcript="Hello",
            duration_ms=300,
            mouth_cue_timestamps=(0.0, 0.15, 0.3),
        )
        data = speech_payload_to_dict(payload)
        recovered = speech_payload_from_dict(data)
        assert recovered == payload
        assert recovered.audio_stream_url_or_path is None

    def test_list_conversion(self) -> None:
        """Dict stores list; round-trip converts back to tuple."""
        payload = AvatarSpeechPayload(
            audio_stream_url_or_path=None,
            text_transcript="Test",
            duration_ms=100,
            mouth_cue_timestamps=(0.0, 0.5),
        )
        data = speech_payload_to_dict(payload)
        assert isinstance(data["mouth_cue_timestamps"], list)
        recovered = speech_payload_from_dict(data)
        assert isinstance(recovered.mouth_cue_timestamps, tuple)


# ---------------------------------------------------------------------------
# EventBus bridge
# ---------------------------------------------------------------------------


class TestEventBridge:
    def test_visual_state_to_event(self, sample_visual: AvatarVisualState) -> None:
        event = visual_state_to_event(
            sample_visual, execution_id="exec_av_001", message="frame update",
        )
        assert event.event_type == EventType.AVATAR_VISUAL_STATE
        assert event.execution_id == "exec_av_001"
        assert event.stage == "avatar"
        assert event.status == "updated"
        assert event.message == "frame update"
        assert event.metadata["_payload_type"] == "AvatarVisualState"
        assert event.metadata["emotional_valence"] == 0.65

    def test_speech_to_event(self, sample_speech: AvatarSpeechPayload) -> None:
        event = speech_to_event(
            sample_speech, execution_id="exec_sp_002", duration_ms=3200,
        )
        assert event.event_type == EventType.AVATAR_SPEECH
        assert event.execution_id == "exec_sp_002"
        assert event.stage == "avatar"
        assert event.status == "broadcast"
        assert event.metadata["_payload_type"] == "AvatarSpeechPayload"
        assert event.metadata["duration_ms"] == 3200

    def test_visual_event_bus_publish(self, sample_visual: AvatarVisualState) -> None:
        """Confirm the event can round-trip through EventBus."""
        from app.pipeline.event_bus import EventBus

        bus = EventBus()
        received: list = []

        bus.subscribe(EventType.AVATAR_VISUAL_STATE, handler=lambda e: received.append(e))

        event = visual_state_to_event(sample_visual, execution_id="exec_bus")
        bus.publish(event)

        assert len(received) == 1
        assert received[0].execution_id == "exec_bus"
        assert received[0].metadata["current_animation_state"] == "deep_thinking"
