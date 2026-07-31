from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from app.pipeline.event_bus import EventType, PipelineEvent

_LOG = logging.getLogger("app.pipeline.domain_models")


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class Severity(str, Enum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARN = "WARN"
    ERROR = "ERROR"
    FATAL = "FATAL"


class SceneStatus(str, Enum):
    PENDING = "PENDING"
    GENERATING = "GENERATING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


class VideoPhase(str, Enum):
    """Structured progress phases for a single video-generation job.

    Emitted as the ``phase`` field of ``SCENE_PROGRESS`` event metadata
    so consumers (frontend log viewer, dashboards) can render a
    per-scene lifecycle without parsing free-text messages.
    """

    WORKFLOW_CREATION = "workflow_creation"
    UPLOAD = "upload"
    QUEUED = "queued"
    PROCESSING = "processing"
    DOWNLOADING = "downloading"
    COMPLETE = "complete"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class GeneratedVideo:
    """Provenance record for one successfully generated scene video.

    Attached to ``PipelineContext.generated_videos`` so downstream
    stages (e.g. MovieCompiler) and the API layer can reference every
    provider-produced MP4 without re-parsing ``SceneContract`` fields.
    """

    scene_id: str
    output_path: str
    format: str = "mp4"
    width: int | None = None
    height: int | None = None
    fps: int | None = None
    duration_seconds: float | None = None
    provider: str = ""
    provider_job_id: str | None = None
    seed: int | None = None
    file_size_bytes: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_id": self.scene_id,
            "output_path": self.output_path,
            "format": self.format,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "duration_seconds": self.duration_seconds,
            "provider": self.provider,
            "provider_job_id": self.provider_job_id,
            "seed": self.seed,
            "file_size_bytes": self.file_size_bytes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GeneratedVideo":
        return cls(
            scene_id=data.get("scene_id", ""),
            output_path=data.get("output_path", ""),
            format=data.get("format", "mp4"),
            width=data.get("width"),
            height=data.get("height"),
            fps=data.get("fps"),
            duration_seconds=data.get("duration_seconds"),
            provider=data.get("provider", ""),
            provider_job_id=data.get("provider_job_id"),
            seed=data.get("seed"),
            file_size_bytes=data.get("file_size_bytes"),
        )


# ---------------------------------------------------------------------------
# EventV1 — typed external event envelope
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EventV1:
    schema_version: Literal["1.0"] = "1.0"
    job_id: str = ""
    stage: str | None = None
    progress: float = 0.0
    severity: Severity = Severity.INFO
    timestamp: str = ""
    message: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    event_type: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "job_id": self.job_id,
            "stage": self.stage,
            "progress": self.progress,
            "severity": self.severity.value,
            "timestamp": self.timestamp,
            "message": self.message,
            "payload": self.payload,
            "event_type": self.event_type,
        }


# ---------------------------------------------------------------------------
# SceneContract — per-shot generation state
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SceneContract:
    scene_id: str = ""
    job_id: str = ""
    prompt: str = ""
    visual_prompt: str = ""
    voiceover: str = ""
    sound_design: str = ""
    status: SceneStatus = SceneStatus.PENDING
    # -- Cinematic metadata (populated by ScenePlannerStage, 2026-07-29) --
    title: str = ""
    narrative_goal: str = ""
    visual_description: str = ""
    estimated_duration_seconds: int = 0
    camera_direction: str = ""
    emotional_tone: str = ""
    transition_type: str = ""
    characters_present: tuple[str, ...] = ()
    # -- Prompt optimization (populated by PromptOptimizerStage) -----
    optimized_prompt: str = ""
    negative_prompt: str = ""
    provider_hint: str = ""
    # -- Provenance --------------------------------------------------
    started_at: str | None = None
    completed_at: str | None = None
    output_path: str | None = None


# ---------------------------------------------------------------------------
# PipelineJob — run-level aggregate
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PipelineJob:
    job_id: str = ""
    prompt: str = ""
    current_stage: str | None = None
    status: str = "pending"
    created_at: str = ""
    updated_at: str = ""
    scenes: tuple[SceneContract, ...] = ()


# ---------------------------------------------------------------------------
# Severity derivation
# ---------------------------------------------------------------------------


