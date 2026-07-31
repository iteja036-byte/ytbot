from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping

from app.pipeline.event_bus import EventType, PipelineEvent

_LOG = logging.getLogger("app.pipeline.event_payloads")

# ---------------------------------------------------------------------------
# Extended event types
# ---------------------------------------------------------------------------

# Existing EventType enum is extended via these string constants for consumers
# that import from this module. The enum itself lives in event_bus.py.
# To use: register these into EventType if preferred, or reference directly.
STAGE_PROGRESS = "stage.progress"
STAGE_RECOVERABLE_ERROR = "stage.recoverable_error"
STAGE_CRITICAL_FAILURE = "stage.critical_failure"


# ---------------------------------------------------------------------------
# Typed payloads  (matching existing @dataclass(frozen=True, slots=True) convention)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StageStartedPayload:
    """Emitted the moment a stage begins execution."""

    stage_name: str
    expected_duration_ms: int
    motivational_seed_context: str

    def __post_init__(self) -> None:
        if self.expected_duration_ms < 0:
            raise ValueError(
                f"expected_duration_ms must be >= 0, got {self.expected_duration_ms}"
            )
        if not self.stage_name.strip():
            raise ValueError("stage_name must be non-empty")


@dataclass(frozen=True, slots=True)
class StageProgressUpdatePayload:
    """Live progress during a long-running stage."""

    stage_name: str
    percent_complete: float
    current_subtask_description: str

    def __post_init__(self) -> None:
        if not 0.0 <= self.percent_complete <= 100.0:
            raise ValueError(
                f"percent_complete must be in [0, 100], got {self.percent_complete}"
            )
        if not self.stage_name.strip():
            raise ValueError("stage_name must be non-empty")


@dataclass(frozen=True, slots=True)
class StageRecoverableErrorPayload:
    """A non-fatal error that triggered a retry."""

    stage_name: str
    error_message: str
    retry_attempt_count: int
    backoff_seconds: float

    def __post_init__(self) -> None:
        if self.retry_attempt_count < 0:
            raise ValueError(
                f"retry_attempt_count must be >= 0, got {self.retry_attempt_count}"
            )
        if self.backoff_seconds < 0:
            raise ValueError(
                f"backoff_seconds must be >= 0, got {self.backoff_seconds}"
            )
        if not self.stage_name.strip():
            raise ValueError("stage_name must be non-empty")
        if not self.error_message.strip():
            raise ValueError("error_message must be non-empty")


@dataclass(frozen=True, slots=True)
class StageCriticalFailurePayload:
    """A terminal stage failure requiring user intervention."""

    stage_name: str
    terminal_error_code: str
    user_action_required: str

    def __post_init__(self) -> None:
        if not self.stage_name.strip():
            raise ValueError("stage_name must be non-empty")
        if not self.terminal_error_code.strip():
            raise ValueError("terminal_error_code must be non-empty")
        if not self.user_action_required.strip():
            raise ValueError("user_action_required must be non-empty")


@dataclass(frozen=True, slots=True)
class StageCompletedPayload:
    """Emitted when a stage finishes successfully."""

    stage_name: str
    execution_time_ms: int
    asset_output_summary: str

    def __post_init__(self) -> None:
        if self.execution_time_ms < 0:
            raise ValueError(
                f"execution_time_ms must be >= 0, got {self.execution_time_ms}"
            )
        if not self.stage_name.strip():
            raise ValueError("stage_name must be non-empty")


# ---------------------------------------------------------------------------
# Payload → PipelineEvent factory
# ---------------------------------------------------------------------------

_EVENT_TYPE_MAP: Mapping[type, EventType] = {
    StageStartedPayload: EventType.STAGE_STARTED,
    StageProgressUpdatePayload: STAGE_PROGRESS,  # type: ignore[type-abstract]
    StageRecoverableErrorPayload: STAGE_RECOVERABLE_ERROR,  # type: ignore[type-abstract]
    StageCriticalFailurePayload: STAGE_CRITICAL_FAILURE,  # type: ignore[type-abstract]
    StageCompletedPayload: EventType.STAGE_COMPLETED,
}


