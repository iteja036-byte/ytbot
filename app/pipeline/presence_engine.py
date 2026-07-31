"""PresenceEngine — translates pipeline events into Presence Protocol state.

Listens to the internal EventBus and maintains a thread-safe, in-memory
snapshot of ``SystemCognitiveState``, ``GranularTelemetryMetrics``, and
``SystemVibeVector``, updated deterministically on every event.

Call ``get_state_packet()`` from any thread to obtain an atomic JSON-ready
payload for broadcasting.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from app.pipeline.event_bus import EventBus, EventType, PipelineEvent
from app.pipeline.presence_protocol import (
    GranularTelemetryMetrics,
    OperationalStatus,
    ProductionStage,
    SystemCognitiveState,
    SystemVibeVector,
    cognitive_state_to_dict,
    telemetry_to_dict,
    vibe_vector_to_dict,
)

_LOG = logging.getLogger("app.pipeline.presence_engine")

# ---------------------------------------------------------------------------
# Stage-name mapping
# ---------------------------------------------------------------------------

_STAGE_MAP: dict[str, ProductionStage] = {
    "research": ProductionStage.RESEARCH,
    "planner": ProductionStage.PLANNING,
    "plan": ProductionStage.PLANNING,
    "script": ProductionStage.SCRIPTING,
    "voiceover": ProductionStage.SCRIPTING,
    "voice": ProductionStage.SCRIPTING,
    "asset_collection": ProductionStage.GENERATING,
    "asset": ProductionStage.GENERATING,
    "video_gen": ProductionStage.GENERATING,
    "video": ProductionStage.GENERATING,
    "editing": ProductionStage.EDITING,
    "edit": ProductionStage.EDITING,
    "rendering": ProductionStage.EDITING,
    "render": ProductionStage.EDITING,
    "publishing": ProductionStage.PUBLISHING,
    "publish": ProductionStage.PUBLISHING,
    "uploading": ProductionStage.PUBLISHING,
    "upload": ProductionStage.PUBLISHING,
}


def _map_stage(stage_str: str) -> ProductionStage | None:
    """Normalise a pipeline stage name into a ``ProductionStage`` enum member."""
    key = stage_str.lower().strip()
    if key in _STAGE_MAP:
        return _STAGE_MAP[key]
    for prefix, ps in _STAGE_MAP.items():
        if key.startswith(prefix):
            return ps
    return None


# ---------------------------------------------------------------------------
# Clamp helpers
# ---------------------------------------------------------------------------

def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


class PresenceEngine:
    """Thread-safe engine that maintains the live Presence Protocol snapshot.

    Subscribe to the ``EventBus`` on construction and update internal
    counters, status flags, and vibe values on every event.  Call
    :meth:`get_state_packet` from any thread to obtain an atomic view.
    """

    def __init__(
        self,
        event_bus: EventBus,
        *,
        initial_stage: ProductionStage = ProductionStage.RESEARCH,
        initial_status: OperationalStatus = OperationalStatus.IDLE,
    ) -> None:
        self._event_bus = event_bus
        self._lock = threading.RLock()

        # -- counters
        self._items_processed: int = 0
        self._items_rejected: int = 0
        self._items_accepted: int = 0
        self._error_count: int = 0
        self._retry_count: int = 0

        # -- derived floats
        self._stage: ProductionStage = initial_stage
        self._status: OperationalStatus = initial_status
        self._urgency: float = 0.0
        self._confidence: float = 0.5
        self._activity_log: str = "Awaiting pipeline start"
        self._remaining_sec: float = 0.0
        self._energy: float = 0.3
        self._focus_density: float = 0.3
        self._health: float = 1.0

        self._subscribe()

    # -------------------------------------------------------------------
    # public
    # -------------------------------------------------------------------

    def get_state_packet(self) -> dict[str, Any]:
        """Atomic snapshot of all three Presence Protocol schemas.

        Returns a dict with three keys (``cognitive``, ``telemetry``,
        ``vibe``) whose values are the flat JSON-safe dicts produced by
        the serialisation helpers from :mod:`presence_protocol`.
        """
        with self._lock:
            cognitive = SystemCognitiveState(
                current_stage=self._stage,
                operational_status=self._status,
                urgency_index=round(self._urgency, 4),
                confidence_score=round(self._confidence, 4),
            )
            telemetry = GranularTelemetryMetrics(
                items_processed=self._items_processed,
                items_rejected=self._items_rejected,
                items_accepted=self._items_accepted,
                activity_log_string=self._activity_log,
                estimated_remaining_seconds=round(self._remaining_sec, 2),
            )
            vibe = SystemVibeVector(
                energy=round(self._energy, 4),
                focus_density=round(self._focus_density, 4),
                health=round(self._health, 4),
            )
            return {
                "cognitive": cognitive_state_to_dict(cognitive),
                "telemetry": telemetry_to_dict(telemetry),
                "vibe": vibe_vector_to_dict(vibe),
            }

    def reset(self) -> None:
        """Reset every counter and metric to its initial value."""
        with self._lock:
            self._items_processed = 0
            self._items_rejected = 0
            self._items_accepted = 0
            self._error_count = 0
            self._retry_count = 0
            self._stage = ProductionStage.RESEARCH
            self._status = OperationalStatus.IDLE
            self._urgency = 0.0
            self._confidence = 0.5
            self._activity_log = "Reset"
            self._remaining_sec = 0.0
            self._energy = 0.3
            self._focus_density = 0.3
            self._health = 1.0

    # -------------------------------------------------------------------
    # internal — EventBus wiring
    # -------------------------------------------------------------------

    def _subscribe(self) -> None:
        """Subscribe to every non-avatar ``EventType``."""
        exclude = {EventType.AVATAR_VISUAL_STATE, EventType.AVATAR_SPEECH}
        for et in EventType:
            if et not in exclude:
                self._event_bus.subscribe(et, handler=self._on_event)

    def _on_event(self, event: PipelineEvent) -> None:
        """Thread-safe entry point — acquire the lock and update state."""
        with self._lock:
            self._update(event)

    # -------------------------------------------------------------------
    # internal — state mutation  (always called under self._lock)
    # -------------------------------------------------------------------

    def _update(self, event: PipelineEvent) -> None:
        """Deterministic state transition for a single event.

        All arithmetic clamps values to ``[0.0, 1.0]`` to guarantee the
        frozen dataclass constructors never raise.
        """
        et = event.event_type
        stage_str = (event.stage or "").lower().strip()
        meta = dict(event.metadata) if event.metadata else {}

        # -- pipeline-level events ---------------------------------------

        if et == EventType.PIPELINE_STARTED:
            self.reset()
            self._status = OperationalStatus.PROCESSING
            self._activity_log = "Pipeline initiated"
            return

        if et == EventType.PIPELINE_COMPLETED:
            self._status = OperationalStatus.IDLE
            self._urgency = 0.0
            self._confidence = _clamp(self._confidence + 0.15)
            self._energy = 0.9
            self._focus_density = 0.5
            self._remaining_sec = 0.0
            self._activity_log = "Pipeline complete"
            return

        if et == EventType.PIPELINE_FAILED:
            self._status = OperationalStatus.RECOVERING_FROM_ERROR
            self._health = _clamp(self._health - 0.25)
            self._energy = 0.2
            self._focus_density = 0.4
            self._activity_log = str(meta.get("message", "Pipeline failure"))
            return

        if et == EventType.PIPELINE_CANCELLED:
            self._status = OperationalStatus.IDLE
            self._urgency = 0.0
            self._activity_log = "Pipeline cancelled"
            return

        # -- stage-level events ------------------------------------------

        if et == EventType.STAGE_STARTED:
            mapped = _map_stage(stage_str)
            if mapped is not None:
                self._stage = mapped
            self._status = OperationalStatus.PROCESSING
            self._items_processed += 1
            expected = meta.get("expected_duration_ms", 0)
            if isinstance(expected, (int, float)) and expected > 0:
                self._remaining_sec = expected / 1000.0
            self._activity_log = (
                str(meta.get("current_subtask_description"))
                or str(meta.get("stage_name"))
                or stage_str
                or "Stage started"
            )
            self._energy = _clamp(self._energy + 0.12)
            self._focus_density = _clamp(self._focus_density + 0.08)
            self._urgency = _clamp(self._urgency + 0.05)
            return

        if et == EventType.STAGE_COMPLETED:
            self._items_accepted += 1
            self._confidence = _clamp(self._confidence + 0.05)
            self._energy = _clamp(self._energy - 0.03)  # settle after burst
            exec_ms = meta.get("execution_time_ms", 0)
            if isinstance(exec_ms, (int, float)) and exec_ms > 0:
                self._remaining_sec = max(0.0, self._remaining_sec - exec_ms / 1000.0)
            summary = meta.get("asset_output_summary")
            self._activity_log = str(summary) if summary else f"{stage_str} complete"
            self._urgency = _clamp(self._urgency - 0.03)
            return

        if et == EventType.STAGE_FAILED:
            self._items_rejected += 1
            self._error_count += 1
            self._status = OperationalStatus.RECOVERING_FROM_ERROR
            self._health = _clamp(self._health - 0.10)
            self._confidence = _clamp(self._confidence - 0.10)
            self._energy = _clamp(self._energy - 0.15)
            self._focus_density = _clamp(self._focus_density - 0.10)
            self._urgency = _clamp(self._urgency + 0.15)
            err = meta.get("error_message")
            self._activity_log = str(err) if err else f"{stage_str} failed"
            return

        if et == EventType.STAGE_RETRYING:
            self._retry_count += 1
            self._status = OperationalStatus.RECOVERING_FROM_ERROR
            self._health = _clamp(self._health - 0.04)
            self._energy = _clamp(self._energy - 0.08)
            self._urgency = _clamp(self._urgency + 0.12)
            msg = meta.get("message")
            self._activity_log = str(msg) if msg else f"Retrying {stage_str}"
            return

        if et == EventType.STAGE_SKIPPED:
            self._items_rejected += 1
            self._activity_log = f"{stage_str} skipped"
            return

        # -- executor-level events ---------------------------------------

        if et == EventType.EXECUTOR_STARTED:
            self._energy = _clamp(self._energy + 0.08)
            return

        if et == EventType.EXECUTOR_COMPLETED:
            self._items_accepted += 1
            self._energy = _clamp(self._energy - 0.03)
            return

        if et == EventType.EXECUTOR_FAILED:
            self._items_rejected += 1
            self._error_count += 1
            self._health = _clamp(self._health - 0.06)
            return

        if et == EventType.EXECUTOR_RESUMED:
            self._status = OperationalStatus.PROCESSING
            self._energy = _clamp(self._energy + 0.05)
            return

        if et == EventType.EXECUTOR_CANCELLED:
            self._items_rejected += 1
            return

        # -- other -------------------------------------------------------

        if et == EventType.CHECKPOINT_CREATED:
            self._items_processed += 1
            self._focus_density = _clamp(self._focus_density + 0.02)
            return

        if et == EventType.JOB_LIFECYCLE:
            self._items_processed += 1
            return
