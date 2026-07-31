from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import assert_never

from app.pipeline.event_payloads import (
    StageStartedPayload,
    StageProgressUpdatePayload,
    StageRecoverableErrorPayload,
    StageCriticalFailurePayload,
    StageCompletedPayload,
)


# ---------------------------------------------------------------------------
# Character moods
# ---------------------------------------------------------------------------

class CharacterMood(str, Enum):
    """All possible emotional states of the UI character."""

    IDLE = "idle"
    FOCUS_CHARGING = "focus_charging"
    CELEBRATING = "celebrating"
    PANICKED_REPAIR = "panicked_repair"
    ANXIOUS_WAITING = "anxious_waiting"


# ---------------------------------------------------------------------------
# Output record
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class CharacterOutput:
    """Immutable result from the engine — one per ingested event."""

    mood: CharacterMood
    animation_token: str
    speech_text: str


# ---------------------------------------------------------------------------
# Transition table
# ---------------------------------------------------------------------------

# (from_mood, event_type_name) -> to_mood
# event_type_name matches the payload class name for dispatch.
_TRANSITIONS: dict[tuple[CharacterMood, str], CharacterMood] = {
    # IDLE — only a stage start wakes the character
    (CharacterMood.IDLE, "StageStartedPayload"): CharacterMood.FOCUS_CHARGING,

    # FOCUS_CHARGING — normal flow
    (CharacterMood.FOCUS_CHARGING, "StageStartedPayload"): CharacterMood.FOCUS_CHARGING,
    (CharacterMood.FOCUS_CHARGING, "StageProgressUpdatePayload"): CharacterMood.FOCUS_CHARGING,
    (CharacterMood.FOCUS_CHARGING, "StageCompletedPayload"): CharacterMood.CELEBRATING,
    (CharacterMood.FOCUS_CHARGING, "StageRecoverableErrorPayload"): CharacterMood.PANICKED_REPAIR,
    (CharacterMood.FOCUS_CHARGING, "StageCriticalFailurePayload"): CharacterMood.ANXIOUS_WAITING,

    # CELEBRATING — what happens next
    (CharacterMood.CELEBRATING, "StageStartedPayload"): CharacterMood.FOCUS_CHARGING,
    (CharacterMood.CELEBRATING, "StageProgressUpdatePayload"): CharacterMood.FOCUS_CHARGING,
    (CharacterMood.CELEBRATING, "StageCompletedPayload"): CharacterMood.CELEBRATING,
    (CharacterMood.CELEBRATING, "StageRecoverableErrorPayload"): CharacterMood.PANICKED_REPAIR,
    (CharacterMood.CELEBRATING, "StageCriticalFailurePayload"): CharacterMood.ANXIOUS_WAITING,

    # PANICKED_REPAIR — recovery / escalation
    (CharacterMood.PANICKED_REPAIR, "StageProgressUpdatePayload"): CharacterMood.FOCUS_CHARGING,
    (CharacterMood.PANICKED_REPAIR, "StageStartedPayload"): CharacterMood.FOCUS_CHARGING,
    (CharacterMood.PANICKED_REPAIR, "StageCompletedPayload"): CharacterMood.CELEBRATING,
    (CharacterMood.PANICKED_REPAIR, "StageRecoverableErrorPayload"): CharacterMood.PANICKED_REPAIR,
    (CharacterMood.PANICKED_REPAIR, "StageCriticalFailurePayload"): CharacterMood.ANXIOUS_WAITING,

    # ANXIOUS_WAITING — resolution paths
    (CharacterMood.ANXIOUS_WAITING, "StageStartedPayload"): CharacterMood.FOCUS_CHARGING,
    (CharacterMood.ANXIOUS_WAITING, "StageProgressUpdatePayload"): CharacterMood.FOCUS_CHARGING,
    (CharacterMood.ANXIOUS_WAITING, "StageCompletedPayload"): CharacterMood.CELEBRATING,
    (CharacterMood.ANXIOUS_WAITING, "StageRecoverableErrorPayload"): CharacterMood.PANICKED_REPAIR,
    (CharacterMood.ANXIOUS_WAITING, "StageCriticalFailurePayload"): CharacterMood.ANXIOUS_WAITING,
}

# ---------------------------------------------------------------------------
# Animation tokens — per (mood, event_type) with contextual variety
# ---------------------------------------------------------------------------

