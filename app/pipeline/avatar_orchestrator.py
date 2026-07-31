from __future__ import annotations

import logging
from typing import Protocol

from app.pipeline.avatar_state import (
    AvatarAnimationState,
    AvatarRoom,
    AvatarVisualState,
)
from app.pipeline.event_bus import EventBus, EventType, PipelineEvent

_LOG = logging.getLogger("app.pipeline.avatar_orchestrator")

# ---------------------------------------------------------------------------
# Stage-to-visual lookup table
# ---------------------------------------------------------------------------

_STAGE_MAP: dict[str, tuple[AvatarAnimationState, AvatarRoom]] = {
    # Research / Planning
    "research": (AvatarAnimationState.DEEP_THINKING, AvatarRoom.LAB),
    "planner": (AvatarAnimationState.DEEP_THINKING, AvatarRoom.LAB),
    "plan": (AvatarAnimationState.DEEP_THINKING, AvatarRoom.LAB),
    # Script / Voice / Asset Collection
    "script": (AvatarAnimationState.CRAFTING_ASSETS, AvatarRoom.HOVER_TIMELINE),
    "voiceover": (AvatarAnimationState.CRAFTING_ASSETS, AvatarRoom.HOVER_TIMELINE),
    "voice": (AvatarAnimationState.CRAFTING_ASSETS, AvatarRoom.HOVER_TIMELINE),
    "asset_collection": (AvatarAnimationState.CRAFTING_ASSETS, AvatarRoom.HOVER_TIMELINE),
    "asset": (AvatarAnimationState.CRAFTING_ASSETS, AvatarRoom.HOVER_TIMELINE),
    # Video Gen / Editing / Rendering
    "video_gen": (AvatarAnimationState.RENDERING_CHARGING, AvatarRoom.CONTROL_ROOM),
    "video": (AvatarAnimationState.RENDERING_CHARGING, AvatarRoom.CONTROL_ROOM),
    "editing": (AvatarAnimationState.RENDERING_CHARGING, AvatarRoom.CONTROL_ROOM),
    "edit": (AvatarAnimationState.RENDERING_CHARGING, AvatarRoom.CONTROL_ROOM),
    "rendering": (AvatarAnimationState.RENDERING_CHARGING, AvatarRoom.CONTROL_ROOM),
    "render": (AvatarAnimationState.RENDERING_CHARGING, AvatarRoom.CONTROL_ROOM),
    # Publishing / Upload
    "publishing": (AvatarAnimationState.RENDERING_CHARGING, AvatarRoom.SAT_STATION),
    "publish": (AvatarAnimationState.RENDERING_CHARGING, AvatarRoom.SAT_STATION),
    "uploading": (AvatarAnimationState.RENDERING_CHARGING, AvatarRoom.SAT_STATION),
    "upload": (AvatarAnimationState.RENDERING_CHARGING, AvatarRoom.SAT_STATION),
}

_DEFAULT_ANIM = AvatarAnimationState.IDLE_AMBIENT
_DEFAULT_ROOM = AvatarRoom.CONTROL_ROOM

# ---------------------------------------------------------------------------
# Valence lookups
# ---------------------------------------------------------------------------

_VALENCE_BY_EVENT: dict[EventType, float] = {
    EventType.PIPELINE_STARTED: 0.6,
    EventType.PIPELINE_COMPLETED: 1.0,
    EventType.PIPELINE_FAILED: -0.9,
    EventType.PIPELINE_CANCELLED: -0.3,
    EventType.STAGE_STARTED: 0.5,
    EventType.STAGE_COMPLETED: 0.8,
    EventType.STAGE_FAILED: -0.6,
    EventType.STAGE_SKIPPED: 0.1,
    EventType.STAGE_RETRYING: -0.4,
    EventType.CHECKPOINT_CREATED: 0.3,
    EventType.EXECUTOR_STARTED: 0.4,
    EventType.EXECUTOR_COMPLETED: 0.7,
    EventType.EXECUTOR_FAILED: -0.7,
    EventType.EXECUTOR_RESUMED: 0.2,
    EventType.EXECUTOR_CANCELLED: -0.5,
    EventType.JOB_LIFECYCLE: 0.0,
}

# ---------------------------------------------------------------------------
# Transport protocol
# ---------------------------------------------------------------------------


class AvatarTransport(Protocol):
    """Abstract transport that delivers avatar visual states to the UI layer.

    Implementations may write to a WebSocket broadcast, a local state
    store, or a logging sink for testing.
    """

    def emit(self, state: AvatarVisualState) -> None: ...