def _derive_severity(event_type: EventType) -> Severity:
    base = event_type.value
    if "failed" in base or "error" in base:
        return Severity.ERROR
    if "cancelled" in base:
        return Severity.WARN
    if "retrying" in base or "skipped" in base:
        return Severity.WARN
    if "checkpoint" in base or "log" in base:
        return Severity.DEBUG
    if "avatar" in base:
        return Severity.DEBUG
    return Severity.INFO


# ---------------------------------------------------------------------------
# Converters: PipelineEvent ↔ EventV1
# ---------------------------------------------------------------------------


def event_v1_from_pipeline_event(
    event: PipelineEvent,
    *,
    job_id: str | None = None,
    progress: float = 0.0,
) -> EventV1:
    return EventV1(
        schema_version="1.0",
        job_id=job_id or event.execution_id,
        stage=event.stage,
        progress=progress,
        severity=_derive_severity(event.event_type),
        timestamp=event.occurred_at,
        message=event.message,
        payload={
            "duration_ms": event.duration_ms,
            "status": event.status,
            **dict(event.metadata),
        },
        event_type=event.event_type.value,
    )


def pipeline_event_from_event_v1(ev: EventV1) -> PipelineEvent:
    event_type_str = ev.event_type
    try:
        event_type = EventType(event_type_str)
    except ValueError:
        _LOG.warning("Unknown event_type %r, falling back to JOB_LIFECYCLE", event_type_str)
        event_type = EventType.JOB_LIFECYCLE

    payload = dict(ev.payload)
    duration_ms = payload.pop("duration_ms", 0)
    status = payload.pop("status", "")

    return PipelineEvent(
        event_type=event_type,
        execution_id=ev.job_id,
        stage=ev.stage,
        occurred_at=ev.timestamp,
        duration_ms=duration_ms,
        status=status,
        message=ev.message,
        metadata=payload,
    )


# ---------------------------------------------------------------------------
# SceneContract helpers
# ---------------------------------------------------------------------------


def create_scene(
    *,
    job_id: str,
    prompt: str,
    visual_prompt: str = "",
    voiceover: str = "",
    sound_design: str = "",
) -> SceneContract:
    return SceneContract(
        scene_id=uuid.uuid4().hex[:12],
        job_id=job_id,
        prompt=prompt,
        visual_prompt=visual_prompt,
        voiceover=voiceover,
        sound_design=sound_design,
        status=SceneStatus.PENDING,
    )


def scene_started(scene: SceneContract) -> SceneContract:
    return SceneContract(
        scene_id=scene.scene_id,
        job_id=scene.job_id,
        prompt=scene.prompt,
        visual_prompt=scene.visual_prompt,
        voiceover=scene.voiceover,
        sound_design=scene.sound_design,
        status=SceneStatus.GENERATING,
        started_at=datetime.now(timezone.utc).isoformat(),
        completed_at=None,
        output_path=None,
        optimized_prompt=scene.optimized_prompt,
        negative_prompt=scene.negative_prompt,
        provider_hint=scene.provider_hint,
    )


def scene_completed(
    scene: SceneContract,
    *,
    output_path: str | None = None,
) -> SceneContract:
    return SceneContract(
        scene_id=scene.scene_id,
        job_id=scene.job_id,
        prompt=scene.prompt,
        visual_prompt=scene.visual_prompt,
        voiceover=scene.voiceover,
        sound_design=scene.sound_design,
        status=SceneStatus.COMPLETE,
        started_at=scene.started_at,
        completed_at=datetime.now(timezone.utc).isoformat(),
        output_path=output_path,
        optimized_prompt=scene.optimized_prompt,
        negative_prompt=scene.negative_prompt,
        provider_hint=scene.provider_hint,
    )


def scene_failed(scene: SceneContract) -> SceneContract:
    return SceneContract(
        scene_id=scene.scene_id,
        job_id=scene.job_id,
        prompt=scene.prompt,
        visual_prompt=scene.visual_prompt,
        voiceover=scene.voiceover,
        sound_design=scene.sound_design,
        status=SceneStatus.FAILED,
        started_at=scene.started_at,
        completed_at=datetime.now(timezone.utc).isoformat(),
        output_path=None,
        optimized_prompt=scene.optimized_prompt,
        negative_prompt=scene.negative_prompt,
        provider_hint=scene.provider_hint,
    )