_ANIMATIONS: dict[tuple[CharacterMood, CharacterMood], list[str]] = {
    # IDLE → anything
    (CharacterMood.IDLE, CharacterMood.FOCUS_CHARGING): ["idle_awaken", "idle_ignite"],

    # FOCUS_CHARGING → (same or different)
    (CharacterMood.FOCUS_CHARGING, CharacterMood.FOCUS_CHARGING): [
        "focus_intensify", "focus_scan", "focus_process",
    ],
    (CharacterMood.FOCUS_CHARGING, CharacterMood.CELEBRATING): ["focus_soften", "focus_to_celebrate"],
    (CharacterMood.FOCUS_CHARGING, CharacterMood.PANICKED_REPAIR): ["focus_stutter", "focus_falter"],
    (CharacterMood.FOCUS_CHARGING, CharacterMood.ANXIOUS_WAITING): ["focus_shatter"],

    # CELEBRATING → anything
    (CharacterMood.CELEBRATING, CharacterMood.FOCUS_CHARGING): ["celebrate_to_focus"],
    (CharacterMood.CELEBRATING, CharacterMood.CELEBRATING): [
        "celebrate_burst", "celebrate_glow", "celebrate_spin",
    ],
    (CharacterMood.CELEBRATING, CharacterMood.PANICKED_REPAIR): ["celebrate_stutter"],
    (CharacterMood.CELEBRATING, CharacterMood.ANXIOUS_WAITING): ["celebrate_crash"],

    # PANICKED_REPAIR → anything
    (CharacterMood.PANICKED_REPAIR, CharacterMood.FOCUS_CHARGING): ["repair_to_focus"],
    (CharacterMood.PANICKED_REPAIR, CharacterMood.CELEBRATING): ["repair_to_celebrate"],
    (CharacterMood.PANICKED_REPAIR, CharacterMood.PANICKED_REPAIR): [
        "panic_flicker", "panic_reboot", "panic_recalibrate",
    ],
    (CharacterMood.PANICKED_REPAIR, CharacterMood.ANXIOUS_WAITING): ["panic_to_anxious"],

    # ANXIOUS_WAITING → anything
    (CharacterMood.ANXIOUS_WAITING, CharacterMood.FOCUS_CHARGING): ["anxious_to_focus"],
    (CharacterMood.ANXIOUS_WAITING, CharacterMood.CELEBRATING): ["anxious_to_celebrate"],
    (CharacterMood.ANXIOUS_WAITING, CharacterMood.PANICKED_REPAIR): ["anxious_to_panic"],
    (CharacterMood.ANXIOUS_WAITING, CharacterMood.ANXIOUS_WAITING): [
        "anxious_linger", "anxious_plead", "anxious_dim",
    ],
}

# ---------------------------------------------------------------------------
# Speech templates
# ---------------------------------------------------------------------------

def _pick(items: list[str], seed: str) -> str:
    """Deterministic-ish pick from a list based on a string seed."""
    return items[abs(hash(seed)) % len(items)]


def _speech_idle_started(p: StageStartedPayload) -> str:
    return (
        f"A new challenge materializes: {p.stage_name}. "
        f"{p.motivational_seed_context}"
    )


def _speech_focus_started(p: StageStartedPayload) -> str:
    return f"Entering stage {p.stage_name}. {p.motivational_seed_context}"


def _speech_focus_progress(p: StageProgressUpdatePayload) -> str:
    if p.percent_complete < 25:
        return f"Beginning {p.current_subtask_description}..."
    if p.percent_complete < 75:
        return f"Working: {p.current_subtask_description}"
    return f"Almost there — {p.current_subtask_description}"


def _speech_focus_error(p: StageRecoverableErrorPayload) -> str:
    return (
        f"Disturbance in {p.stage_name}: {p.error_message}. "
        f"Attempt {p.retry_attempt_count + 1} in {p.backoff_seconds:.1f}s."
    )


def _speech_focus_critical(p: StageCriticalFailurePayload) -> str:
    return (
        f"Critical failure in {p.stage_name} [{p.terminal_error_code}]. "
        f"{p.user_action_required}"
    )


def _speech_celebrate(p: StageCompletedPayload) -> str:
    return (
        f"{p.stage_name} complete! "
        f"({p.execution_time_ms}ms — {p.asset_output_summary})"
    )


def _speech_panic_repair(p: StageRecoverableErrorPayload) -> str:
    return (
        f"Recovering from {p.stage_name} error: {p.error_message}. "
        f"Retry {p.retry_attempt_count}."
    )


def _speech_panic_recovered(p: StageProgressUpdatePayload) -> str:
    return f"Stabilized. Resuming {p.stage_name} — {p.current_subtask_description}"


def _speech_anxious_waiting(p: StageCriticalFailurePayload) -> str:
    return (
        f"I am stalled at {p.stage_name} [{p.terminal_error_code}]. "
        f"{p.user_action_required}"
    )


def _speech_anxious_resolved_started(p: StageStartedPayload) -> str:
    return f"Guidance received. Recommencing {p.stage_name}. {p.motivational_seed_context}"


