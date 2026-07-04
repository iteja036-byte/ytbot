"""Production-grade editor agent (orchestration layer).

The editor agent is the **timeline director** of the video creation
platform. It receives a :class:`PipelineContext` that already contains
a :class:`ProductionPlan`, a :class:`KnowledgePackage`, a
:class:`ScriptPackage`, and an :class:`AssetPackage`. It returns a
fully-orchestrated :class:`EditedVideoPackage` that downstream agents
(Reviewer, Publisher) can consume.

This module is the **stable orchestration surface** for the entire
editing subsystem. It does not implement a single editing algorithm.
Every capability is delegated to a collaborator behind a Protocol:

==================================  =====================================
Subsystem                          Protocol
==================================  =====================================
Timeline Engine                    :class:`TimelineEngine`
Scene Director                     :class:`SceneDirector`
Pacing Engine                      :class:`PacingEngine`
Transition Engine                  :class:`TransitionEngine`
Camera Motion Engine               :class:`CameraMotionEngine`
Subtitle Engine                    :class:`SubtitleEngine`
Music Engine                       :class:`MusicEngine`
Sound Effects Engine               :class:`SoundEffectsEngine`
Color Engine                       :class:`ColorEngine`
Effects Engine                     :class:`EffectsEngine`
Thumbnail Engine                   :class:`ThumbnailEngine`
Render Engine                      :class:`RenderEngine`
Quality Engine                     :class:`QualityEngine`
==================================  =====================================

Hard rules
----------
* **No editing algorithms** live here. This module orchestrates; the
  engines implement.
* **No global state** - everything is constructor-injected.
* **No hard-coded provider** - every engine is a Protocol with a
  default implementation.
* **One public API** - :meth:`EditorAgent.edit(context)`.
* **Async-ready** - public methods are synchronous today but use no
  blocking assumptions that would prevent an async rewrite.
* **JSON-serializable** - every public dataclass round-trips through
  :meth:`to_dict` / :meth:`from_dict`.
* **Atomic persistence** - the package is written to ``.tmp`` and
  renamed via ``os.replace``.
* **Stable surface** - this file is allowed to evolve in
  backwards-compatible ways only.

Design pillars
--------------
* **One responsibility per collaborator** - timeline composition, scene
  direction, pacing, transitions, camera motion, subtitles, music, sfx,
  color, effects, thumbnails, render, and quality each live in their
  own Protocol.
* **Protocol-first** - every collaborator is a ``Protocol`` with a
  sensible default. Replacing an engine never touches the agent.
* **DI-first** - the agent is configured entirely through the
  constructor. ``edit()`` performs no instantiation.
* **Lifecycle-managed** - the engine follows a strict lifecycle:
  ``plan -> direct -> pace -> transitions -> camera -> subtitles ->
  music -> sfx -> color -> effects -> thumbnail -> render ->
  quality -> persist``. Each phase is optional; any phase can be
  skipped via configuration or per-call override.
* **Validation as a pure function** - the lifecycle validator emits
  a :class:`ValidationReport`; it never blocks execution.
* **Checkpointing** - the agent publishes :class:`CheckpointEvent`
  records that external observers (a UI, a queue, a database) can
  consume. The agent itself never persists them.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol, Sequence, runtime_checkable

from app.agents.planner import ProductionPlan
from app.agents.research import KnowledgePackage
from app.agents.asset_agent import AssetPackage
from app.script.script_agent import ScriptPackage
from app.pipeline.pipeline import PipelineContext

__all__ = [
    # --- Agent + engine ------------------------------------------------
    "EditorAgent",
    "EditorEngine",
    "EditorConfig",
    "EditorLifecycle",
    "EditorPhase",
    # --- Domain types --------------------------------------------------
    "EditedVideoPackage",
    "RenderResult",
    "RenderSegment",
    "SceneEdit",
    "TimelineTrack",
    "TrackKind",
    "TimelineClip",
    "PacingCurve",
    "TransitionSpec",
    "CameraMotionSpec",
    "SubtitleSegment",
    "MusicCue",
    "SfxCue",
    "ColorGrade",
    "EffectInstance",
    "ThumbnailCandidate",
    "QualityReport",
    "QualityCheck",
    "ValidationReport",
    "ValidationIssue",
    "CheckpointEvent",
    "CheckpointListener",
    "SubsystemHealth",
    # --- Engine protocols ---------------------------------------------
    "TimelineEngine",
    "SceneDirector",
    "PacingEngine",
    "TransitionEngine",
    "CameraMotionEngine",
    "SubtitleEngine",
    "MusicEngine",
    "SoundEffectsEngine",
    "ColorEngine",
    "EffectsEngine",
    "ThumbnailEngine",
    "RenderEngine",
    "QualityEngine",
    # --- Default implementations --------------------------------------
    "DefaultTimelineEngine",
    "DefaultSceneDirector",
    "DefaultPacingEngine",
    "DefaultTransitionEngine",
    "DefaultCameraMotionEngine",
    "DefaultSubtitleEngine",
    "DefaultMusicEngine",
    "DefaultSoundEffectsEngine",
    "DefaultColorEngine",
    "DefaultEffectsEngine",
    "DefaultThumbnailEngine",
    "DefaultRenderEngine",
    "DefaultQualityEngine",
    "LoggingCheckpointListener",
    "CompositeCheckpointListener",
    "NullCheckpointListener",
    # --- Lifecycle + validation ---------------------------------------
    "LifecycleValidator",
    "DefaultLifecycleValidator",
    # --- Exceptions ---------------------------------------------------
    "EditorError",
    "EditorConfigurationError",
    "EditorPhaseError",
    "EditorValidationError",
    "EditorRenderError",
    "EditorPersistenceError",
    "EditorSerializationError",
    "EditorSubsystemError",
    "EditorTimeoutError",
    "EditorCancellationError",
    # --- Helpers -------------------------------------------------------
    "create_package",
    "package_from_dict",
    "edit",
]


_LOG = logging.getLogger("app.editor.editor_agent")


# ---------------------------------------------------------------------------
# Constants / limits
# ---------------------------------------------------------------------------

EDITOR_PACKAGE_SCHEMA_VERSION = "1.0.0"
DEFAULT_RENDER_TIMEOUT_SEC = 600.0
DEFAULT_MAX_RENDER_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB

# The canonical lifecycle. Reordering or removing a phase is a breaking
# change in the public surface; add a new phase in
# :class:`EditorLifecycle` instead.
LIFECYCLE_PHASES: tuple[str, ...] = (
    "plan",
    "direct",
    "pace",
    "transitions",
    "camera",
    "subtitles",
    "music",
    "sfx",
    "color",
    "effects",
    "thumbnail",
    "render",
    "quality",
)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class EditorPhase(str, Enum):
    """All phases of the editorial lifecycle, in canonical order."""

    PLAN = "plan"
    DIRECT = "direct"
    PACE = "pace"
    TRANSITIONS = "transitions"
    CAMERA = "camera"
    SUBTITLES = "subtitles"
    MUSIC = "music"
    SFX = "sfx"
    COLOR = "color"
    EFFECTS = "effects"
    THUMBNAIL = "thumbnail"
    RENDER = "render"
    QUALITY = "quality"


class TrackKind(str, Enum):
    """Logical track taxonomy. The renderer may map these onto physical
    tracks however it wants."""

    VIDEO = "video"
    AUDIO = "audio"
    VOICE = "voice"
    MUSIC = "music"
    SFX = "sfx"
    SUBTITLE = "subtitle"
    OVERLAY = "overlay"
    GRAPHIC = "graphic"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class EditorError(Exception):
    """Base class for all editor-agent errors."""


class EditorConfigurationError(EditorError, ValueError):
    """The editor was misconfigured."""


class EditorPhaseError(EditorError):
    """A lifecycle phase failed irrecoverably."""


class EditorValidationError(EditorError):
    """The package failed structural validation."""


class EditorRenderError(EditorError):
    """The render engine failed irrecoverably."""


class EditorPersistenceError(EditorError):
    """The package could not be persisted."""


class EditorSerializationError(EditorError):
    """The package could not be serialized to / deserialized from JSON."""


class EditorSubsystemError(EditorError):
    """A named subsystem failed irrecoverably."""


class EditorTimeoutError(EditorError):
    """An operation exceeded its time budget."""


class EditorCancellationError(EditorError):
    """A cancellation request was honoured."""


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class EditorConfig:
    """Immutable runtime configuration for :class:`EditorAgent`."""

    workspace_dir: Path = field(default_factory=lambda: Path("workspace"))
    output_dirname: str = "editor"
    package_filename: str = "edited_video.json"
    render_filename: str = "render_manifest.json"

    # --- Lifecycle ----------------------------------------------------
    enabled_phases: tuple[EditorPhase, ...] = field(default_factory=lambda: (
        EditorPhase.PLAN, EditorPhase.DIRECT, EditorPhase.PACE,
        EditorPhase.TRANSITIONS, EditorPhase.CAMERA, EditorPhase.SUBTITLES,
        EditorPhase.MUSIC, EditorPhase.SFX, EditorPhase.COLOR,
        EditorPhase.EFFECTS, EditorPhase.THUMBNAIL, EditorPhase.RENDER,
        EditorPhase.QUALITY,
    ))
    fail_fast: bool = True
    render_timeout_sec: float = DEFAULT_RENDER_TIMEOUT_SEC
    max_render_bytes: int = DEFAULT_MAX_RENDER_BYTES

    # --- Behaviour ----------------------------------------------------
    dry_run: bool = False
    save_to_disk: bool = True
    emit_checkpoints: bool = True

    # --- Quality ------------------------------------------------------
    min_quality_score: float = 0.5
    allow_low_quality_render: bool = False

    def __post_init__(self) -> None:
        if not self.output_dirname:
            raise EditorConfigurationError("output_dirname is required")
        if not self.package_filename:
            raise EditorConfigurationError("package_filename is required")
        if not self.render_filename:
            raise EditorConfigurationError("render_filename is required")
        if self.render_timeout_sec <= 0:
            raise EditorConfigurationError("render_timeout_sec must be > 0")
        if self.max_render_bytes <= 0:
            raise EditorConfigurationError("max_render_bytes must be > 0")
        if not 0.0 <= self.min_quality_score <= 1.0:
            raise EditorConfigurationError(
                "min_quality_score must be in [0, 1]"
            )
        # Order-preserving dedup of phases while keeping canonical order.
        seen: set[EditorPhase] = set()
        ordered: list[EditorPhase] = []
        for phase in LIFECYCLE_PHASES:
            try:
                p = EditorPhase(phase)
            except ValueError:
                continue
            if p in self.enabled_phases and p not in seen:
                ordered.append(p)
                seen.add(p)
        object.__setattr__(self, "enabled_phases", tuple(ordered))

        object.__setattr__(
            self, "workspace_dir", Path(self.workspace_dir).expanduser()
        )

    @property
    def output_dir(self) -> Path:
        return self.workspace_dir / self.output_dirname

    @property
    def package_path(self) -> Path:
        return self.output_dir / self.package_filename

    @property
    def render_path(self) -> Path:
        return self.output_dir / self.render_filename


# ---------------------------------------------------------------------------
# Domain types
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class TimelineClip:
    """A single clip placed on a timeline track."""

    clip_id: str
    track_kind: TrackKind
    source_ref: str          # opaque key into the asset package / library
    start_sec: float
    end_sec: float
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "clip_id": self.clip_id,
            "track_kind": self.track_kind.value,
            "source_ref": self.source_ref,
            "start_sec": self.start_sec,
            "end_sec": self.end_sec,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TimelineClip":
        try:
            kind = TrackKind(str(data.get("track_kind", "video")))
        except ValueError:
            kind = TrackKind.VIDEO
        return cls(
            clip_id=str(data.get("clip_id", "")),
            track_kind=kind,
            source_ref=str(data.get("source_ref", "")),
            start_sec=float(data.get("start_sec", 0.0)),
            end_sec=float(data.get("end_sec", 0.0)),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(slots=True, frozen=True)
class TimelineTrack:
    """A named track containing zero or more clips."""

    track_id: str
    kind: TrackKind
    clips: tuple[TimelineClip, ...] = ()
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_id": self.track_id,
            "kind": self.kind.value,
            "clips": [c.to_dict() for c in self.clips],
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TimelineTrack":
        try:
            kind = TrackKind(str(data.get("kind", "video")))
        except ValueError:
            kind = TrackKind.VIDEO
        return cls(
            track_id=str(data.get("track_id", "")),
            kind=kind,
            clips=tuple(
                TimelineClip.from_dict(c) for c in (data.get("clips") or [])
            ),
            enabled=bool(data.get("enabled", True)),
        )


@dataclass(slots=True, frozen=True)
class PacingCurve:
    """Per-scene pacing output. Pure data."""

    target_duration_sec: tuple[float, ...] = ()
    energy_curve: tuple[float, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_duration_sec": list(self.target_duration_sec),
            "energy_curve": list(self.energy_curve),
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PacingCurve":
        return cls(
            target_duration_sec=tuple(
                float(x) for x in (data.get("target_duration_sec") or [])
            ),
            energy_curve=tuple(
                float(x) for x in (data.get("energy_curve") or [])
            ),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


@dataclass(slots=True, frozen=True)
class TransitionSpec:
    """A transition between two scenes."""

    from_scene: int
    to_scene: int
    kind: str
    duration_sec: float = 0.3
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "from_scene": self.from_scene,
            "to_scene": self.to_scene,
            "kind": self.kind,
            "duration_sec": self.duration_sec,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TransitionSpec":
        return cls(
            from_scene=int(data.get("from_scene", 0)),
            to_scene=int(data.get("to_scene", 0)),
            kind=str(data.get("kind", "cut")),
            duration_sec=float(data.get("duration_sec", 0.3)),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


@dataclass(slots=True, frozen=True)
class CameraMotionSpec:
    """A camera motion for a scene."""

    scene_index: int
    kind: str
    speed: str = "medium"
    direction: str | None = None
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_index": self.scene_index,
            "kind": self.kind,
            "speed": self.speed,
            "direction": self.direction,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CameraMotionSpec":
        return cls(
            scene_index=int(data.get("scene_index", 0)),
            kind=str(data.get("kind", "static")),
            speed=str(data.get("speed", "medium")),
            direction=_str_or_none(data.get("direction")),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


@dataclass(slots=True, frozen=True)
class SubtitleSegment:
    """A single timed subtitle."""

    segment_id: str
    start_sec: float
    end_sec: float
    text: str
    style: str = "default"
    highlight_words: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "start_sec": self.start_sec,
            "end_sec": self.end_sec,
            "text": self.text,
            "style": self.style,
            "highlight_words": list(self.highlight_words),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SubtitleSegment":
        return cls(
            segment_id=str(data.get("segment_id", "")),
            start_sec=float(data.get("start_sec", 0.0)),
            end_sec=float(data.get("end_sec", 0.0)),
            text=str(data.get("text", "")),
            style=str(data.get("style", "default")),
            highlight_words=tuple(
                str(w) for w in (data.get("highlight_words") or [])
            ),
        )


@dataclass(slots=True, frozen=True)
class MusicCue:
    """A music cue as consumed by the editor."""

    cue_id: str
    source_ref: str
    start_sec: float
    end_sec: float
    intensity: str = "medium"
    fade_in_sec: float = 0.0
    fade_out_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "cue_id": self.cue_id,
            "source_ref": self.source_ref,
            "start_sec": self.start_sec,
            "end_sec": self.end_sec,
            "intensity": self.intensity,
            "fade_in_sec": self.fade_in_sec,
            "fade_out_sec": self.fade_out_sec,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "MusicCue":
        return cls(
            cue_id=str(data.get("cue_id", "")),
            source_ref=str(data.get("source_ref", "")),
            start_sec=float(data.get("start_sec", 0.0)),
            end_sec=float(data.get("end_sec", 0.0)),
            intensity=str(data.get("intensity", "medium")),
            fade_in_sec=float(data.get("fade_in_sec", 0.0)),
            fade_out_sec=float(data.get("fade_out_sec", 0.0)),
        )


@dataclass(slots=True, frozen=True)
class SfxCue:
    """A sound-effects cue."""

    cue_id: str
    description: str
    source_ref: str | None = None
    at_sec: float = 0.0
    duration_sec: float = 0.5

    def to_dict(self) -> dict[str, Any]:
        return {
            "cue_id": self.cue_id,
            "description": self.description,
            "source_ref": self.source_ref,
            "at_sec": self.at_sec,
            "duration_sec": self.duration_sec,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SfxCue":
        return cls(
            cue_id=str(data.get("cue_id", "")),
            description=str(data.get("description", "")),
            source_ref=_str_or_none(data.get("source_ref")),
            at_sec=float(data.get("at_sec", 0.0)),
            duration_sec=float(data.get("duration_sec", 0.5)),
        )


@dataclass(slots=True, frozen=True)
class ColorGrade:
    """A color-grade specification."""

    grade_id: str
    style: str
    lut_ref: str | None = None
    exposure: float = 0.0
    contrast: float = 1.0
    saturation: float = 1.0
    temperature: float = 0.0
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "grade_id": self.grade_id,
            "style": self.style,
            "lut_ref": self.lut_ref,
            "exposure": self.exposure,
            "contrast": self.contrast,
            "saturation": self.saturation,
            "temperature": self.temperature,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ColorGrade":
        return cls(
            grade_id=str(data.get("grade_id", "")),
            style=str(data.get("style", "neutral")),
            lut_ref=_str_or_none(data.get("lut_ref")),
            exposure=float(data.get("exposure", 0.0)),
            contrast=float(data.get("contrast", 1.0)),
            saturation=float(data.get("saturation", 1.0)),
            temperature=float(data.get("temperature", 0.0)),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


@dataclass(slots=True, frozen=True)
class EffectInstance:
    """A single visual effect instance."""

    effect_id: str
    kind: str
    scene_index: int
    parameters: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "effect_id": self.effect_id,
            "kind": self.kind,
            "scene_index": self.scene_index,
            "parameters": dict(self.parameters),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EffectInstance":
        return cls(
            effect_id=str(data.get("effect_id", "")),
            kind=str(data.get("kind", "")),
            scene_index=int(data.get("scene_index", 0)),
            parameters=dict(data.get("parameters") or {}),
        )


@dataclass(slots=True, frozen=True)
class ThumbnailCandidate:
    """A thumbnail candidate produced by the thumbnail engine."""

    candidate_id: str
    source_ref: str
    text: str | None = None
    style: str = "default"
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "source_ref": self.source_ref,
            "text": self.text,
            "style": self.style,
            "score": self.score,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ThumbnailCandidate":
        return cls(
            candidate_id=str(data.get("candidate_id", "")),
            source_ref=str(data.get("source_ref", "")),
            text=_str_or_none(data.get("text")),
            style=str(data.get("style", "default")),
            score=float(data.get("score", 0.0)),
        )


@dataclass(slots=True, frozen=True)
class RenderSegment:
    """A single output segment of a render."""

    segment_id: str
    path: str
    format: str
    duration_sec: float
    bytes: int = 0
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "path": self.path,
            "format": self.format,
            "duration_sec": self.duration_sec,
            "bytes": self.bytes,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RenderSegment":
        return cls(
            segment_id=str(data.get("segment_id", "")),
            path=str(data.get("path", "")),
            format=str(data.get("format", "")),
            duration_sec=float(data.get("duration_sec", 0.0)),
            bytes=int(data.get("bytes", 0) or 0),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


@dataclass(slots=True, frozen=True)
class RenderResult:
    """The full render result. May be a single video or a list of
    segments ready for stitching by the publisher.
    """

    render_id: str
    engine: str
    started_at: str
    finished_at: str
    duration_ms: int
    segments: tuple[RenderSegment, ...] = ()
    output_paths: tuple[str, ...] = ()
    dry_run: bool = False
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "render_id": self.render_id,
            "engine": self.engine,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": self.duration_ms,
            "segments": [s.to_dict() for s in self.segments],
            "output_paths": list(self.output_paths),
            "dry_run": self.dry_run,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RenderResult":
        return cls(
            render_id=str(data.get("render_id", "")),
            engine=str(data.get("engine", "")),
            started_at=str(data.get("started_at", "")),
            finished_at=str(data.get("finished_at", "")),
            duration_ms=int(data.get("duration_ms", 0) or 0),
            segments=tuple(
                RenderSegment.from_dict(s) for s in (data.get("segments") or [])
            ),
            output_paths=tuple(
                str(p) for p in (data.get("output_paths") or [])
            ),
            dry_run=bool(data.get("dry_run", False)),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


# ---------------------------------------------------------------------------
# Per-scene edit + validation
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class SceneEdit:
    """The full edit directive for a single scene."""

    scene_index: int
    tracks: tuple[TimelineTrack, ...] = ()
    transitions: tuple[TransitionSpec, ...] = ()
    camera: CameraMotionSpec | None = None
    subtitles: tuple[SubtitleSegment, ...] = ()
    music_cues: tuple[MusicCue, ...] = ()
    sfx_cues: tuple[SfxCue, ...] = ()
    color: ColorGrade | None = None
    effects: tuple[EffectInstance, ...] = ()
    target_duration_sec: float = 0.0
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_index": self.scene_index,
            "tracks": [t.to_dict() for t in self.tracks],
            "transitions": [t.to_dict() for t in self.transitions],
            "camera": self.camera.to_dict() if self.camera else None,
            "subtitles": [s.to_dict() for s in self.subtitles],
            "music_cues": [m.to_dict() for m in self.music_cues],
            "sfx_cues": [s.to_dict() for s in self.sfx_cues],
            "color": self.color.to_dict() if self.color else None,
            "effects": [e.to_dict() for e in self.effects],
            "target_duration_sec": self.target_duration_sec,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SceneEdit":
        camera = data.get("camera")
        color = data.get("color")
        return cls(
            scene_index=int(data.get("scene_index", 0)),
            tracks=tuple(
                TimelineTrack.from_dict(t)
                for t in (data.get("tracks") or [])
            ),
            transitions=tuple(
                TransitionSpec.from_dict(t)
                for t in (data.get("transitions") or [])
            ),
            camera=CameraMotionSpec.from_dict(camera) if camera else None,
            subtitles=tuple(
                SubtitleSegment.from_dict(s)
                for s in (data.get("subtitles") or [])
            ),
            music_cues=tuple(
                MusicCue.from_dict(m) for m in (data.get("music_cues") or [])
            ),
            sfx_cues=tuple(
                SfxCue.from_dict(s) for s in (data.get("sfx_cues") or [])
            ),
            color=ColorGrade.from_dict(color) if color else None,
            effects=tuple(
                EffectInstance.from_dict(e)
                for e in (data.get("effects") or [])
            ),
            target_duration_sec=float(data.get("target_duration_sec", 0.0)),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


@dataclass(slots=True, frozen=True)
class QualityCheck:
    """A single quality check result."""

    check_id: str
    name: str
    score: float
    passed: bool
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "check_id": self.check_id,
            "name": self.name,
            "score": self.score,
            "passed": self.passed,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "QualityCheck":
        return cls(
            check_id=str(data.get("check_id", "")),
            name=str(data.get("name", "")),
            score=float(data.get("score", 0.0)),
            passed=bool(data.get("passed", False)),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


@dataclass(slots=True, frozen=True)
class QualityReport:
    """Aggregate quality report."""

    overall: float
    checks: tuple[QualityCheck, ...] = ()
    passed: bool = True
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall": self.overall,
            "checks": [c.to_dict() for c in self.checks],
            "passed": self.passed,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "QualityReport":
        return cls(
            overall=float(data.get("overall", 0.0)),
            checks=tuple(
                QualityCheck.from_dict(c) for c in (data.get("checks") or [])
            ),
            passed=bool(data.get("passed", True)),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


@dataclass(slots=True, frozen=True)
class ValidationIssue:
    severity: str
    field: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "field": self.field,
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ValidationIssue":
        return cls(
            severity=str(data.get("severity", "info")),
            field=str(data.get("field", "")),
            message=str(data.get("message", "")),
        )


@dataclass(slots=True, frozen=True)
class ValidationReport:
    passed: bool
    quality_score: float
    issues: tuple[ValidationIssue, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "quality_score": self.quality_score,
            "issues": [i.to_dict() for i in self.issues],
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ValidationReport":
        return cls(
            passed=bool(data.get("passed", True)),
            quality_score=float(data.get("quality_score", 0.0)),
            issues=tuple(
                ValidationIssue.from_dict(i) for i in (data.get("issues") or [])
            ),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


@dataclass(slots=True, frozen=True)
class SubsystemHealth:
    """Health report for a single engine, captured at orchestration time."""

    name: str
    ok: bool
    latency_ms: int = 0
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "latency_ms": self.latency_ms,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SubsystemHealth":
        return cls(
            name=str(data.get("name", "")),
            ok=bool(data.get("ok", True)),
            latency_ms=int(data.get("latency_ms", 0) or 0),
            error=_str_or_none(data.get("error")),
        )


# ---------------------------------------------------------------------------
# Checkpointing
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class CheckpointEvent:
    """An immutable record emitted after each phase."""

    execution_id: str
    package_id: str
    phase: EditorPhase
    status: str                       # started | completed | skipped | failed
    started_at: str
    finished_at: str | None
    duration_ms: int
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "execution_id": self.execution_id,
            "package_id": self.package_id,
            "phase": self.phase.value,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": self.duration_ms,
            "notes": list(self.notes),
        }


@runtime_checkable
class CheckpointListener(Protocol):
    """Observer that receives :class:`CheckpointEvent` records.

    Implementations can write to a database, push to a queue, update a
    UI, or simply log. The editor itself never persists checkpoints.
    """

    def on_checkpoint(self, event: CheckpointEvent) -> None: ...


class NullCheckpointListener:
    """Default no-op listener."""

    def on_checkpoint(self, event: CheckpointEvent) -> None:  # noqa: D401
        return None


class LoggingCheckpointListener:
    """Listener that logs each checkpoint at INFO level."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._log = logger or _LOG

    def on_checkpoint(self, event: CheckpointEvent) -> None:
        self._log.info(
            "editor.checkpoint execution_id=%s package_id=%s phase=%s "
            "status=%s duration_ms=%d",
            event.execution_id, event.package_id,
            event.phase.value, event.status, event.duration_ms,
        )


