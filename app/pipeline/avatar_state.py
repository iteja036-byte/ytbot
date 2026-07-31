from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from app.pipeline.event_bus import EventType, PipelineEvent

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class AvatarAnimationState(str, Enum):
    """High-level animation loop driving the avatar's rig at any given moment."""

    IDLE_AMBIENT = "idle_ambient"
    DEEP_THINKING = "deep_thinking"
    CRAFTING_ASSETS = "crafting_assets"
    RENDERING_CHARGING = "rendering_charging"
    SYSTEM_CRITICAL = "system_critical"
    CELEBRATING = "celebrating"


class AvatarRoom(str, Enum):
    """Diegetic environment rendered behind the avatar."""

    CONTROL_ROOM = "control_room"
    LAB = "lab"
    HOVER_TIMELINE = "hover_timeline"
    SAT_STATION = "sat_station"


# ---------------------------------------------------------------------------
# Contracts
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AvatarVisualState:
    """Immutable snapshot of the avatar's visual presentation layer.

    Consumed by the UI renderer to drive animation, environment, and
    emotional-expression parameters each frame.
    """

    current_animation_state: AvatarAnimationState
    emotional_valence: float
    processing_subtask: str
    target_environment_room: AvatarRoom

    def __post_init__(self) -> None:
        if not -1.0 <= self.emotional_valence <= 1.0:
            raise ValueError(
                f"emotional_valence must be in [-1.0, 1.0], "
                f"got {self.emotional_valence}"
            )
        if not self.processing_subtask.strip():
            raise ValueError("processing_subtask must be non-empty")


@dataclass(frozen=True, slots=True)
class AvatarSpeechPayload:
    """Complete speech segment with lip-sync timing data.

    The avatar renderer uses *mouth_cue_timestamps* to drive a blend-shape
    or bone-driven mouth rig in lockstep with the audio track.
    """

    audio_stream_url_or_path: str | None
    text_transcript: str
    duration_ms: int
    mouth_cue_timestamps: tuple[float, ...]

    def __post_init__(self) -> None:
        if self.duration_ms < 0:
            raise ValueError(
                f"duration_ms must be >= 0, got {self.duration_ms}"
            )
        if not self.text_transcript.strip():
            raise ValueError("text_transcript must be non-empty")
        if self.audio_stream_url_or_path is not None:
            if not self.audio_stream_url_or_path.strip():
                raise ValueError(
                    "audio_stream_url_or_path must be non-empty if provided"
                )
        for i, t in enumerate(self.mouth_cue_timestamps):
            if t < 0.0:
                raise ValueError(
                    f"mouth_cue_timestamps[{i}] must be >= 0, got {t}"
                )


# ---------------------------------------------------------------------------
# Serialization helpers  —  AvatarVisualState ↔ dict
# ---------------------------------------------------------------------------


_VISUAL_STATE_PAYLOAD_TYPE = "AvatarVisualState"


def visual_state_to_dict(state: AvatarVisualState) -> dict[str, Any]:
    """Flatten an ``AvatarVisualState`` to a JSON-compatible dict."""
    return {
        "_payload_type": _VISUAL_STATE_PAYLOAD_TYPE,
        "current_animation_state": state.current_animation_state.value,
        "emotional_valence": state.emotional_valence,
        "processing_subtask": state.processing_subtask,
        "target_environment_room": state.target_environment_room.value,
    }


def visual_state_from_dict(data: dict[str, Any]) -> AvatarVisualState:
    """Recover an ``AvatarVisualState`` from a dict produced by :func:`visual_state_to_dict`."""
    return AvatarVisualState(
        current_animation_state=AvatarAnimationState(
            data["current_animation_state"]
        ),
        emotional_valence=data["emotional_valence"],
        processing_subtask=data["processing_subtask"],
        target_environment_room=AvatarRoom(data["target_environment_room"]),
    )


# ---------------------------------------------------------------------------
# Serialization helpers  —  AvatarSpeechPayload ↔ dict
# ---------------------------------------------------------------------------


_SPEECH_PAYLOAD_TYPE = "AvatarSpeechPayload"


def speech_payload_to_dict(payload: AvatarSpeechPayload) -> dict[str, Any]:
    """Flatten an ``AvatarSpeechPayload`` to a JSON-compatible dict."""
    return {
        "_payload_type": _SPEECH_PAYLOAD_TYPE,
        "audio_stream_url_or_path": payload.audio_stream_url_or_path,
        "text_transcript": payload.text_transcript,
        "duration_ms": payload.duration_ms,
        "mouth_cue_timestamps": list(payload.mouth_cue_timestamps),
    }


def speech_payload_from_dict(data: dict[str, Any]) -> AvatarSpeechPayload:
    """Recover an ``AvatarSpeechPayload`` from a dict produced by :func:`speech_payload_to_dict`."""
    return AvatarSpeechPayload(
        audio_stream_url_or_path=data["audio_stream_url_or_path"],
        text_transcript=data["text_transcript"],
        duration_ms=data["duration_ms"],
        mouth_cue_timestamps=tuple(data["mouth_cue_timestamps"]),
    )


# ---------------------------------------------------------------------------
# EventBus bridge  —  AvatarVisualState → PipelineEvent
# ---------------------------------------------------------------------------


def visual_state_to_event(
    state: AvatarVisualState,
    *,
    execution_id: str,
    duration_ms: int = 0,
    message: str = "",
) -> PipelineEvent:
    """Wrap an :class:`AvatarVisualState` into a :class:`PipelineEvent` for bus dispatch.

    The event type is set to ``avatar.visual_state`` so subscribers on
    the EventBus can filter on ``EventType.AVATAR_VISUAL_STATE``.
    """
    return PipelineEvent(
        event_type=EventType.AVATAR_VISUAL_STATE,
        execution_id=execution_id,
        stage="avatar",
        duration_ms=duration_ms,
        status="updated",
        message=message,
        metadata=visual_state_to_dict(state),
    )


# ---------------------------------------------------------------------------
# EventBus bridge  —  AvatarSpeechPayload → PipelineEvent
# ---------------------------------------------------------------------------


def speech_to_event(
    payload: AvatarSpeechPayload,
    *,
    execution_id: str,
    duration_ms: int = 0,
    message: str = "",
) -> PipelineEvent:
    """Wrap an :class:`AvatarSpeechPayload` into a :class:`PipelineEvent` for bus dispatch.

    The event type is set to ``avatar.speech`` so subscribers on
    the EventBus can filter on ``EventType.AVATAR_SPEECH``.
    """
    return PipelineEvent(
        event_type=EventType.AVATAR_SPEECH,
        execution_id=execution_id,
        stage="avatar",
        duration_ms=duration_ms,
        status="broadcast",
        message=message,
        metadata=speech_payload_to_dict(payload),
    )
