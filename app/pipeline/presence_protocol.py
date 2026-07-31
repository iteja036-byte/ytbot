"""Presence Protocol — analytical & emotional state contracts for the Presence Engine.

Phase B of the roadmap. These schemas describe the system's cognitive and
affective state at a moment in time, fully decoupled from any UI framework,
rendering layer, or presentation styling.

Each class serialises to a flat JSON object with no nested structures.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class ProductionStage(str, Enum):
    """The high-level pipeline stage currently active in the system."""

    RESEARCH = "research"
    PLANNING = "planning"
    SCRIPTING = "scripting"
    GENERATING = "generating"
    EDITING = "editing"
    PUBLISHING = "publishing"


class OperationalStatus(str, Enum):
    """The system's present operational mode."""

    IDLE = "idle"
    PROCESSING = "processing"
    PAUSED_FOR_REVIEW = "paused_for_review"
    RECOVERING_FROM_ERROR = "recovering_from_error"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SystemCognitiveState:
    """Explicit analytical & emotional state of the production pipeline.

    Consumed by the Presence Engine to drive system-level UI displays,
    dashboard indicators, and high-level user feedback.
    """

    current_stage: ProductionStage
    operational_status: OperationalStatus
    urgency_index: float
    confidence_score: float

    def __post_init__(self) -> None:
        if not 0.0 <= self.urgency_index <= 1.0:
            raise ValueError(
                f"urgency_index must be in [0.0, 1.0], got {self.urgency_index}"
            )
        if not 0.0 <= self.confidence_score <= 1.0:
            raise ValueError(
                f"confidence_score must be in [0.0, 1.0], got {self.confidence_score}"
            )


@dataclass(frozen=True, slots=True)
class GranularTelemetryMetrics:
    """Fine-grained production counters and activity description.

    Every integer is monotonic within a single pipeline execution; the
    consumer should treat them as delta-able snapshots.
    """

    items_processed: int
    items_rejected: int
    items_accepted: int
    activity_log_string: str
    estimated_remaining_seconds: float

    def __post_init__(self) -> None:
        if self.items_processed < 0:
            raise ValueError(
                f"items_processed must be >= 0, got {self.items_processed}"
            )
        if self.items_rejected < 0:
            raise ValueError(
                f"items_rejected must be >= 0, got {self.items_rejected}"
            )
        if self.items_accepted < 0:
            raise ValueError(
                f"items_accepted must be >= 0, got {self.items_accepted}"
            )
        if not self.activity_log_string.strip():
            raise ValueError("activity_log_string must be non-empty")
        if self.estimated_remaining_seconds < 0.0:
            raise ValueError(
                f"estimated_remaining_seconds must be >= 0.0, "
                f"got {self.estimated_remaining_seconds}"
            )


@dataclass(frozen=True, slots=True)
class SystemVibeVector:
    """Affective vector driving ambient visual parameters on the UI.

    Each component is a normalised [0.0, 1.0] scalar that the presentation
    layer maps to animation speeds, particle velocity, lighting tightness,
    hologram focal depth, or any other continuous visual parameter.
    """

    energy: float
    focus_density: float
    health: float

    def __post_init__(self) -> None:
        if not 0.0 <= self.energy <= 1.0:
            raise ValueError(
                f"energy must be in [0.0, 1.0], got {self.energy}"
            )
        if not 0.0 <= self.focus_density <= 1.0:
            raise ValueError(
                f"focus_density must be in [0.0, 1.0], got {self.focus_density}"
            )
        if not 0.0 <= self.health <= 1.0:
            raise ValueError(
                f"health must be in [0.0, 1.0], got {self.health}"
            )


# ---------------------------------------------------------------------------
# Serialisation helpers  —  each schema ↔ flat dict
# ---------------------------------------------------------------------------


_COGNITIVE_PAYLOAD_TYPE = "SystemCognitiveState"
_TELEMETRY_PAYLOAD_TYPE = "GranularTelemetryMetrics"
_VIBE_PAYLOAD_TYPE = "SystemVibeVector"


def cognitive_state_to_dict(state: SystemCognitiveState) -> dict[str, Any]:
    """Flatten a ``SystemCognitiveState`` to a JSON-compatible dict."""
    return {
        "_payload_type": _COGNITIVE_PAYLOAD_TYPE,
        "current_stage": state.current_stage.value,
        "operational_status": state.operational_status.value,
        "urgency_index": state.urgency_index,
        "confidence_score": state.confidence_score,
    }


def cognitive_state_from_dict(data: dict[str, Any]) -> SystemCognitiveState:
    """Recover a ``SystemCognitiveState`` from a dict."""
    return SystemCognitiveState(
        current_stage=ProductionStage(data["current_stage"]),
        operational_status=OperationalStatus(data["operational_status"]),
        urgency_index=data["urgency_index"],
        confidence_score=data["confidence_score"],
    )


def telemetry_to_dict(metrics: GranularTelemetryMetrics) -> dict[str, Any]:
    """Flatten ``GranularTelemetryMetrics`` to a JSON-compatible dict."""
    return {
        "_payload_type": _TELEMETRY_PAYLOAD_TYPE,
        "items_processed": metrics.items_processed,
        "items_rejected": metrics.items_rejected,
        "items_accepted": metrics.items_accepted,
        "activity_log_string": metrics.activity_log_string,
        "estimated_remaining_seconds": metrics.estimated_remaining_seconds,
    }


def telemetry_from_dict(data: dict[str, Any]) -> GranularTelemetryMetrics:
    """Recover ``GranularTelemetryMetrics`` from a dict."""
    return GranularTelemetryMetrics(
        items_processed=data["items_processed"],
        items_rejected=data["items_rejected"],
        items_accepted=data["items_accepted"],
        activity_log_string=data["activity_log_string"],
        estimated_remaining_seconds=data["estimated_remaining_seconds"],
    )


def vibe_vector_to_dict(vibe: SystemVibeVector) -> dict[str, Any]:
    """Flatten a ``SystemVibeVector`` to a JSON-compatible dict."""
    return {
        "_payload_type": _VIBE_PAYLOAD_TYPE,
        "energy": vibe.energy,
        "focus_density": vibe.focus_density,
        "health": vibe.health,
    }


def vibe_vector_from_dict(data: dict[str, Any]) -> SystemVibeVector:
    """Recover a ``SystemVibeVector`` from a dict."""
    return SystemVibeVector(
        energy=data["energy"],
        focus_density=data["focus_density"],
        health=data["health"],
    )