class CompositeCheckpointListener:
    """Fan-out listener. Calls each child in order."""

    def __init__(self, listeners: Sequence[CheckpointListener]) -> None:
        self._listeners = list(listeners)

    def on_checkpoint(self, event: CheckpointEvent) -> None:
        for listener in self._listeners:
            try:
                listener.on_checkpoint(event)
            except Exception:  # noqa: BLE001 - a bad listener must never break the editor
                _LOG.exception(
                    "editor.checkpoint.listener_failed listener=%s",
                    type(listener).__name__,
                )


# ---------------------------------------------------------------------------
# Engine protocols
# ---------------------------------------------------------------------------


@runtime_checkable
class TimelineEngine(Protocol):
    """Composes the final timeline from per-scene edits."""

    name: str

    def compose(
        self,
        context: "EditingContext",
    ) -> tuple[TimelineTrack, ...]: ...


@runtime_checkable
class SceneDirector(Protocol):
    """Decides per-scene intent (which assets, which order, which style)."""

    name: str

    def direct(
        self,
        context: "EditingContext",
    ) -> tuple[SceneEdit, ...]: ...


@runtime_checkable
class PacingEngine(Protocol):
    """Computes per-scene pacing curves."""

    name: str

    def pace(
        self,
        context: "EditingContext",
    ) -> PacingCurve: ...