def event_from_payload(
    payload: StageStartedPayload
    | StageProgressUpdatePayload
    | StageRecoverableErrorPayload
    | StageCriticalFailurePayload
    | StageCompletedPayload,
    *,
    execution_id: str,
    duration_ms: int = 0,
    message: str = "",
) -> PipelineEvent:
    """Build a fully-typed :class:`PipelineEvent` from a typed payload.

    The payload is serialised into ``metadata`` for backward compatibility
    with existing subscribers. Consumers that need the typed form can
    extract it via :func:`payload_from_event`.
    """
    payload_type = type(payload)
    event_type = _EVENT_TYPE_MAP.get(payload_type)
    if event_type is None:
        raise TypeError(f"Unrecognised payload type: {payload_type.__name__}")

    meta: dict[str, Any] = {
        "_payload_type": payload_type.__name__,
        "stage_name": payload.stage_name,
    }

    if isinstance(payload, StageStartedPayload):
        meta["expected_duration_ms"] = payload.expected_duration_ms
        meta["motivational_seed_context"] = payload.motivational_seed_context
    elif isinstance(payload, StageProgressUpdatePayload):
        meta["percent_complete"] = payload.percent_complete
        meta["current_subtask_description"] = payload.current_subtask_description
    elif isinstance(payload, StageRecoverableErrorPayload):
        meta["error_message"] = payload.error_message
        meta["retry_attempt_count"] = payload.retry_attempt_count
        meta["backoff_seconds"] = payload.backoff_seconds
    elif isinstance(payload, StageCriticalFailurePayload):
        meta["terminal_error_code"] = payload.terminal_error_code
        meta["user_action_required"] = payload.user_action_required
    elif isinstance(payload, StageCompletedPayload):
        meta["execution_time_ms"] = payload.execution_time_ms
        meta["asset_output_summary"] = payload.asset_output_summary

    return PipelineEvent(
        event_type=event_type,
        execution_id=execution_id,
        stage=payload.stage_name,
        occurred_at=datetime.now(timezone.utc).isoformat(),
        duration_ms=duration_ms,
        status=event_type.value.split(".")[-1]
        if isinstance(event_type, EventType)
        else event_type.split(".")[-1],
        message=message or f"stage={payload.stage_name}",
        metadata=meta,
    )


# ---------------------------------------------------------------------------
# PipelineEvent → typed payload extraction
# ---------------------------------------------------------------------------


def payload_from_event(
    event: PipelineEvent,
) -> (
    StageStartedPayload
    | StageProgressUpdatePayload
    | StageRecoverableErrorPayload
    | StageCriticalFailurePayload
    | StageCompletedPayload
    | None
):
    """Reverse of :func:`event_from_payload` — recover the typed payload from a ``PipelineEvent``'s metadata."""
    meta = dict(event.metadata)
    payload_type = meta.get("_payload_type")

    if payload_type == "StageStartedPayload":
        return StageStartedPayload(
            stage_name=meta.get("stage_name", event.stage or ""),
            expected_duration_ms=meta.get("expected_duration_ms", 0),
            motivational_seed_context=meta.get("motivational_seed_context", ""),
        )
    if payload_type == "StageProgressUpdatePayload":
        return StageProgressUpdatePayload(
            stage_name=meta.get("stage_name", event.stage or ""),
            percent_complete=meta.get("percent_complete", 0.0),
            current_subtask_description=meta.get("current_subtask_description", ""),
        )
    if payload_type == "StageRecoverableErrorPayload":
        return StageRecoverableErrorPayload(
            stage_name=meta.get("stage_name", event.stage or ""),
            error_message=meta.get("error_message", ""),
            retry_attempt_count=meta.get("retry_attempt_count", 0),
            backoff_seconds=meta.get("backoff_seconds", 0.0),
        )
    if payload_type == "StageCriticalFailurePayload":
        return StageCriticalFailurePayload(
            stage_name=meta.get("stage_name", event.stage or ""),
            terminal_error_code=meta.get("terminal_error_code", ""),
            user_action_required=meta.get("user_action_required", ""),
        )
    if payload_type == "StageCompletedPayload":
        return StageCompletedPayload(
            stage_name=meta.get("stage_name", event.stage or ""),
            execution_time_ms=meta.get("execution_time_ms", 0),
            asset_output_summary=meta.get("asset_output_summary", ""),
        )

    return None