class LoggingTransport:
    """Null transport that logs every emitted state — useful for testing."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger or _LOG

    def emit(self, state: AvatarVisualState) -> None:
        self._logger.info(
            "avatar_state anim=%s valence=%.2f room=%s subtask=%r",
            state.current_animation_state.value,
            state.emotional_valence,
            state.target_environment_room.value,
            state.processing_subtask,
        )


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def _lookup_stage(stage: str) -> tuple[AvatarAnimationState, AvatarRoom]:
    """Map a normalized stage name to (animation, room).

    Returns the default pair when the stage is unknown.
    """
    key = stage.lower().strip()
    if key in _STAGE_MAP:
        return _STAGE_MAP[key]
    # Prefix match as a fallback for compound stage names
    # e.g. "video_gen/720p"  →  matches "video_gen" prefix
    for prefix, (anim, room) in _STAGE_MAP.items():
        if key.startswith(prefix):
            return anim, room
    _LOG.debug("orchestrator.unmapped_stage stage=%r using_defaults", stage)
    return _DEFAULT_ANIM, _DEFAULT_ROOM


def _extract_subtask(event: PipelineEvent, stage: str) -> str:
    """Extract a human-readable processing subtask from the event."""
    # Prefer explicit metadata field
    meta = event.metadata
    for key in ("current_subtask_description", "stage_name", "asset_output_summary"):
        val = meta.get(key) if meta else None
        if val and isinstance(val, str) and val.strip():
            return val.strip()
    # Fall back to event message
    if event.message and event.message.strip():
        return event.message.strip()
    # Last resort: event type + stage
    return f"{event.event_type.value} — {stage or 'unknown'}"


def _lookup_valence(event_type: EventType) -> float:
    """Look up the base emotional valence for an event type.

    Returns 0.0 (neutral) for unrecognised event types.
    """
    return _VALENCE_BY_EVENT.get(event_type, 0.0)


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------


class AvatarOrchestrator:
    """Bridges pipeline events to avatar visual state via deterministic reduction.

    Subscribes to :class:`EventBus` and maps each ``PipelineEvent`` through
    :meth:`reduce_pipeline_to_avatar_state`, emitting the resulting
    ``AvatarVisualState`` to the injected ``transport``.

    Thread-safe as long as the injected ``EventBus`` and ``transport`` are
    themselves thread-safe.
    """

    def __init__(
        self,
        event_bus: EventBus,
        transport: AvatarTransport | None = None,
        initial_room: AvatarRoom = _DEFAULT_ROOM,
    ) -> None:
        self._event_bus = event_bus
        self._transport = transport
        self._last_room: AvatarRoom = initial_room
        self._subscribe()

    # -- public query --------------------------------------------------------

    @property
    def current_room(self) -> AvatarRoom:
        """The room from the most recently emitted avatar state."""
        return self._last_room

    # -- internal: event wiring ----------------------------------------------

    def _subscribe(self) -> None:
        """Subscribe to every **non-avatar** ``EventType`` on the bus.

        Avatar events are excluded to prevent feedback loops.
        """
        exclude = {EventType.AVATAR_VISUAL_STATE, EventType.AVATAR_SPEECH}
        for et in EventType:
            if et not in exclude:
                self._event_bus.subscribe(et, handler=self._on_event)

    def _on_event(self, event: PipelineEvent) -> None:
        """Reduce a single pipeline event and emit the result."""
        state = self.reduce_pipeline_to_avatar_state(
            event,
            current_room=self._last_room,
        )
        self._last_room = state.target_environment_room
        if self._transport is not None:
            self._transport.emit(state)

    # -- core reduction ------------------------------------------------------

    @staticmethod
    def reduce_pipeline_to_avatar_state(
        event: PipelineEvent,
        current_room: AvatarRoom = _DEFAULT_ROOM,
    ) -> AvatarVisualState:
        """Deterministic mapping from a ``PipelineEvent`` to ``AvatarVisualState``.

        Pure function — the result depends only on the event and the
        ``current_room`` parameter (used exclusively by retry/failure
        transitions that must preserve the existing environment).

        Parameters
        ----------
        event:
            The pipeline event to reduce.
        current_room:
            The room from the previous visual state. Only meaningful for
            retry and failure transitions that stay in the current room.

        Returns
        -------
        AvatarVisualState
            A frozen snapshot ready for transport to the UI layer.
        """
        stage = (event.stage or "").lower().strip()
        et = event.event_type

        # -- Event-type-specific overrides -----------------------------------

        if et in (EventType.STAGE_RETRYING, EventType.STAGE_FAILED):
            return AvatarVisualState(
                current_animation_state=AvatarAnimationState.SYSTEM_CRITICAL,
                emotional_valence=_lookup_valence(et),
                processing_subtask=_extract_subtask(event, stage),
                target_environment_room=current_room,
            )

        if et == EventType.PIPELINE_COMPLETED:
            return AvatarVisualState(
                current_animation_state=AvatarAnimationState.CELEBRATING,
                emotional_valence=1.0,
                processing_subtask=_extract_subtask(event, stage),
                target_environment_room=current_room,
            )

        if et == EventType.PIPELINE_FAILED:
            return AvatarVisualState(
                current_animation_state=AvatarAnimationState.SYSTEM_CRITICAL,
                emotional_valence=-0.9,
                processing_subtask=_extract_subtask(event, stage),
                target_environment_room=current_room,
            )

        if et == EventType.PIPELINE_STARTED:
            return AvatarVisualState(
                current_animation_state=AvatarAnimationState.IDLE_AMBIENT,
                emotional_valence=0.6,
                processing_subtask=_extract_subtask(event, stage),
                target_environment_room=_DEFAULT_ROOM,
            )

        if et == EventType.PIPELINE_CANCELLED:
            return AvatarVisualState(
                current_animation_state=AvatarAnimationState.IDLE_AMBIENT,
                emotional_valence=-0.3,
                processing_subtask=_extract_subtask(event, stage),
                target_environment_room=_DEFAULT_ROOM,
            )

        if et == EventType.STAGE_COMPLETED:
            anim, room = _lookup_stage(stage)
            return AvatarVisualState(
                current_animation_state=anim,
                emotional_valence=0.8,
                processing_subtask=_extract_subtask(event, stage),
                target_environment_room=room,
            )

        # -- Default path: stage-driven mapping ------------------------------

        # STAGE_STARTED, STAGE_SKIPPED, CHECKPOINT_CREATED,
        # EXECUTOR_*, JOB_LIFECYCLE,  etc.
        anim, room = _lookup_stage(stage)
        valence = _lookup_valence(et)

        return AvatarVisualState(
            current_animation_state=anim,
            emotional_valence=valence,
            processing_subtask=_extract_subtask(event, stage),
            target_environment_room=room,
        )