@runtime_checkable
class TransitionEngine(Protocol):
    """Selects transitions between scenes."""

    name: str

    def transitions(
        self,
        context: "EditingContext",
    ) -> tuple[TransitionSpec, ...]: ...


@runtime_checkable
class CameraMotionEngine(Protocol):
    """Computes per-scene camera motion specs."""

    name: str

    def camera(
        self,
        context: "EditingContext",
    ) -> tuple[CameraMotionSpec, ...]: ...


@runtime_checkable
class SubtitleEngine(Protocol):
    """Builds subtitle segments from the voiceover and captions."""

    name: str

    def subtitles(
        self,
        context: "EditingContext",
    ) -> tuple[SubtitleSegment, ...]: ...


@runtime_checkable
class MusicEngine(Protocol):
    """Plans and times the music cues."""

    name: str

    def music(
        self,
        context: "EditingContext",
    ) -> tuple[MusicCue, ...]: ...


@runtime_checkable
class SoundEffectsEngine(Protocol):
    """Plans and times the sfx cues."""

    name: str

    def sfx(
        self,
        context: "EditingContext",
    ) -> tuple[SfxCue, ...]: ...


@runtime_checkable
class ColorEngine(Protocol):
    """Selects color grades per scene and a global grade."""

    name: str

    def color(
        self,
        context: "EditingContext",
    ) -> tuple[ColorGrade, ...]: ...