def _speech_anxious_resolved_progress(p: StageProgressUpdatePayload) -> str:
    return f"Resuming operations — {p.current_subtask_description}"


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

class CharacterEngine:
    """Pure-logic state machine mapping pipeline events → character output.

    Thread-safe by design: all state is owned by the caller.
    """

    def __init__(self, initial_mood: CharacterMood = CharacterMood.IDLE) -> None:
        self._mood: CharacterMood = initial_mood
        self._stage_name: str = ""
        self._retry_count: int = 0

    # -- read-only accessors ------------------------------------------------

    @property
    def mood(self) -> CharacterMood:
        return self._mood

    @property
    def stage_name(self) -> str:
        return self._stage_name

    @property
    def retry_count(self) -> int:
        return self._retry_count

    # -- core transition method ---------------------------------------------

    def ingest(
        self,
        payload: (
            StageStartedPayload
            | StageProgressUpdatePayload
            | StageRecoverableErrorPayload
            | StageCriticalFailurePayload
            | StageCompletedPayload
        ),
    ) -> CharacterOutput:
        from_mood = self._mood
        payload_type = type(payload).__name__

        # Assert: every valid mood has a defined transition for this event.
        next_mood = _TRANSITIONS.get((from_mood, payload_type))
        assert next_mood is not None, (
            f"No transition defined: mood={from_mood.value!r} event={payload_type!r}"
        )

        # Assert: the transition is legal — we never stay in a "bad" state
        # when a recovery event arrives.
        if from_mood == CharacterMood.PANICKED_REPAIR and isinstance(
            payload, (StageProgressUpdatePayload, StageStartedPayload)
        ):
            assert next_mood == CharacterMood.FOCUS_CHARGING, (
                f"PANICKED_REPAIR recovery must go to FOCUS_CHARGING, got {next_mood.value!r}"
            )

        self._mood = next_mood

        # Track metadata for speech generation.
        self._stage_name = payload.stage_name

        if isinstance(payload, StageRecoverableErrorPayload):
            self._retry_count = payload.retry_attempt_count
        elif isinstance(payload, (StageStartedPayload, StageProgressUpdatePayload)):
            self._retry_count = 0  # fresh start clears retry counter

        # -- animation token ------------------------------------------------
        candidates = _ANIMATIONS.get((from_mood, next_mood))
        assert candidates, (
            f"No animation token for transition ({from_mood.value!r} → {next_mood.value!r})"
        )
        animation_token = _pick(candidates, payload.stage_name)

        # -- speech text ----------------------------------------------------
        speech_text = self._generate_speech(payload, from_mood, next_mood)

        return CharacterOutput(
            mood=next_mood,
            animation_token=animation_token,
            speech_text=speech_text,
        )

    # -- speech generation --------------------------------------------------

    def _generate_speech(
        self,
        payload: (
            StageStartedPayload
            | StageProgressUpdatePayload
            | StageRecoverableErrorPayload
            | StageCriticalFailurePayload
            | StageCompletedPayload
        ),
        from_mood: CharacterMood,
        next_mood: CharacterMood,
    ) -> str:
        # Dispatch on payload type for clean, exhaustive matching.
        # Each arm considers the (from_mood, next_mood) context.

        if isinstance(payload, StageStartedPayload):
            if from_mood in (CharacterMood.PANICKED_REPAIR, CharacterMood.ANXIOUS_WAITING):
                return _speech_anxious_resolved_started(payload)
            if from_mood == CharacterMood.CELEBRATING:
                return f"Onward to {payload.stage_name}. {payload.motivational_seed_context}"
            if from_mood == CharacterMood.IDLE:
                return _speech_idle_started(payload)
            return _speech_focus_started(payload)

        if isinstance(payload, StageProgressUpdatePayload):
            if from_mood == CharacterMood.PANICKED_REPAIR:
                return _speech_panic_recovered(payload)
            if from_mood == CharacterMood.ANXIOUS_WAITING:
                return _speech_anxious_resolved_progress(payload)
            if from_mood == CharacterMood.CELEBRATING:
                return f"Continuing — {payload.current_subtask_description}"
            return _speech_focus_progress(payload)

        if isinstance(payload, StageCompletedPayload):
            return _speech_celebrate(payload)

        if isinstance(payload, StageRecoverableErrorPayload):
            if next_mood == CharacterMood.PANICKED_REPAIR:
                return _speech_panic_repair(payload)
            # Transitions out of PANICKED_REPAIR handled above;
            # this covers direct focus→error path.
            return _speech_focus_error(payload)

        if isinstance(payload, StageCriticalFailurePayload):
            if next_mood == CharacterMood.ANXIOUS_WAITING:
                return _speech_anxious_waiting(payload)
            return _speech_focus_critical(payload)

        assert_never(payload)  # type: ignore[arg-type]