@runtime_checkable
class EffectsEngine(Protocol):
    """Adds visual effects per scene."""

    name: str

    def effects(
        self,
        context: "EditingContext",
    ) -> tuple[EffectInstance, ...]: ...


@runtime_checkable
class ThumbnailEngine(Protocol):
    """Produces thumbnail candidates for the video."""

    name: str

    def thumbnail(
        self,
        context: "EditingContext",
    ) -> tuple[ThumbnailCandidate, ...]: ...


@runtime_checkable
class RenderEngine(Protocol):
    """Renders the final video file(s) and reports a :class:`RenderResult`."""

    name: str

    def render(
        self,
        context: "EditingContext",
        package: "EditedVideoPackage",
    ) -> RenderResult: ...


@runtime_checkable
class QualityEngine(Protocol):
    """Performs quality checks on the final package."""

    name: str

    def check(
        self,
        context: "EditingContext",
        package: "EditedVideoPackage",
    ) -> QualityReport: ...


# ---------------------------------------------------------------------------
# The read-only context passed to every engine
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class EditingContext:
    """Read-only orchestration context for engines.

    Engines must NOT mutate this object. Any state they need to
    publish back to the agent goes through their return value.
    """

    plan: ProductionPlan
    knowledge: KnowledgePackage
    script: ScriptPackage
    assets: AssetPackage
    config: EditorConfig
    execution_id: str
    package_id: str

    def scene_count(self) -> int:
        return len(self.script.body.scenes)

    def scene(self, index: int) -> Any:
        return self.script.body.scenes[index - 1] if 1 <= index <= self.scene_count() else None


# ---------------------------------------------------------------------------
# Top-level output
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class EditedVideoPackage:
    """The full editor output. JSON-serializable, immutable per field."""

    schema_version: str
    package_id: str
    execution_id: str
    plan_id: str
    script_id: str
    created_at: str

    # --- Per-scene edits ----------------------------------------------
    scene_edits: list[SceneEdit] = field(default_factory=list)

    # --- Global signals -----------------------------------------------
    pacing: PacingCurve | None = None
    transitions: tuple[TransitionSpec, ...] = ()
    camera_motions: tuple[CameraMotionSpec, ...] = ()
    music_cues: tuple[MusicCue, ...] = ()
    sfx_cues: tuple[SfxCue, ...] = ()
    color_grades: tuple[ColorGrade, ...] = ()
    effects: tuple[EffectInstance, ...] = ()

    # --- Subtitle / thumbnail -----------------------------------------
    subtitles: tuple[SubtitleSegment, ...] = ()
    thumbnails: tuple[ThumbnailCandidate, ...] = ()
    selected_thumbnail: ThumbnailCandidate | None = None

    # --- Render output ------------------------------------------------
    render: RenderResult | None = None

    # --- Quality ------------------------------------------------------
    quality: QualityReport | None = None
    validation: ValidationReport = field(default_factory=lambda: ValidationReport(
        passed=True, quality_score=0.0,
    ))

    # --- Diagnostics --------------------------------------------------
    subsystem_health: tuple[SubsystemHealth, ...] = ()
    phase_durations_ms: dict[str, int] = field(default_factory=dict)
    completed_phases: tuple[str, ...] = ()
    failed_phases: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    # ----- Serialization ---------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "package_id": self.package_id,
            "execution_id": self.execution_id,
            "plan_id": self.plan_id,
            "script_id": self.script_id,
            "created_at": self.created_at,
            "scene_edits": [s.to_dict() for s in self.scene_edits],
            "pacing": self.pacing.to_dict() if self.pacing else None,
            "transitions": [t.to_dict() for t in self.transitions],
            "camera_motions": [c.to_dict() for c in self.camera_motions],
            "music_cues": [m.to_dict() for m in self.music_cues],
            "sfx_cues": [s.to_dict() for s in self.sfx_cues],
            "color_grades": [g.to_dict() for g in self.color_grades],
            "effects": [e.to_dict() for e in self.effects],
            "subtitles": [s.to_dict() for s in self.subtitles],
            "thumbnails": [t.to_dict() for t in self.thumbnails],
            "selected_thumbnail": (
                self.selected_thumbnail.to_dict()
                if self.selected_thumbnail else None
            ),
            "render": self.render.to_dict() if self.render else None,
            "quality": self.quality.to_dict() if self.quality else None,
            "validation": self.validation.to_dict(),
            "subsystem_health": [h.to_dict() for h in self.subsystem_health],
            "phase_durations_ms": dict(self.phase_durations_ms),
            "completed_phases": list(self.completed_phases),
            "failed_phases": list(self.failed_phases),
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EditedVideoPackage":
        return cls(
            schema_version=str(
                data.get("schema_version", EDITOR_PACKAGE_SCHEMA_VERSION)
            ),
            package_id=str(data.get("package_id", "")),
            execution_id=str(data.get("execution_id", "")),
            plan_id=str(data.get("plan_id", "")),
            script_id=str(data.get("script_id", "")),
            created_at=str(data.get("created_at", _utc_now_iso())),
            scene_edits=[
                SceneEdit.from_dict(s) for s in (data.get("scene_edits") or [])
            ],
            pacing=(
                PacingCurve.from_dict(data["pacing"])
                if data.get("pacing") else None
            ),
            transitions=tuple(
                TransitionSpec.from_dict(t)
                for t in (data.get("transitions") or [])
            ),
            camera_motions=tuple(
                CameraMotionSpec.from_dict(c)
                for c in (data.get("camera_motions") or [])
            ),
            music_cues=tuple(
                MusicCue.from_dict(m) for m in (data.get("music_cues") or [])
            ),
            sfx_cues=tuple(
                SfxCue.from_dict(s) for s in (data.get("sfx_cues") or [])
            ),
            color_grades=tuple(
                ColorGrade.from_dict(g) for g in (data.get("color_grades") or [])
            ),
            effects=tuple(
                EffectInstance.from_dict(e)
                for e in (data.get("effects") or [])
            ),
            subtitles=tuple(
                SubtitleSegment.from_dict(s)
                for s in (data.get("subtitles") or [])
            ),
            thumbnails=tuple(
                ThumbnailCandidate.from_dict(t)
                for t in (data.get("thumbnails") or [])
            ),
            selected_thumbnail=(
                ThumbnailCandidate.from_dict(data["selected_thumbnail"])
                if data.get("selected_thumbnail") else None
            ),
            render=(
                RenderResult.from_dict(data["render"])
                if data.get("render") else None
            ),
            quality=(
                QualityReport.from_dict(data["quality"])
                if data.get("quality") else None
            ),
            validation=ValidationReport.from_dict(
                data.get("validation", {}) or {}
            ),
            subsystem_health=tuple(
                SubsystemHealth.from_dict(h)
                for h in (data.get("subsystem_health") or [])
            ),
            phase_durations_ms=dict(data.get("phase_durations_ms") or {}),
            completed_phases=tuple(
                str(p) for p in (data.get("completed_phases") or [])
            ),
            failed_phases=tuple(
                str(p) for p in (data.get("failed_phases") or [])
            ),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


# ---------------------------------------------------------------------------
# Default engine implementations - the entire agent must function with
# only these defaults. They are intentionally trivial: every method
# returns empty data. Swapping in a real engine is one constructor
# argument on the agent.
# ---------------------------------------------------------------------------


class DefaultSceneDirector:
    name = "default_scene_director"

    def direct(self, context: EditingContext) -> tuple[SceneEdit, ...]:
        edits: list[SceneEdit] = []
        for i, scene in enumerate(context.script.body.scenes, start=1):
            edits.append(SceneEdit(
                scene_index=i,
                target_duration_sec=float(
                    getattr(scene, "duration_sec", 0.0) or 0.0
                ),
            ))
        return tuple(edits)


class DefaultPacingEngine:
    name = "default_pacing_engine"

    def pace(self, context: EditingContext) -> PacingCurve:
        durations = tuple(
            float(getattr(s, "duration_sec", 0.0) or 0.0)
            for s in context.script.body.scenes
        )
        return PacingCurve(
            target_duration_sec=durations,
            energy_curve=tuple(0.5 for _ in durations),
            notes=("default pacing engine - no engine-specific tuning",),
        )


class DefaultTransitionEngine:
    name = "default_transition_engine"

    def transitions(
        self, context: EditingContext
    ) -> tuple[TransitionSpec, ...]:
        n = context.scene_count()
        if n <= 1:
            return ()
        return tuple(
            TransitionSpec(
                from_scene=i, to_scene=i + 1,
                kind="cut", duration_sec=0.2,
            )
            for i in range(1, n)
        )


class DefaultCameraMotionEngine:
    name = "default_camera_motion_engine"

    def camera(
        self, context: EditingContext
    ) -> tuple[CameraMotionSpec, ...]:
        return tuple(
            CameraMotionSpec(
                scene_index=i,
                kind="static",
                speed="medium",
            )
            for i in range(1, context.scene_count() + 1)
        )


class DefaultSubtitleEngine:
    name = "default_subtitle_engine"

    def subtitles(
        self, context: EditingContext
    ) -> tuple[SubtitleSegment, ...]:
        if not context.script.captions or not context.script.captions.lines:
            return ()
        return tuple(
            SubtitleSegment(
                segment_id=_new_id("sub"),
                start_sec=line.start_sec,
                end_sec=line.end_sec,
                text=line.text,
                style=str(
                    getattr(context.script.captions, "style", "default")
                    or "default"
                ),
                highlight_words=tuple(line.highlight_words or ()),
            )
            for line in context.script.captions.lines
        )


class DefaultMusicEngine:
    name = "default_music_engine"

    def music(
        self, context: EditingContext
    ) -> tuple[MusicCue, ...]:
        # Pull from the asset package's global music (if any) or skip.
        if not context.assets.global_assets:
            return ()
        # The asset package stores source_refs in the candidate url.
        for req_id, cand in context.assets.global_assets.items():
            if cand.kind.value == "music":
                total = float(
                    context.plan.duration_sec
                    or context.script.estimated_duration_sec
                    or 0.0
                )
                return (MusicCue(
                    cue_id=_new_id("mus"),
                    source_ref=cand.url,
                    start_sec=0.0,
                    end_sec=max(total, 1.0),
                    intensity="medium",
                ),)
        return ()


class DefaultSoundEffectsEngine:
    name = "default_sfx_engine"

    def sfx(
        self, context: EditingContext
    ) -> tuple[SfxCue, ...]:
        cues: list[SfxCue] = []
        offset = 0.0
        for scene in context.script.body.scenes:
            for sfx in (getattr(scene, "sfx", None) or []):
                cues.append(SfxCue(
                    cue_id=_new_id("sfx"),
                    description=str(getattr(sfx, "description", "") or ""),
                    at_sec=offset + float(
                        getattr(sfx, "at_sec", 0.0) or 0.0
                    ),
                    duration_sec=float(
                        getattr(sfx, "duration_sec", 0.5) or 0.5
                    ),
                ))
            offset += float(getattr(scene, "duration_sec", 0.0) or 0.0)
        return tuple(cues)


class DefaultColorEngine:
    name = "default_color_engine"

    def color(
        self, context: EditingContext
    ) -> tuple[ColorGrade, ...]:
        return (ColorGrade(
            grade_id="default_grade",
            style="neutral",
            lut_ref=None,
            exposure=0.0,
            contrast=1.0,
            saturation=1.0,
            temperature=0.0,
            notes=("default color engine - no grade applied",),
        ),)


class DefaultEffectsEngine:
    name = "default_effects_engine"

    def effects(
        self, context: EditingContext
    ) -> tuple[EffectInstance, ...]:
        return ()


class DefaultThumbnailEngine:
    name = "default_thumbnail_engine"

    def thumbnail(
        self, context: EditingContext
    ) -> tuple[ThumbnailCandidate, ...]:
        # Reuse whatever the asset package produced.
        candidates: list[ThumbnailCandidate] = []
        for cand in context.assets.thumbnail_assets or []:
            candidates.append(ThumbnailCandidate(
                candidate_id=cand.candidate_id,
                source_ref=cand.url,
                text=_str_or_none(
                    getattr(context.plan, "thumbnail_concept", None)
                ),
                style="default",
                score=0.5,
            ))
        return tuple(candidates)


class DefaultTimelineEngine:
    name = "default_timeline_engine"

    def compose(
        self, context: EditingContext
    ) -> tuple[TimelineTrack, ...]:
        # Build one video track and one audio track as a placeholder.
        video_track = TimelineTrack(
            track_id="video_main", kind=TrackKind.VIDEO,
        )
        audio_track = TimelineTrack(
            track_id="audio_main", kind=TrackKind.AUDIO,
        )
        return (video_track, audio_track)


class DefaultRenderEngine:
    name = "default_render_engine"

    def render(
        self,
        context: EditingContext,
        package: EditedVideoPackage,
    ) -> RenderResult:
        if context.config.dry_run:
            now = _utc_now_iso()
            return RenderResult(
                render_id=_new_id("ren"),
                engine=self.name,
                started_at=now, finished_at=now,
                duration_ms=0,
                output_paths=(),
                dry_run=True,
                notes=("dry-run render produced no output",),
            )
        raise EditorRenderError(
            "DefaultRenderEngine is a no-op. Inject a real RenderEngine."
        )


class DefaultQualityEngine:
    name = "default_quality_engine"

    def check(
        self,
        context: EditingContext,
        package: EditedVideoPackage,
    ) -> QualityReport:
        checks: list[QualityCheck] = [
            QualityCheck(
                check_id="has_render", name="has_render",
                score=1.0 if package.render else 0.0,
                passed=bool(package.render),
            ),
            QualityCheck(
                check_id="has_scenes", name="has_scenes",
                score=1.0 if package.scene_edits else 0.0,
                passed=bool(package.scene_edits),
            ),
        ]
        overall = (
            sum(c.score for c in checks) / len(checks) if checks else 0.0
        )
        return QualityReport(
            overall=overall,
            checks=tuple(checks),
            passed=overall >= context.config.min_quality_score,
            notes=("default quality engine - heuristic-only",),
        )


# ---------------------------------------------------------------------------
# Lifecycle validator
# ---------------------------------------------------------------------------


class LifecycleValidator(Protocol):
    """Validates an :class:`EditedVideoPackage` against the agent's
    invariants. Pure; emits issues, not exceptions."""

    def validate(
        self,
        package: EditedVideoPackage,
        context: EditingContext,
    ) -> ValidationReport: ...


class DefaultLifecycleValidator:
    """Default :class:`LifecycleValidator`. Side-effect-free."""

    def validate(
        self,
        package: EditedVideoPackage,
        context: EditingContext,
    ) -> ValidationReport:
        issues: list[ValidationIssue] = []
        notes: list[str] = []

        # 1) Scene count must match the script.
        if len(package.scene_edits) != context.scene_count():
            issues.append(ValidationIssue(
                severity="error", field="scene_edits",
                message=(
                    f"scene_edits has {len(package.scene_edits)} entries; "
                    f"expected {context.scene_count()}"
                ),
            ))

        # 2) Render must exist.
        if package.render is None:
            issues.append(ValidationIssue(
                severity="error", field="render",
                message="render result missing",
            ))

        # 3) Quality score must be above the configured floor.
        if package.quality is not None:
            if (
                package.quality.overall < context.config.min_quality_score
                and not context.config.allow_low_quality_render
            ):
                issues.append(ValidationIssue(
                    severity="error", field="quality.overall",
                    message=(
                        f"quality overall {package.quality.overall:.3f} "
                        f"below floor {context.config.min_quality_score}"
                    ),
                ))

        # 4) Each phase that was enabled must have completed (unless skipped).
        for phase in context.config.enabled_phases:
            if phase.value not in package.completed_phases \
                    and phase.value not in package.failed_phases:
                issues.append(ValidationIssue(
                    severity="warning", field="completed_phases",
                    message=f"phase {phase.value!r} did not complete or fail",
                ))

        # 5) Failures must be present in failed_phases.
        for phase in package.failed_phases:
            issues.append(ValidationIssue(
                severity="error", field="failed_phases",
                message=f"phase {phase!r} failed",
            ))

        # 6) Quality score average.
        scores: list[float] = []
        if package.quality is not None:
            scores.append(package.quality.overall)
        if package.render is not None:
            scores.append(1.0 if package.render.output_paths else 0.5)
        q = round(sum(scores) / len(scores), 4) if scores else 0.0
        passed = not any(i.severity == "error" for i in issues)
        return ValidationReport(
            passed=passed,
            quality_score=q,
            issues=tuple(issues),
            notes=tuple(notes),
        )


# ---------------------------------------------------------------------------
# Engine - the orchestration core
# ---------------------------------------------------------------------------


class EditorEngine:
    """The orchestration core. Runs the lifecycle and seals the package.

    The engine is fully driven by collaborator Protocols. Replacing
    any engine never touches this class.
    """

    def __init__(
        self,
        *,
        config: EditorConfig,
        scene_director: SceneDirector,
        pacing_engine: PacingEngine,
        transition_engine: TransitionEngine,
        camera_engine: CameraMotionEngine,
        subtitle_engine: SubtitleEngine,
        music_engine: MusicEngine,
        sfx_engine: SoundEffectsEngine,
        color_engine: ColorEngine,
        effects_engine: EffectsEngine,
        thumbnail_engine: ThumbnailEngine,
        timeline_engine: TimelineEngine,
        render_engine: RenderEngine,
        quality_engine: QualityEngine,
        validator: LifecycleValidator,
        listener: CheckpointListener,
        logger: logging.Logger | None = None,
    ) -> None:
        if config is None:
            raise EditorConfigurationError("EditorConfig is required")
        self._config = config
        self._scene_director = scene_director
        self._pacing_engine = pacing_engine
        self._transition_engine = transition_engine
        self._camera_engine = camera_engine
        self._subtitle_engine = subtitle_engine
        self._music_engine = music_engine
        self._sfx_engine = sfx_engine
        self._color_engine = color_engine
        self._effects_engine = effects_engine
        self._thumbnail_engine = thumbnail_engine
        self._timeline_engine = timeline_engine
        self._render_engine = render_engine
        self._quality_engine = quality_engine
        self._validator = validator
        self._listener = listener
        self._log = logger or _LOG

    # ----- Public API --------------------------------------------------

    def run(self, context: EditingContext) -> EditedVideoPackage:
        """Run the full lifecycle. Never mutates the context."""
        t0 = time.perf_counter()
        self._log.info(
            "editor.run.start execution_id=%s package_id=%s scenes=%d "
            "phases=%s",
            context.execution_id, context.package_id,
            context.scene_count(),
            [p.value for p in self._config.enabled_phases],
        )

        package = EditedVideoPackage(
            schema_version=EDITOR_PACKAGE_SCHEMA_VERSION,
            package_id=context.package_id,
            execution_id=context.execution_id,
            plan_id=context.plan.plan_id,
            script_id=_script_id(context.script),
            created_at=_utc_now_iso(),
        )

        completed: list[str] = []
        failed: list[str] = []
        health: list[SubsystemHealth] = []
        durations: dict[str, int] = {}

        # ---- 1) Plan phase (always run; it is bookkeeping) -----------
        self._run_phase(
            EditorPhase.PLAN, context, durations,
            _no_op_phase(),
            completed, failed, health,
        )

        # ---- 2) Direct -----------------------------------------------
        scene_edits, h = self._run_with_health(
            EditorPhase.DIRECT, context, self._scene_director.direct,
        )
        health.append(h)
        if scene_edits is not None:
            package.scene_edits = list(scene_edits)
            completed.append(EditorPhase.DIRECT.value)
        else:
            failed.append(EditorPhase.DIRECT.value)

        # ---- 3) Pace ------------------------------------------------
        pacing, h = self._run_with_health(
            EditorPhase.PACE, context, self._pacing_engine.pace,
        )
        health.append(h)
        if pacing is not None:
            package.pacing = pacing
            completed.append(EditorPhase.PACE.value)
        else:
            failed.append(EditorPhase.PACE.value)

        # ---- 4) Transitions -----------------------------------------
        transitions, h = self._run_with_health(
            EditorPhase.TRANSITIONS, context,
            self._transition_engine.transitions,
        )
        health.append(h)
        if transitions is not None:
            package.transitions = transitions
            completed.append(EditorPhase.TRANSITIONS.value)
        else:
            failed.append(EditorPhase.TRANSITIONS.value)

        # ---- 5) Camera ----------------------------------------------
        camera, h = self._run_with_health(
            EditorPhase.CAMERA, context, self._camera_engine.camera,
        )
        health.append(h)
        if camera is not None:
            package.camera_motions = camera
            completed.append(EditorPhase.CAMERA.value)
        else:
            failed.append(EditorPhase.CAMERA.value)

        # ---- 6) Subtitles -------------------------------------------
        subs, h = self._run_with_health(
            EditorPhase.SUBTITLES, context, self._subtitle_engine.subtitles,
        )
        health.append(h)
        if subs is not None:
            package.subtitles = subs
            completed.append(EditorPhase.SUBTITLES.value)
        else:
            failed.append(EditorPhase.SUBTITLES.value)

        # ---- 7) Music -----------------------------------------------
        music, h = self._run_with_health(
            EditorPhase.MUSIC, context, self._music_engine.music,
        )
        health.append(h)
        if music is not None:
            package.music_cues = music
            completed.append(EditorPhase.MUSIC.value)
        else:
            failed.append(EditorPhase.MUSIC.value)

        # ---- 8) SFX --------------------------------------------------
        sfx, h = self._run_with_health(
            EditorPhase.SFX, context, self._sfx_engine.sfx,
        )
        health.append(h)
        if sfx is not None:
            package.sfx_cues = sfx
            completed.append(EditorPhase.SFX.value)
        else:
            failed.append(EditorPhase.SFX.value)

        # ---- 9) Color -----------------------------------------------
        color, h = self._run_with_health(
            EditorPhase.COLOR, context, self._color_engine.color,
        )
        health.append(h)
        if color is not None:
            package.color_grades = color
            completed.append(EditorPhase.COLOR.value)
        else:
            failed.append(EditorPhase.COLOR.value)

        # ---- 10) Effects --------------------------------------------
        effects, h = self._run_with_health(
            EditorPhase.EFFECTS, context, self._effects_engine.effects,
        )
        health.append(h)
        if effects is not None:
            package.effects = effects
            completed.append(EditorPhase.EFFECTS.value)
        else:
            failed.append(EditorPhase.EFFECTS.value)

        # ---- 11) Thumbnail ------------------------------------------
        thumbs, h = self._run_with_health(
            EditorPhase.THUMBNAIL, context, self._thumbnail_engine.thumbnail,
        )
        health.append(h)
        if thumbs is not None:
            package.thumbnails = thumbs
            package.selected_thumbnail = (
                max(thumbs, key=lambda c: c.score) if thumbs else None
            )
            completed.append(EditorPhase.THUMBNAIL.value)
        else:
            failed.append(EditorPhase.THUMBNAIL.value)

        # ---- 12) Render ---------------------------------------------
        render = self._run_render(context, package, durations, completed, failed)
        if render is not None:
            package.render = render

        # ---- 13) Quality --------------------------------------------
        quality, h = self._run_with_health(
            EditorPhase.QUALITY, context,
            lambda ctx: self._quality_engine.check(ctx, package),
        )
        health.append(h)
        if quality is not None:
            package.quality = quality
            completed.append(EditorPhase.QUALITY.value)
        else:
            failed.append(EditorPhase.QUALITY.value)

        package.completed_phases = tuple(completed)
        package.failed_phases = tuple(failed)
        package.subsystem_health = tuple(health)
        package.phase_durations_ms = dict(durations)

        # ---- 14) Validate -------------------------------------------
        package.validation = self._validator.validate(package, context)
        if (
            self._config.fail_fast
            and not package.validation.passed
        ):
            raise EditorValidationError(
                "edited package failed validation: "
                + "; ".join(
                    f"[{i.field}] {i.message}"
                    for i in package.validation.issues
                )
            )

        total_ms = int((time.perf_counter() - t0) * 1000)
        self._log.info(
            "editor.run.finish execution_id=%s package_id=%s "
            "completed=%s failed=%s duration_ms=%d",
            context.execution_id, context.package_id,
            list(completed), list(failed), total_ms,
        )
        return package

    # ----- Internals ---------------------------------------------------

    def _run_with_health(
        self,
        phase: EditorPhase,
        context: EditingContext,
        fn: Any,
    ) -> tuple[Any, SubsystemHealth]:
        if phase not in self._config.enabled_phases:
            return self._skip_phase(phase, context)
        t0 = time.perf_counter()
        started = _utc_now_iso()
        engine_name = getattr(fn, "__self__", None)
        engine_name = getattr(engine_name, "name", None) or phase.value
        self._emit_checkpoint(
            context, phase, "started", started, started, 0, (),
        )
        try:
            result = fn(context)
        except Exception as exc:  # noqa: BLE001
            finished = _utc_now_iso()
            duration_ms = int((time.perf_counter() - t0) * 1000)
            self._log.exception(
                "editor.phase.failed phase=%s engine=%s error=%s",
                phase.value, engine_name, exc,
            )
            self._emit_checkpoint(
                context, phase, "failed",
                started, finished, duration_ms,
                (f"{type(exc).__name__}: {exc}",),
            )
            if self._config.fail_fast:
                raise EditorSubsystemError(
                    f"engine {engine_name!r} failed during "
                    f"{phase.value!r}: {exc}"
                ) from exc
            return None, SubsystemHealth(
                name=engine_name, ok=False,
                latency_ms=duration_ms, error=str(exc),
            )
        finished = _utc_now_iso()
        duration_ms = int((time.perf_counter() - t0) * 1000)
        self._emit_checkpoint(
            context, phase, "completed", started, finished, duration_ms, (),
        )
        return result, SubsystemHealth(
            name=engine_name, ok=True, latency_ms=duration_ms,
        )

    def _skip_phase(
        self,
        phase: EditorPhase,
        context: EditingContext,
    ) -> tuple[Any, SubsystemHealth]:
        now = _utc_now_iso()
        self._emit_checkpoint(
            context, phase, "skipped", now, now, 0, ("phase disabled",),
        )
        return None, SubsystemHealth(name=phase.value, ok=True, latency_ms=0)

    def _run_phase(
        self,
        phase: EditorPhase,
        context: EditingContext,
        durations: dict[str, int],
        fn: Any,
        completed: list[str],
        failed: list[str],
        health: list[SubsystemHealth],
    ) -> None:
        if phase not in self._config.enabled_phases:
            self._skip_phase(phase, context)
            return
        t0 = time.perf_counter()
        started = _utc_now_iso()
        self._emit_checkpoint(
            context, phase, "started", started, started, 0, (),
        )
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            finished = _utc_now_iso()
            ms = int((time.perf_counter() - t0) * 1000)
            self._log.exception(
                "editor.phase.failed phase=%s error=%s", phase.value, exc,
            )
            self._emit_checkpoint(
                context, phase, "failed",
                started, finished, ms,
                (f"{type(exc).__name__}: {exc}",),
            )
            if self._config.fail_fast:
                raise EditorSubsystemError(
                    f"phase {phase.value!r} failed: {exc}"
                ) from exc
            failed.append(phase.value)
            health.append(SubsystemHealth(
                name=phase.value, ok=False, latency_ms=ms, error=str(exc),
            ))
            return
        finished = _utc_now_iso()
        ms = int((time.perf_counter() - t0) * 1000)
        durations[phase.value] = ms
        self._emit_checkpoint(
            context, phase, "completed", started, finished, ms, (),
        )
        completed.append(phase.value)

    def _run_render(
        self,
        context: EditingContext,
        package: EditedVideoPackage,
        durations: dict[str, int],
        completed: list[str],
        failed: list[str],
    ) -> RenderResult | None:
        if EditorPhase.RENDER not in self._config.enabled_phases:
            self._skip_phase(EditorPhase.RENDER, context)
            return None
        t0 = time.perf_counter()
        started = _utc_now_iso()
        self._emit_checkpoint(
            context, EditorPhase.RENDER, "started", started, started, 0, (),
        )
        try:
            render = self._render_engine.render(context, package)
        except Exception as exc:  # noqa: BLE001
            finished = _utc_now_iso()
            ms = int((time.perf_counter() - t0) * 1000)
            self._log.exception(
                "editor.render.failed error=%s", exc,
            )
            self._emit_checkpoint(
                context, EditorPhase.RENDER, "failed",
                started, finished, ms,
                (f"{type(exc).__name__}: {exc}",),
            )
            failed.append(EditorPhase.RENDER.value)
            if self._config.fail_fast:
                raise EditorRenderError(str(exc)) from exc
            return None
        finished = _utc_now_iso()
        ms = int((time.perf_counter() - t0) * 1000)
        durations[EditorPhase.RENDER.value] = ms
        self._emit_checkpoint(
            context, EditorPhase.RENDER, "completed",
            started, finished, ms, (),
        )
        completed.append(EditorPhase.RENDER.value)
        return render

    def _emit_checkpoint(
        self,
        context: EditingContext,
        phase: EditorPhase,
        status: str,
        started: str,
        finished: str | None,
        duration_ms: int,
        notes: tuple[str, ...],
    ) -> None:
        if not self._config.emit_checkpoints:
            return
        event = CheckpointEvent(
            execution_id=context.execution_id,
            package_id=context.package_id,
            phase=phase,
            status=status,
            started_at=started,
            finished_at=finished,
            duration_ms=duration_ms,
            notes=notes,
        )
        try:
            self._listener.on_checkpoint(event)
        except Exception:  # noqa: BLE001
            self._log.exception(
                "editor.checkpoint.listener_failed phase=%s status=%s",
                phase.value, status,
            )


def _no_op_phase() -> Any:
    """A no-op callable used for the bookkeeping PLAN phase."""

    def _noop() -> None:
        return None

    return _noop


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class EditorAgent:
    """The top-level editor agent. Single public API: :meth:`edit`.

    Construct one with a fully-wired configuration and collaborator
    set; call :meth:`edit` to produce an :class:`EditedVideoPackage`.
    The agent itself is a thin wrapper around :class:`EditorEngine`
    that handles:

    *   context validation,
    *   atomic persistence,
    *   error mapping,
    *   and the canonical :meth:`edit` entry point.
    """

    def __init__(
        self,
        *,
        config: EditorConfig,
        scene_director: SceneDirector | None = None,
        pacing_engine: PacingEngine | None = None,
        transition_engine: TransitionEngine | None = None,
        camera_engine: CameraMotionEngine | None = None,
        subtitle_engine: SubtitleEngine | None = None,
        music_engine: MusicEngine | None = None,
        sfx_engine: SoundEffectsEngine | None = None,
        color_engine: ColorEngine | None = None,
        effects_engine: EffectsEngine | None = None,
        thumbnail_engine: ThumbnailEngine | None = None,
        timeline_engine: TimelineEngine | None = None,
        render_engine: RenderEngine | None = None,
        quality_engine: QualityEngine | None = None,
        validator: LifecycleValidator | None = None,
        listener: CheckpointListener | None = None,
        engine: EditorEngine | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        if config is None:
            raise EditorConfigurationError("EditorConfig is required")
        self._config = config
        self._log = logger or _LOG

        # Collaborators with default fallbacks ----------------------------
        self._scene_director = scene_director or DefaultSceneDirector()
        self._pacing_engine = pacing_engine or DefaultPacingEngine()
        self._transition_engine = transition_engine or DefaultTransitionEngine()
        self._camera_engine = camera_engine or DefaultCameraMotionEngine()
        self._subtitle_engine = subtitle_engine or DefaultSubtitleEngine()
        self._music_engine = music_engine or DefaultMusicEngine()
        self._sfx_engine = sfx_engine or DefaultSoundEffectsEngine()
        self._color_engine = color_engine or DefaultColorEngine()
        self._effects_engine = effects_engine or DefaultEffectsEngine()
        self._thumbnail_engine = thumbnail_engine or DefaultThumbnailEngine()
        self._timeline_engine = timeline_engine or DefaultTimelineEngine()
        # Default render engine explicitly fails on real runs so the
        # operator knows they have not injected one yet. Dry runs are
        # honoured.
        self._render_engine = render_engine or DefaultRenderEngine()
        self._quality_engine = quality_engine or DefaultQualityEngine()
        self._validator = validator or DefaultLifecycleValidator()
        self._listener = listener or CompositeCheckpointListener((
            NullCheckpointListener(),
            LoggingCheckpointListener(self._log),
        ))
        self._engine = engine or EditorEngine(
            config=self._config,
            scene_director=self._scene_director,
            pacing_engine=self._pacing_engine,
            transition_engine=self._transition_engine,
            camera_engine=self._camera_engine,
            subtitle_engine=self._subtitle_engine,
            music_engine=self._music_engine,
            sfx_engine=self._sfx_engine,
            color_engine=self._color_engine,
            effects_engine=self._effects_engine,
            thumbnail_engine=self._thumbnail_engine,
            timeline_engine=self._timeline_engine,
            render_engine=self._render_engine,
            quality_engine=self._quality_engine,
            validator=self._validator,
            listener=self._listener,
            logger=self._log,
        )

        self._log.debug(
            "EditorAgent initialised workspace=%s dry_run=%s",
            self._config.workspace_dir, self._config.dry_run,
        )

    # ----- Public API ---------------------------------------------------

    @property
    def config(self) -> EditorConfig:
        return self._config

    @property
    def engine(self) -> EditorEngine:
        return self._engine

    def edit(
        self,
        context: PipelineContext,
        *,
        execution_id: str | None = None,
        package_id: str | None = None,
    ) -> EditedVideoPackage:
        """The single public entry point.

        Reads ``context.plan``, ``context.research``, ``context.script``,
        and ``context.asset_package``; returns a fully-orchestrated
        :class:`EditedVideoPackage`. Persists it to disk when
        ``config.save_to_disk`` is true.

        Raises
        ------
        EditorError
            Base class for all editor failures.
        EditorValidationError
            The resulting package failed lifecycle validation
            (only when ``config.fail_fast`` is true).
        EditorRenderError
            The render engine failed irrecoverably.
        EditorSubsystemError
            A named subsystem failed irrecoverably
            (only when ``config.fail_fast`` is true).
        """
        if context is None:
            raise EditorError("context is required")
        if context.plan is None:
            raise EditorError("PipelineContext.plan is required")
        if context.script is None:
            raise EditorError("PipelineContext.script is required")
        if context.research is None:
            raise EditorError("PipelineContext.research is required")
        if context.asset_package is None:
            raise EditorError("PipelineContext.asset_package is required")

        plan = context.plan
        script = context.script
        knowledge = context.research
        assets = context.asset_package

        if not isinstance(plan, ProductionPlan):
            raise EditorError("context.plan must be a ProductionPlan")
        if not isinstance(script, ScriptPackage):
            raise EditorError("context.script must be a ScriptPackage")
        if not isinstance(knowledge, KnowledgePackage):
            raise EditorError("context.research must be a KnowledgePackage")
        if not isinstance(assets, AssetPackage):
            raise EditorError("context.asset_package must be an AssetPackage")

        exec_id = execution_id or context.execution_id
        pkg_id = package_id or _new_id("edt")

        editing_ctx = EditingContext(
            plan=plan,
            knowledge=knowledge,
            script=script,
            assets=assets,
            config=self._config,
            execution_id=exec_id,
            package_id=pkg_id,
        )

        self._log.info(
            "editor.edit.start execution_id=%s package_id=%s plan_id=%s "
            "script_id=%s scenes=%d",
            exec_id, pkg_id, plan.plan_id,
            _script_id(script), editing_ctx.scene_count(),
        )

        package = self._engine.run(editing_ctx)

        if self._config.save_to_disk:
            self._save(package)

        self._log.info(
            "editor.edit.finish execution_id=%s package_id=%s "
            "completed=%d failed=%d validation=%s",
            exec_id, pkg_id,
            len(package.completed_phases),
            len(package.failed_phases),
            "passed" if package.validation.passed else "failed",
        )
        return package

    def load(
        self, path: str | Path | None = None,
    ) -> EditedVideoPackage:
        """Rehydrate a package from disk."""
        target = Path(path) if path is not None else self._config.package_path
        if not target.exists():
            raise EditorSerializationError(
                f"package file does not exist: {target}"
            )
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise EditorSerializationError(
                f"failed to read package from {target}: {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise EditorSerializationError(
                f"package at {target} did not contain a JSON object"
            )
        return EditedVideoPackage.from_dict(data)

    # ----- Persistence ---------------------------------------------------

    def _save(self, package: EditedVideoPackage) -> None:
        try:
            path = self._config.package_path
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(package.to_dict(), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            import os
            os.replace(tmp, path)
            self._log.info(
                "editor.persist path=%s bytes=%d",
                path, path.stat().st_size,
            )
        except OSError as exc:
            raise EditorPersistenceError(
                f"failed to persist edited package: {exc}"
            ) from exc


# ---------------------------------------------------------------------------
# Module-level convenience
# ---------------------------------------------------------------------------


def create_package(
    context: PipelineContext,
    *,
    config: EditorConfig | None = None,
    engines: Mapping[EditorPhase, Any] | None = None,
    listener: CheckpointListener | None = None,
) -> EditedVideoPackage:
    """Module-level convenience wrapper around :meth:`EditorAgent.edit`."""
    cfg = config or EditorConfig()
    kwargs: dict[str, Any] = {"config": cfg, "listener": listener}
    if engines:
        for phase, engine in engines.items():
            kw = _PHASE_TO_ENGINE_KW.get(phase)
            if kw is None:
                raise EditorConfigurationError(
                    f"unknown phase {phase!r}"
                )
            kwargs[kw] = engine
    return EditorAgent(**kwargs).edit(context)


# Map from phase enum to the EditorAgent constructor keyword argument
# that receives the corresponding engine. Kept here so :func:`create_package`
# and :func:`edit` can both look it up.
_PHASE_TO_ENGINE_KW: dict[EditorPhase, str] = {
    EditorPhase.DIRECT: "scene_director",
    EditorPhase.PACE: "pacing_engine",
    EditorPhase.TRANSITIONS: "transition_engine",
    EditorPhase.CAMERA: "camera_engine",
    EditorPhase.SUBTITLES: "subtitle_engine",
    EditorPhase.MUSIC: "music_engine",
    EditorPhase.SFX: "sfx_engine",
    EditorPhase.COLOR: "color_engine",
    EditorPhase.EFFECTS: "effects_engine",
    EditorPhase.THUMBNAIL: "thumbnail_engine",
    EditorPhase.RENDER: "render_engine",
    EditorPhase.QUALITY: "quality_engine",
}


def edit(
    context: PipelineContext,
    *,
    config: EditorConfig | None = None,
    engines: Mapping[EditorPhase, Any] | None = None,
    listener: CheckpointListener | None = None,
) -> EditedVideoPackage:
    """Functional entry point. Equivalent to
    ``EditorAgent(config=...).edit(context)`` but accepts a mapping of
    engines to inject."""
    return create_package(
        context, config=config, engines=engines, listener=listener,
    )


def package_from_dict(data: Mapping[str, Any]) -> EditedVideoPackage:
    """Rehydrate an :class:`EditedVideoPackage` from a dict."""
    return EditedVideoPackage.from_dict(data)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _script_id(script: ScriptPackage) -> str:
    framework = getattr(script, "framework", None)
    if framework is not None and hasattr(framework, "value"):
        return str(framework.value)
    return "script"


# Re-exported for symmetry with the rest of the platform. Optional.
__all_extra__ = ()  # kept for future expansion
