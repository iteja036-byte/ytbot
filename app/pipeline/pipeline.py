from __future__ import annotations

import json
import logging
import subprocess
import time
import uuid
from abc import abstractmethod
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence, runtime_checkable

from app.agents.planner import (
    Planner,
    PlannerConfig,
    ProductionPlan,
)
from app.pipeline.domain_models import (
    GeneratedVideo,
    SceneContract,
    SceneStatus,
    VideoPhase,
    scene_completed,
    scene_failed,
    scene_started,
    scene_to_payload,
)
from app.pipeline.event_bus import (
    EventBus,
    EventType,
    PipelineEvent,
)
from app.pipeline.types import (
    AssetManifest,
    MetadataResult,
    NotificationResult,
    ResearchResult,
    ScriptResult,
    SubtitleResult,
    ThumbnailResult,
    UploadResult,
    VideoManifest,
)

__all__ = [
    "Pipeline",
    "PipelineContext",
    "PipelineStage",
    "PipelineConfig",
    "CheckpointHook",
    "PipelineError",
    "PipelineConfigurationError",
    "StageExecutionError",
    "StageStatus",
    "CheckpointRecord",
    "build_default_stages",
    "PlannerStage",
    "ResearchStage",
    "ScenePlannerStage",
    "ScriptStage",
    "AssetCollectionStage",
    "PromptOptimizerStage",
    "VideoGenerationStage",
    "VoiceoverStage",
    "MusicStage",
    "SoundEffectsStage",
    "MovieCompilerStage",
    "SubtitleStage",
    "ThumbnailStage",
    "MetadataStage",
    "UploadStage",
    "NotificationStage",
]

_LOG = logging.getLogger("app.pipeline.pipeline")


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class StageStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class PipelineError(Exception):
    """Base class for all pipeline-level errors."""


class PipelineConfigurationError(PipelineError, ValueError):
    """The pipeline was misconfigured."""


class StageExecutionError(PipelineError):
    """A stage failed. Carries the failing stage name and original cause."""

    def __init__(
        self,
        message: str,
        *,
        stage: str,
        cause: BaseException | None = None,
    ) -> None:
        super().__init__(message)
        self.stage = stage
        self.cause = cause

    def __str__(self) -> str:
        base = super().__str__()
        return f"[{self.stage}] {base}"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class PipelineConfig:
    workspace_dir: Path = field(default_factory=lambda: Path("workspace"))
    execution_id: str | None = None
    planner_config: PlannerConfig = field(default_factory=PlannerConfig)
    fail_fast: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "workspace_dir", Path(self.workspace_dir).expanduser()
        )
        if self.execution_id is not None and not self.execution_id.strip():
            raise PipelineConfigurationError(
                "PipelineConfig.execution_id must be a non-empty string"
            )


# ---------------------------------------------------------------------------
# Checkpointing
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class CheckpointRecord:
    execution_id: str
    stage: str
    status: StageStatus
    completed_at: str
    duration_ms: int


class CheckpointHook(Protocol):
    def on_checkpoint(self, record: CheckpointRecord) -> None: ...


class NullCheckpointHook:
    def on_checkpoint(self, record: CheckpointRecord) -> None:
        return None


# ---------------------------------------------------------------------------
# Stage protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class PipelineStage(Protocol):
    name: str

    def execute(self, context: "PipelineContext") -> "PipelineContext": ...


class BaseStage:
    name: str = "unnamed-stage"

    def __init__(
        self,
        *,
        logger: logging.Logger | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        self._log = logger or _LOG
        self._event_bus: EventBus | None = event_bus

    def set_event_bus(self, bus: EventBus | None) -> None:
        """Attach (or detach) the pipeline's event bus.

        Allows the :class:`PipelineExecutor` to inject its own bus into
        already-constructed stages so stage-internal events (e.g.
        ``SCENE_PROGRESS``) stream to the same SSE / WebSocket consumers
        as the executor's lifecycle events.
        """
        self._event_bus = bus

    @abstractmethod
    def execute(self, context: "PipelineContext") -> "PipelineContext":
        raise NotImplementedError

    def should_skip(self, context: "PipelineContext") -> bool:
        return False


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class PipelineContext:
    execution_id: str
    workspace_dir: Path
    started_at: str
    original_prompt: str

    # -- Core artifacts ----------------------------------------------------
    plan: ProductionPlan | None = None
    research: ResearchResult | None = None
    script: ScriptResult | None = None
    scenes: tuple[SceneContract, ...] = ()  # populated by ScenePlannerStage
    asset_manifest: AssetManifest | None = None
    video_manifest: VideoManifest | None = None
    generated_videos: tuple[GeneratedVideo, ...] = ()  # populated by VideoGenerationStage
    subtitles: SubtitleResult | None = None
    thumbnail: ThumbnailResult | None = None
    output_metadata: MetadataResult | None = None
    upload: UploadResult | None = None
    notification: NotificationResult | None = None

    # -- Legacy / deprecated fields (backward compat) ----------------------
    asset_package: Any = None  # replaced by asset_manifest
    final_video: Any = None  # replaced by video_manifest
    upload_result: Any = None  # replaced by upload
    downloaded_assets: list[Any] = field(default_factory=list)
    selected_clips: list[Any] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    # -- Provenance --------------------------------------------------------
    current_stage: str | None = None
    completed_stages: list[str] = field(default_factory=list)
    stage_durations_ms: dict[str, int] = field(default_factory=dict)
    last_completed_at: str | None = None
    stage_status: dict[str, StageStatus] = field(default_factory=dict)

    # -- Diagnostics -------------------------------------------------------
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    # -- Timestamp tracking ------------------------------------------------
    updated_at: str = ""

    @classmethod
    def bootstrap(
        cls,
        prompt: str,
        *,
        config: PipelineConfig,
    ) -> "PipelineContext":
        if not prompt or not prompt.strip():
            raise PipelineConfigurationError(
                "PipelineContext.bootstrap requires a non-empty prompt"
            )
        now = _utc_now_iso()
        return cls(
            execution_id=config.execution_id or _new_execution_id(),
            workspace_dir=config.workspace_dir,
            started_at=now,
            original_prompt=prompt.strip(),
            updated_at=now,
        )

    def with_stage_started(self, stage: str) -> "PipelineContext":
        return replace(self, current_stage=stage, stage_status={
            **self.stage_status, stage: StageStatus.RUNNING,
        }, updated_at=_utc_now_iso())

    def with_stage_completed(
        self,
        stage: str,
        *,
        duration_ms: int,
        **updates: Any,
    ) -> "PipelineContext":
        new_status = {
            **self.stage_status, stage: StageStatus.COMPLETED,
        }
        now = _utc_now_iso()
        return replace(
            self,
            current_stage=None,
            completed_stages=[*self.completed_stages, stage],
            stage_durations_ms={
                **self.stage_durations_ms, stage: duration_ms,
            },
            stage_status=new_status,
            last_completed_at=now,
            updated_at=now,
            **updates,
        )

    def with_stage_skipped(self, stage: str, reason: str) -> "PipelineContext":
        new_status = {**self.stage_status, stage: StageStatus.SKIPPED}
        return replace(
            self,
            current_stage=None,
            stage_status=new_status,
            warnings=[*self.warnings, f"[{stage}] skipped: {reason}"],
            updated_at=_utc_now_iso(),
        )

    def with_stage_failed(self, stage: str, error: str) -> "PipelineContext":
        new_status = {**self.stage_status, stage: StageStatus.FAILED}
        return replace(
            self,
            current_stage=None,
            stage_status=new_status,
            errors=[*self.errors, f"[{stage}] {error}"],
            updated_at=_utc_now_iso(),
        )

    def with_warning(self, message: str) -> "PipelineContext":
        return replace(self, warnings=[*self.warnings, message], updated_at=_utc_now_iso())

    def to_dict(self) -> dict[str, Any]:
        return {
            "execution_id": self.execution_id,
            "workspace_dir": str(self.workspace_dir),
            "started_at": self.started_at,
            "original_prompt": self.original_prompt,
            "plan": self.plan.to_dict() if self.plan is not None else None,
            "research": _safe(self.research),
            "script": _safe(self.script),
            "scenes": [_safe(s) for s in self.scenes],
            "asset_manifest": _safe(self.asset_manifest),
            "video_manifest": _safe(self.video_manifest),
            "generated_videos": [_safe(g) for g in self.generated_videos],
            "subtitles": _safe(self.subtitles),
            "thumbnail": _safe(self.thumbnail),
            "output_metadata": _safe(self.output_metadata),
            "upload": _safe(self.upload),
            "notification": _safe(self.notification),
            # Legacy fields
            "asset_package": _safe(self.asset_package),
            "final_video": _safe(self.final_video),
            "upload_result": _safe(self.upload_result),
            "downloaded_assets": [_safe(a) for a in self.downloaded_assets],
            "selected_clips": [_safe(c) for c in self.selected_clips],
            "metadata": dict(self.metadata),
            "current_stage": self.current_stage,
            "completed_stages": list(self.completed_stages),
            "stage_durations_ms": dict(self.stage_durations_ms),
            "last_completed_at": self.last_completed_at,
            "stage_status": {
                k: v.value for k, v in self.stage_status.items()
            },
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "updated_at": self.updated_at,
        }


# ---------------------------------------------------------------------------
# Stage implementations
# ---------------------------------------------------------------------------


class PlannerStage(BaseStage):
    """Convert the user prompt into a structured ProductionPlan."""

    name = "planner"

    def __init__(self, planner: Planner, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._planner = planner

    def execute(self, context: PipelineContext) -> PipelineContext:
        self._log.info(
            "stage.start stage=%s execution_id=%s prompt_len=%d",
            self.name, context.execution_id, len(context.original_prompt),
        )
        plan = self._planner.create_plan(context.original_prompt)
        self._log.info(
            "stage.finish stage=%s plan_id=%s topic=%r",
            self.name, plan.plan_id, plan.topic,
        )
        return replace(context, plan=plan, asset_package=context.asset_package)


class ResearchStage(BaseStage):
    """Research the topic using an injected AI text generator."""

    name = "research"

    def __init__(
        self,
        generate_text: Callable[[str], str] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._generate = generate_text

    def execute(self, context: PipelineContext) -> PipelineContext:
        if self._generate is None:
            raise StageExecutionError(
                "ResearchStage requires a generate_text callable",
                stage=self.name,
            )
        if context.plan is None:
            raise StageExecutionError(
                "ResearchStage requires a plan in context",
                stage=self.name,
            )
        topic = context.plan.topic
        self._log.info(
            "stage.start stage=%s topic=%s", self.name, topic,
        )
        prompt = (
            f"Research the topic '{topic}' for a YouTube video.\n"
            f"Provide: 1) A one-paragraph summary. "
            f"2) 3-5 key points. "
            f"3) Suggested search keywords."
        )
        raw = self._generate(prompt)
        result = ResearchResult(
            topic=topic,
            summary=raw,
            key_points=(f"Key point about {topic}",),
            search_queries=(topic,),
        )
        self._log.info(
            "stage.finish stage=%s summary_len=%d key_points=%d",
            self.name, len(result.summary), len(result.key_points),
        )
        return replace(context, research=result)


class ScriptStage(BaseStage):
    """Write a full video script from the plan and research."""

    name = "script"

    def __init__(
        self,
        generate_text: Callable[[str], str] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._generate = generate_text

    def execute(self, context: PipelineContext) -> PipelineContext:
        if self._generate is None:
            raise StageExecutionError(
                "ScriptStage requires a generate_text callable",
                stage=self.name,
            )
        if context.plan is None:
            raise StageExecutionError(
                "ScriptStage requires a plan", stage=self.name,
            )
        topic = context.plan.topic
        hook = context.plan.hook.opening_line if context.plan.hook else ""
        self._log.info(
            "stage.start stage=%s topic=%s", self.name, topic,
        )
        prompt = (
            f"Write a YouTube video script about '{topic}'.\n"
            f"Opening hook: {hook}\n"
            f"Duration: {context.plan.duration_sec} seconds.\n"
            f"Include: intro, main content with 3-5 sections, and a call to action."
        )
        raw = self._generate(prompt)
        result = ScriptResult(
            title=f"Video about {topic}",
            content=raw,
            estimated_duration_seconds=context.plan.duration_sec,
        )
        self._log.info(
            "stage.finish stage=%s content_len=%d",
            self.name, len(result.content),
        )
        return replace(context, script=result)


class ScenePlannerStage(BaseStage):
    """Split the script's narrative into a chronological sequence of cinematic scenes.

    Reads ``context.script`` and (optionally) ``context.plan`` for tonal
    context. Writes ``context.scenes`` as a ``tuple[SceneContract, ...]``.

    This stage is deterministic and provider-independent — it performs
    pure text decomposition. It does NOT call any AI provider, generate
    video, audio, or compile movies. Each scene is self-contained and
    ready to be sent to any text-to-video provider downstream.
    """

    name = "scene_planner"

    # Deterministic camera-direction heuristic table — pure keyword match,
    # no AI call. Order matters: first match wins.
    _CAMERA_TABLE: tuple[tuple[str, str], ...] = (
        (r"\b(close-up|macro)\b", "extreme close-up"),
        (r"\b(wide|panorama)\b", "wide shot"),
        (r"\b(tracking|follows)\b", "tracking shot"),
        (r"\b(aerial|overhead)\b", "aerial / overhead"),
        (r"\b(dialogue|speaks|talking|conversation)\b", "medium two-shot"),
    )

    _DEFAULT_CAMERA_DIRECTION = "medium shot"

    def __init__(
        self,
        *,
        min_scene_duration_seconds: int = 3,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._min_duration = max(1, int(min_scene_duration_seconds))

    # ------------------------------------------------------------------
    # Public execute
    # ------------------------------------------------------------------

    def execute(self, context: PipelineContext) -> PipelineContext:
        if context.script is None:
            raise StageExecutionError(
                "ScenePlannerStage requires a script in context",
                stage=self.name,
            )

        narrative = context.script.content or ""
        if not narrative.strip():
            raise StageExecutionError(
                "ScenePlannerStage cannot split empty narrative",
                stage=self.name,
            )

        self._log.info(
            "stage.start stage=%s execution_id=%s narrative_chars=%d",
            self.name, context.execution_id, len(narrative),
        )

        emotional_tone = (
            context.plan.emotional_tone if context.plan is not None else "neutral"
        )
        content_style = (
            context.plan.content_style if context.plan is not None else "general"
        )

        paragraphs = self._split_paragraphs(narrative)
        total_chars = max(1, sum(len(p) for p in paragraphs))
        total_duration = max(
            self._min_duration, int(context.script.estimated_duration_seconds or 0)
        )

        scenes = tuple(
            self._build_scene(
                text=text,
                job_id=context.execution_id,
                scene_index=idx,
                scene_count=len(paragraphs),
                total_chars=total_chars,
                total_duration=total_duration,
                emotional_tone=emotional_tone,
                content_style=content_style,
            )
            for idx, text in enumerate(paragraphs)
        )

        self._validate_scenes(scenes, emotional_tone=emotional_tone)

        self._log.info(
            "stage.finish stage=%s scenes=%d",
            self.name, len(scenes),
        )
        self._emit_planned_scenes(context, scenes)
        return replace(context, scenes=scenes)

    def _emit_planned_scenes(
        self,
        context: PipelineContext,
        scenes: tuple[SceneContract, ...],
    ) -> None:
        """Emit a ``SCENE_PROGRESS`` event per planned scene (status PENDING).

        Gives consumers (frontend log viewer) the full scene list up front
        so each shot can render PENDING → GENERATING → COMPLETE / FAILED.
        """
        if self._event_bus is None:
            return
        for scene in scenes:
            self._event_bus.publish(PipelineEvent(
                event_type=EventType.SCENE_PROGRESS,
                execution_id=context.execution_id,
                stage=self.name,
                message=f"scene={scene.scene_id} planned",
                metadata={
                    **scene_to_payload(scene),
                    "phase": VideoPhase.PLANNED.value,
                    "progress": 0.0,
                },
            ))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _split_paragraphs(self, narrative: str) -> tuple[str, ...]:
        """Split narrative into ordered, non-empty paragraphs.

        Primary strategy: split on blank lines (``\\n\\n``).
        Fallback: when the narrative has no blank-line separation,
        group by single line breaks (or by sentence if even that is empty).
        """
        parts = [p.strip() for p in narrative.split("\n\n")]
        parts = [p for p in parts if p]
        if len(parts) > 1:
            return tuple(parts)

        # Fallback: split on single newline
        line_parts = [p.strip() for p in narrative.split("\n") if p.strip()]
        if len(line_parts) > 1:
            return tuple(line_parts)

        # Last resort: treat the whole narrative as one scene
        return (narrative.strip(),)

    def _build_scene(
        self,
        *,
        text: str,
        job_id: str,
        scene_index: int,
        scene_count: int,
        total_chars: int,
        total_duration: int,
        emotional_tone: str,
        content_style: str,
    ) -> SceneContract:
        # Use a stable, content-derived id instead of uuid so the same
        # script produces the same scene_ids (deterministic).
        scene_id = (
            f"{job_id[:8]}-{scene_index:03d}-"
            f"{uuid.uuid5(uuid.NAMESPACE_OID, text).hex[:8]}"
        )
        first_sentence = self._first_sentence(text)
        title = self._derive_title(first_sentence)
        narrative_goal = first_sentence[:200]
        visual_description = text
        # Pro-rate by character count, but never below the configured minimum.
        char_share = max(1, len(text))
        ratio = char_share / total_chars
        estimated_duration_seconds = max(
            self._min_duration, int(round(ratio * total_duration))
        )
        camera_direction = self._derive_camera_direction(text)
        if scene_count == 1:
            transition_type = "fade_in"
        elif scene_index == 0:
            transition_type = "fade_in"
        elif scene_index == scene_count - 1:
            transition_type = "fade_out"
        else:
            transition_type = "cut"

        return SceneContract(
            scene_id=scene_id,
            job_id=job_id,
            prompt=text,
            visual_prompt=visual_description,
            voiceover=narrative_goal,
            sound_design="",  # filled by a future audio-design stage
            status=SceneStatus.PENDING,
            title=title,
            narrative_goal=narrative_goal,
            visual_description=visual_description,
            estimated_duration_seconds=estimated_duration_seconds,
            camera_direction=camera_direction,
            emotional_tone=emotional_tone,
            transition_type=transition_type,
            characters_present=(),
        )

    @staticmethod
    def _first_sentence(text: str) -> str:
        import re

        match = re.search(r"[^.!?\n]+[.!?]", text)
        return match.group(0).strip() if match else text.strip()

    @staticmethod
    def _derive_title(first_sentence: str) -> str:
        words = first_sentence.split()
        head = " ".join(words[:8])
        return head[:80].strip().rstrip(",;:") or "Untitled Scene"

    def _derive_camera_direction(self, text: str) -> str:
        import re

        lowered = text.lower()
        for pattern, label in self._CAMERA_TABLE:
            if re.search(pattern, lowered):
                return label
        return self._DEFAULT_CAMERA_DIRECTION

    @staticmethod
    def _validate_scenes(
        scenes: tuple[SceneContract, ...],
        *,
        emotional_tone: str,
    ) -> None:
        if not scenes:
            raise StageExecutionError(
                "ScenePlannerStage produced zero scenes from non-empty narrative",
                stage="scene_planner",
            )
        for scene in scenes:
            if not scene.title:
                raise StageExecutionError(
                    "ScenePlannerStage produced scene with empty title",
                    stage="scene_planner",
                )
            if not scene.narrative_goal:
                raise StageExecutionError(
                    "ScenePlannerStage produced scene with empty narrative_goal",
                    stage="scene_planner",
                )
            if not scene.visual_description:
                raise StageExecutionError(
                    "ScenePlannerStage produced scene with empty visual_description",
                    stage="scene_planner",
                )
            if scene.estimated_duration_seconds <= 0:
                raise StageExecutionError(
                    "ScenePlannerStage produced scene with non-positive duration",
                    stage="scene_planner",
                )
            if not scene.camera_direction:
                raise StageExecutionError(
                    "ScenePlannerStage produced scene with empty camera_direction",
                    stage="scene_planner",
                )
            if not scene.emotional_tone:
                raise StageExecutionError(
                    "ScenePlannerStage produced scene with empty emotional_tone",
                    stage="scene_planner",
                )
            if scene.transition_type not in {"fade_in", "fade_out", "cut"}:
                raise StageExecutionError(
                    "ScenePlannerStage produced scene with invalid transition_type",
                    stage="scene_planner",
                )
            if not isinstance(scene.characters_present, tuple):
                raise StageExecutionError(
                    "ScenePlannerStage produced scene with non-tuple characters_present",
                    stage="scene_planner",
                )


class PromptOptimizerStage(BaseStage):
    """Optimize each scene's visual prompt for the target AI video provider.

    Reads ``context.scenes`` and writes ``optimized_prompt``,
    ``negative_prompt``, and ``provider_hint`` into each
    ``SceneContract``. Uses an injected AI text generator when
    available; otherwise applies deterministic heuristics.
    """

    name = "prompt_optimizer"

    def __init__(
        self,
        generate_text: Callable[[str], str] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._generate = generate_text

    def execute(self, context: PipelineContext) -> PipelineContext:
        if not context.scenes:
            raise StageExecutionError(
                "PromptOptimizerStage requires scenes in context",
                stage=self.name,
            )
        self._log.info(
            "stage.start stage=%s execution_id=%s scenes=%d",
            self.name, context.execution_id, len(context.scenes),
        )

        optimized = tuple(
            self._optimize_scene(scene, idx, len(context.scenes))
            for idx, scene in enumerate(context.scenes)
        )

        self._log.info(
            "stage.finish stage=%s scenes=%d", self.name, len(optimized),
        )
        return replace(context, scenes=optimized)

    def _optimize_scene(
        self,
        scene: SceneContract,
        idx: int,
        total: int,
    ) -> SceneContract:
        visual = scene.visual_prompt or scene.prompt

        if self._generate is not None:
            prompt_text = (
                f"Rewrite the following scene description as a detailed "
                f"text-to-video prompt. Include camera motion, lighting, "
                f"color palette, and atmosphere.\n\n{visual}"
            )
            optimized = self._generate(prompt_text)
        else:
            optimized = self._default_optimize(visual)

        return SceneContract(
            scene_id=scene.scene_id,
            job_id=scene.job_id,
            prompt=scene.prompt,
            visual_prompt=scene.visual_prompt,
            voiceover=scene.voiceover,
            sound_design=scene.sound_design,
            status=scene.status,
            title=scene.title,
            narrative_goal=scene.narrative_goal,
            visual_description=scene.visual_description,
            estimated_duration_seconds=scene.estimated_duration_seconds,
            camera_direction=scene.camera_direction,
            emotional_tone=scene.emotional_tone,
            transition_type=scene.transition_type,
            characters_present=scene.characters_present,
            optimized_prompt=optimized,
            negative_prompt="",
            provider_hint="",
            started_at=scene.started_at,
            completed_at=scene.completed_at,
            output_path=scene.output_path,
        )

    @staticmethod
    def _default_optimize(visual: str) -> str:
        import re
        cleaned = re.sub(r"\s+", " ", visual).strip()
        prefix = "Cinematic shot. "
        if any(w in cleaned.lower() for w in ("close-up", "macro")):
            prefix = "Extreme close-up shot. "
        elif any(w in cleaned.lower() for w in ("wide", "panorama", "landscape")):
            prefix = "Wide angle shot. "
        elif "tracking" in cleaned.lower() or "follow" in cleaned.lower():
            prefix = "Tracking shot. "
        return f"{prefix}{cleaned}"[:1000]


class AssetCollectionStage(BaseStage):
    """Collect and download assets needed for video production."""

    name = "asset_collection"

    def __init__(
        self,
        search_assets: Callable[[str, int], list[dict[str, Any]]] | None = None,
        download_dir: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._search = search_assets
        self._download_dir = download_dir

    def execute(self, context: PipelineContext) -> PipelineContext:
        if context.script is None:
            raise StageExecutionError(
                "AssetCollectionStage requires a script", stage=self.name,
            )
        self._log.info("stage.start stage=%s script_len=%d", self.name, len(context.script.content))

        assets: list[dict[str, Any]] = [{"type": "script", "source": "generated", "size_bytes": len(context.script.content)}]
        image_paths: list[str] = []
        video_clips: list[str] = []

        keywords = context.plan.search_keywords if context.plan else []
        for kw in keywords[:3]:
            if self._search:
                try:
                    results = self._search(kw, 2)
                    for r in results:
                        rpath = r.get("path") or r.get("url", "")
                        rtype = r.get("type", "image")
                        assets.append({"type": rtype, "source": rpath, "size_bytes": r.get("size", 0)})
                        if rtype == "image":
                            image_paths.append(rpath)
                        elif rtype == "video":
                            video_clips.append(rpath)
                except Exception as exc:
                    self._log.warning("asset.search_failed keyword=%s error=%s", kw, exc)

        manifest = AssetManifest(
            assets=tuple(assets),
            total_size_bytes=sum(a.get("size_bytes", 0) for a in assets),
            image_paths=tuple(image_paths),
            video_clips=tuple(video_clips),
        )
        self._log.info("stage.finish stage=%s assets=%d images=%d clips=%d", self.name, len(assets), len(image_paths), len(video_clips))
        return replace(context, asset_manifest=manifest, asset_package=manifest)


class VideoGenerationStage(BaseStage):
    """Generate AI video for each scene via a configured video provider.

    Reads ``context.scenes`` and dispatches each scene to a
    ``VideoProviderInterface`` obtained from ``ProviderFactory``.
    Writes per-scene ``output_path`` into each ``SceneContract``.

    When no ``provider_factory`` is given, falls back to FFmpeg
    placeholder videos per scene (useful for testing / dry-runs).
    """

    name = "video_generation"

    def __init__(
        self,
        provider_factory: Any | None = None,
        event_bus: EventBus | None = None,
        ffmpeg_path: str = "ffmpeg",
        ffprobe_path: str = "ffprobe",
        output_dir: str | None = None,
        poll_config: dict[str, float] | None = None,
        strict_verification: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._factory = provider_factory
        self._event_bus = event_bus
        self._ffmpeg = ffmpeg_path
        self._ffprobe = ffprobe_path
        self._output_dir = output_dir
        self._strict_verification = strict_verification
        # Polling defaults match the legacy time.sleep(2) behaviour
        # so that local development and tests complete quickly.
        self._poll_config = poll_config or {
            "initial_interval": 2.0,
            "max_timeout": 120.0,
            "backoff_factor": 1.5,
            "max_interval": 10.0,
            "jitter": 0.05,
        }

    def execute(self, context: PipelineContext) -> PipelineContext:
        if not context.scenes:
            raise StageExecutionError(
                "VideoGenerationStage requires scenes in context",
                stage=self.name,
            )

        self._log.info(
            "stage.start stage=%s execution_id=%s scenes=%d",
            self.name, context.execution_id, len(context.scenes),
        )

        output_dir = Path(self._output_dir) if self._output_dir else context.workspace_dir
        output_dir.mkdir(parents=True, exist_ok=True)

        updated_scenes: list[SceneContract] = []
        generated_videos: list[GeneratedVideo] = []
        for idx, scene in enumerate(context.scenes):
            self._emit_progress(context, scene, VideoPhase.WORKFLOW_CREATION, 0.0)

            if self._factory is not None:
                try:
                    scene, generated = self._generate_with_provider(
                        scene, context, output_dir,
                    )
                except Exception as exc:
                    # A configured provider must NEVER silently fall back to a
                    # fake/placeholder video. Any failure is surfaced as a typed
                    # FAILED scene so operators see exactly why generation did
                    # not happen (e.g. ComfyUI unreachable).
                    self._log.warning(
                        "video.provider_error scene=%s error_type=%s error=%s",
                        scene.scene_id, type(exc).__name__, exc,
                    )
                    scene, generated = self._fail_scene(
                        scene, context, exc, job_id=None,
                    )
                updated_scenes.append(scene)
                if generated is not None:
                    generated_videos.append(generated)
                continue

            # Production must NEVER fall back to placeholder/stub videos.
            # If no provider is configured, the scene fails loudly with
            # a typed error so operators see exactly why and the pipeline
            # does not produce any fake output.
            from app.providers.exceptions import VideoProviderError
            failed_scene, _ = self._fail_scene(
                scene, context,
                VideoProviderError(
                    "video_generation: no video provider configured (factory is None)"
                ),
                job_id=None,
            )
            updated_scenes.append(failed_scene)

        new_scenes = tuple(updated_scenes)
        completed = [s for s in new_scenes if s.status == SceneStatus.COMPLETE]
        failed = [s for s in new_scenes if s.status == SceneStatus.FAILED]

        self._log.info(
            "stage.finish stage=%s scenes=%d completed=%d failed=%d generated_videos=%d",
            self.name, len(new_scenes), len(completed), len(failed),
            len(generated_videos),
        )
        return replace(
            context,
            scenes=new_scenes,
            generated_videos=tuple(generated_videos),
        )

    def _generate_with_provider(
        self,
        scene: SceneContract,
        context: PipelineContext,
        output_dir: Path,
    ) -> tuple[SceneContract, GeneratedVideo | None]:
        """Run one scene through the configured video provider.

        Emits structured progress events for each lifecycle phase
        (workflow creation → queued → processing → downloading →
        complete) and attaches a :class:`GeneratedVideo` provenance
        record on success. Provider errors are translated, recorded
        in a ``failed`` progress event (with retry info), and surfaced
        as a FAILED scene — never raised.

        The entire interaction (capabilities → submit → poll → download)
        runs inside a *single* event loop so loop-bound provider
        resources (e.g. ``httpx.AsyncClient`` connection pools) stay
        valid across the whole job.
        """
        import asyncio

        from app.providers.exceptions import (
            ProviderGenerationError,
            VideoProviderError,
        )
        from app.providers.models import (
            VideoGenerationRequest,
            VideoJobState,
        )

        scene = scene_started(scene)
        provider = self._factory.create_video()

        self._emit_progress(context, scene, VideoPhase.WORKFLOW_CREATION, 0.05)

        async def _run() -> tuple[SceneContract, GeneratedVideo | None]:
            capabilities = await provider.get_capabilities()

            health_check = getattr(provider, "health_check", None)
            if callable(health_check):
                health = await health_check()
                if not health.healthy:
                    return self._fail_scene(
                        scene, context,
                        VideoProviderError(
                            health.error or "video provider unavailable",
                        ),
                        job_id=None,
                    )

            prompt = scene.optimized_prompt or scene.visual_prompt or scene.prompt
            negative = scene.negative_prompt or ""
            duration = max(1, scene.estimated_duration_seconds or 8)

            request = VideoGenerationRequest(
                scene_id=scene.scene_id,
                prompt=prompt,
                negative_prompt=negative,
                duration_seconds=duration,
                width=capabilities.max_resolution[0],
                height=capabilities.max_resolution[1],
                fps=capabilities.supported_fps[0] if capabilities.supported_fps else 24,
            )

            try:
                gen_start = time.perf_counter()
                handle = await provider.generate_scene(request)
            except VideoProviderError as exc:
                return self._fail_scene(scene, context, exc, job_id=None)

            self._emit_progress(
                context, scene, VideoPhase.UPLOAD, 0.1,
                job_id=handle.job_id,
            )

            async for status in provider.subscribe_progress(handle, **self._poll_config):
                if status.status == VideoJobState.QUEUED:
                    self._emit_progress(
                        context, scene, VideoPhase.QUEUED, 0.2,
                        job_id=handle.job_id,
                    )
                elif status.status == VideoJobState.PROCESSING:
                    self._emit_progress(
                        context, scene, VideoPhase.PROCESSING, status.progress,
                        job_id=handle.job_id,
                    )

                if status.status == VideoJobState.COMPLETE:
                    self._emit_progress(
                        context, scene, VideoPhase.DOWNLOADING, 0.9,
                        job_id=handle.job_id,
                    )
                    output_path = await provider.download_result(
                        handle, destination=str(output_dir),
                    )
                    try:
                        verify_report = self._verify_scene_output(
                            scene, context, handle, output_path, request,
                        )
                    except Exception as exc:
                        self._log.warning(
                            "video.verification_failed scene=%s output=%s error=%s",
                            scene.scene_id, output_path, exc,
                        )
                        return self._fail_scene(
                            scene, context,
                            ProviderGenerationError(str(exc)),
                            job_id=handle.job_id,
                        )
                    gen_time = time.perf_counter() - gen_start
                    print("\nREMOTE GENERATION SUCCESS")
                    print(f"Scene ID: {scene.scene_id}")
                    print(f"Prompt: {request.prompt[:120]}")
                    print(f"Generation Time: {gen_time:.2f}s")
                    print(f"Downloaded File: {output_path}")
                    print(
                        f"Resolution: "
                        f"{verify_report.get('width')}x{verify_report.get('height')}"
                    )
                    print(f"Duration: {float(verify_report.get('duration', 0)):.2f}s")
                    print(f"FPS: {verify_report.get('fps')}")
                    video = self._build_generated_video(
                        scene, output_path, handle, status,
                    )
                    scene_result = scene_completed(scene, output_path=output_path)
                    self._emit_progress(
                        context, scene_result, VideoPhase.COMPLETE, 1.0,
                        job_id=handle.job_id,
                        message=f"scene={scene.scene_id} video={Path(output_path).name}",
                    )
                    return scene_result, video

                if status.status in (VideoJobState.FAILED, VideoJobState.CANCELLED):
                    error = status.error or "job failed"
                    return self._fail_scene(
                        scene, context, ProviderGenerationError(error),
                        job_id=handle.job_id,
                    )

            raise StageExecutionError(
                "subscribe_progress ended without terminal state",
                stage=self.name,
            )

        try:
            return asyncio.run(_run())
        except VideoProviderError as exc:
            return self._fail_scene(scene, context, exc, job_id=None)

    def _verify_scene_output(
        self,
        scene: SceneContract,
        context: PipelineContext,
        handle: VideoJobHandle,
        output_path: str,
        request: VideoGenerationRequest,
    ) -> dict[str, Any]:
        """Validate a downloaded generation result before accepting it.

        Structural checks (exists, non-empty, valid codec, sane fps /
        duration / resolution, motion) always run.  When
        ``strict_verification`` is enabled the output must also match the
        requested fps, duration and resolution — any mismatch rejects the
        scene instead of silently accepting a wrong-size file.

        Returns the verifier report dict (width/height/duration/fps/codec/...)
        so callers can log or display the verified values.
        """
        verifier = RealGenerationVerifier(
            ffmpeg_path=self._ffmpeg, ffprobe_path=self._ffprobe,
        )
        verify_kwargs: dict[str, Any] = {}
        if self._strict_verification:
            verify_kwargs.update(
                expected_fps=request.fps,
                expected_duration_seconds=request.duration_seconds,
                expected_resolution=(request.width, request.height),
            )
        report = verifier.verify(output_path, **verify_kwargs)
        self._log.info(
            "video.verified scene=%s output=%s width=%s height=%s fps=%s "
            "duration=%ss codec=%s audio=%s bytes=%s",
            scene.scene_id, output_path,
            report.get("width"), report.get("height"), report.get("fps"),
            report.get("duration"), report.get("codec"), report.get("audio_codec"),
            report.get("file_size_bytes"),
        )
        return report

    def _fail_scene(
        self,
        scene: SceneContract,
        context: PipelineContext,
        error: Exception,
        *,
        job_id: str | None,
    ) -> tuple[SceneContract, None]:
        """Translate a provider error into a failed scene + failure event.

        Never raises — the pipeline always advances with the scene marked
        FAILED so downstream stages (MovieCompiler, etc.) can skip it.
        """
        from app.providers.exceptions import VideoProviderError

        translated = self._translate_video_error(error)
        self._log.warning(
            "video.scene_failed scene=%s job_id=%s error_type=%s error=%s",
            scene.scene_id, job_id, translated["error_type"], translated["message"],
        )
        failed = scene_failed(scene)
        self._emit_progress(
            context, failed, VideoPhase.FAILED, 0.0,
            job_id=job_id,
            message=f"scene={scene.scene_id} failed: {translated['message']}",
            error_type=translated["error_type"],
            retryable=translated["retryable"],
            retry_attempt_count=translated["retry_attempt_count"],
            backoff_seconds=translated["backoff_seconds"],
        )
        return failed, None

    def _translate_video_error(self, error: Exception) -> dict[str, Any]:
        """Map a provider exception to structured retry metadata.

        Retryable errors (rate limits, timeouts, transient failures) carry
        the executor's backoff configuration so the event consumer can act
        on them; non-retryable errors (validation, moderation) surface as-is.
        """
        from app.providers.exceptions import (
            ProviderContentModeratedError,
            ProviderGenerationError,
            ProviderInfrastructureError,
            ProviderInvalidRequestError,
            ProviderJobTimeoutError,
            ProviderRateLimitError,
            VideoProviderError,
        )

        retryable_errors = (
            ProviderRateLimitError,
            ProviderJobTimeoutError,
            ProviderGenerationError,
            ProviderInfrastructureError,
        )
        error_type = "VideoProviderError"
        if isinstance(error, ProviderContentModeratedError):
            error_type = "ProviderContentModeratedError"
        elif isinstance(error, ProviderInvalidRequestError):
            error_type = "ProviderInvalidRequestError"
        elif isinstance(error, ProviderRateLimitError):
            error_type = "ProviderRateLimitError"
        elif isinstance(error, ProviderJobTimeoutError):
            error_type = "ProviderJobTimeoutError"
        elif isinstance(error, ProviderGenerationError):
            error_type = "ProviderGenerationError"
        elif isinstance(error, VideoProviderError):
            error_type = type(error).__name__

        retryable = isinstance(error, retryable_errors)
        return {
            "error_type": error_type,
            "message": str(error),
            "retryable": retryable,
            "retry_attempt_count": 0,
            "backoff_seconds": self._poll_config.get("initial_interval", 2.0),
        }

    def _build_generated_video(
        self,
        scene: SceneContract,
        output_path: str,
        handle: Any,
        status: Any,
    ) -> GeneratedVideo:
        """Assemble the provenance record for a successfully generated video."""
        result = status.result if status is not None else None
        resolution = getattr(result, "resolution", None) if result is not None else None
        file_size = _file_size(output_path)
        return GeneratedVideo(
            scene_id=scene.scene_id,
            output_path=output_path,
            format=Path(output_path).suffix.lstrip(".") or "mp4",
            width=resolution[0] if resolution else None,
            height=resolution[1] if resolution else None,
            fps=getattr(result, "fps", None) if result is not None else None,
            duration_seconds=(
                getattr(result, "duration_seconds", None)
                if result is not None
                else None
            ),
            provider=getattr(handle, "provider", ""),
            provider_job_id=getattr(handle, "job_id", None),
            seed=getattr(result, "seed_used", None) if result is not None else None,
            file_size_bytes=file_size,
        )

    def _emit_progress(
        self,
        context: PipelineContext,
        scene: SceneContract,
        phase: VideoPhase,
        progress: float,
        *,
        job_id: str | None = None,
        message: str = "",
        error_type: str | None = None,
        retryable: bool | None = None,
        retry_attempt_count: int | None = None,
        backoff_seconds: float | None = None,
    ) -> None:
        if self._event_bus is None:
            return
        metadata: dict[str, Any] = {
            **scene_to_payload(scene),
            "phase": phase.value,
            "provider": getattr(self._factory, "_video_registry", {}).get("default", "ffmpeg"),
            "progress": progress,
        }
        if job_id is not None:
            metadata["job_id"] = job_id
        if error_type is not None:
            metadata["error_type"] = error_type
        if retryable is not None:
            metadata["retryable"] = retryable
        if retry_attempt_count is not None:
            metadata["retry_attempt_count"] = retry_attempt_count
        if backoff_seconds is not None:
            metadata["backoff_seconds"] = backoff_seconds
        self._event_bus.publish(PipelineEvent(
            event_type=EventType.SCENE_PROGRESS,
            execution_id=context.execution_id,
            stage=self.name,
            message=message or f"scene={scene.scene_id} phase={phase.value}",
            metadata=metadata,
        ))


class MusicStage(BaseStage):
    """Generate background music using an injected audio generator.

    Writes ``background_music_path`` into ``context.asset_manifest``.
    Falls back to silence (empty file) when no generator is available.
    """

    name = "music"

    def __init__(
        self,
        generate_music: Callable[[str, str], str] | None = None,
        output_dir: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._generate = generate_music
        self._output_dir = output_dir

    def execute(self, context: PipelineContext) -> PipelineContext:
        self._log.info(
            "stage.start stage=%s execution_id=%s",
            self.name, context.execution_id,
        )

        output_dir = Path(self._output_dir) if self._output_dir else context.workspace_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        music_path = str(output_dir / f"{context.execution_id}_music.mp3")

        if self._generate is not None:
            try:
                description = (
                    context.plan.emotional_tone
                    if context.plan is not None else "neutral"
                )
                result = self._generate(description, music_path)
                if result:
                    music_path = result
            except Exception as exc:
                self._log.warning("music.generation_failed error=%s", exc)

        if not Path(music_path).exists():
            music_path = write_silent_mp3(music_path)

        manifest = context.asset_manifest
        if manifest is not None:
            manifest_dict = {
                "assets": manifest.assets,
                "total_size_bytes": manifest.total_size_bytes,
                "audio_path": manifest.audio_path,
                "voiceover_path": manifest.voiceover_path,
                "background_music_path": music_path,
                "image_paths": manifest.image_paths,
                "video_clips": manifest.video_clips,
            }
        else:
            manifest_dict = {
                "assets": (),
                "total_size_bytes": 0,
                "audio_path": None,
                "voiceover_path": None,
                "background_music_path": music_path,
                "image_paths": (),
                "video_clips": (),
            }
        new_manifest = AssetManifest(**{
            k: v for k, v in manifest_dict.items()
            if k in AssetManifest.__dataclass_fields__
        })
        self._log.info("stage.finish stage=%s music=%s", self.name, music_path)
        return replace(context, asset_manifest=new_manifest, asset_package=new_manifest)


class SoundEffectsStage(BaseStage):
    """Generate per-scene sound effects from ``SceneContract.sound_design``.

    Falls back to a silent placeholder when no generator is available.
    Merges all sound effects into a single audio file referenced in
    ``context.asset_manifest``.
    """

    name = "sound_effects"

    def __init__(
        self,
        generate_audio: Callable[[str, str], str] | None = None,
        output_dir: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._generate = generate_audio
        self._output_dir = output_dir

    def execute(self, context: PipelineContext) -> PipelineContext:
        self._log.info(
            "stage.start stage=%s execution_id=%s scenes=%d",
            self.name, context.execution_id, len(context.scenes),
        )

        output_dir = Path(self._output_dir) if self._output_dir else context.workspace_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        effects_path = str(output_dir / f"{context.execution_id}_sfx.mp3")

        if context.scenes and self._generate is not None:
            sound_specs = ", ".join(
                s.sound_design for s in context.scenes if s.sound_design
            )
            if sound_specs:
                try:
                    result = self._generate(sound_specs, effects_path)
                    if result:
                        effects_path = result
                except Exception as exc:
                    self._log.warning("sfx.generation_failed error=%s", exc)

        if not Path(effects_path).exists():
            effects_path = write_silent_mp3(effects_path)

        manifest = context.asset_manifest
        manifest_dict = {
            "assets": manifest.assets if manifest is not None else (),
            "total_size_bytes": manifest.total_size_bytes if manifest is not None else 0,
            "audio_path": effects_path,
            "voiceover_path": manifest.voiceover_path if manifest is not None else None,
            "background_music_path": manifest.background_music_path if manifest is not None else None,
            "image_paths": manifest.image_paths if manifest is not None else (),
            "video_clips": manifest.video_clips if manifest is not None else (),
        }
        new_manifest = AssetManifest(**{
            k: v for k, v in manifest_dict.items()
            if k in AssetManifest.__dataclass_fields__
        })

        self._log.info("stage.finish stage=%s effects=%s", self.name, effects_path)
        return replace(context, asset_manifest=new_manifest)


class MovieCompilerStage(BaseStage):
    """Compile per-scene video clips into the final movie with audio overlay.

    Reads per-scene video files from ``context.scenes[*].output_path``
    and audio tracks from ``context.asset_manifest``, then concatenates
    everything with FFmpeg into a single output file.
    """

    name = "movie_compiler"

    def __init__(
        self,
        ffmpeg_path: str = "ffmpeg",
        output_dir: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._ffmpeg = ffmpeg_path
        self._output_dir = output_dir

    def execute(self, context: PipelineContext) -> PipelineContext:
        if not context.scenes:
            raise StageExecutionError(
                "MovieCompilerStage requires scenes in context",
                stage=self.name,
            )
        self._log.info(
            "stage.start stage=%s execution_id=%s scenes=%d",
            self.name, context.execution_id, len(context.scenes),
        )

        output_dir = Path(self._output_dir) if self._output_dir else context.workspace_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        output = str(output_dir / f"{context.execution_id}.mp4")

        scene_paths = [
            s.output_path for s in context.scenes
            if s.output_path and s.status == SceneStatus.COMPLETE
        ]

        if not scene_paths:
            # No scene produced a verified video — compiling a fake/black
            # placeholder would silently mask generation failures. Fail loudly.
            raise StageExecutionError(
                "MovieCompilerStage has no completed scene videos to compile — "
                "video generation failed for every scene",
                stage=self.name,
            )
        self._compile_movie(scene_paths, context, output)

        # Confirm the compiler produced a real file. No empty/placeholder
        # outputs may be returned as a successful manifest.
        output_file = Path(output)
        if not output_file.exists() or output_file.stat().st_size < 512:
            raise StageExecutionError(
                f"MovieCompilerStage output is missing or too small "
                f"({output_file.stat().st_size if output_file.exists() else 0} bytes) "
                f"at {output}",
                stage=self.name,
            )

        output_abs = str(output_file.resolve())
        print("\nMOVIE COMPILED SUCCESSFULLY")
        print(f"Output:\n{output_abs}")

        total_duration = sum(
            s.estimated_duration_seconds for s in context.scenes
            if s.status == SceneStatus.COMPLETE
        )
        manifest = VideoManifest(
            output_path=output,
            duration_seconds=total_duration,
            fps=30,
        )
        self._log.info(
            "stage.finish stage=%s output=%s scenes=%d duration=%ds",
            self.name, output, len(scene_paths), total_duration,
        )
        return replace(context, video_manifest=manifest, final_video=manifest)

    def _compile_movie(
        self,
        scene_paths: list[str],
        context: PipelineContext,
        output: str,
    ) -> None:
        import subprocess
        concat_file = Path(context.workspace_dir) / f"{context.execution_id}_concat.txt"
        concat_file.parent.mkdir(parents=True, exist_ok=True)
        concat_lines = [f"file '{p}'" for p in scene_paths]
        concat_file.write_text("\n".join(concat_lines), encoding="utf-8")

        audio_inputs: list[str] = []
        audio_filter_parts: list[str] = []
        audio_idx = 0

        if context.asset_manifest is not None:
            voiceover = context.asset_manifest.voiceover_path
            music = context.asset_manifest.background_music_path
            if voiceover and _file_size(voiceover):
                audio_inputs.extend(["-i", voiceover])
                audio_filter_parts.append(f"[{1 + audio_idx}:a]adelay=0|0[a{audio_idx}]")
                audio_idx += 1
            if music and _file_size(music):
                audio_inputs.extend(["-i", music])
                audio_filter_parts.append(f"[{1 + audio_idx}:a]volume=0.3[a{audio_idx}]")
                audio_idx += 1

        cmd = [self._ffmpeg, "-y", "-f", "concat", "-safe", "0",
               "-i", str(concat_file)]

        if audio_inputs:
            cmd.extend(audio_inputs)
            amix_inputs = "".join(f"[a{i}]" for i in range(audio_idx))
            audio_filter_parts.append(f"{amix_inputs}amix=inputs={audio_idx}:duration=first[aout]")
            cmd.extend(["-filter_complex", ";".join(audio_filter_parts)])
            cmd.extend(["-map", "0:v", "-map", "[aout]"])
        else:
            cmd.extend(["-map", "0:v"])

        cmd.extend([
            "-c:v", "libx264", "-preset", "fast", "-crf", "23",
            "-c:a", "aac", "-b:a", "192k",
            "-pix_fmt", "yuv420p",
            "-shortest",
            output,
        ])

        self._log.info("ffmpeg cmd=%s", " ".join(str(c) for c in cmd))
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            if r.returncode != 0:
                raise StageExecutionError(
                    f"ffmpeg movie compilation failed (returncode={r.returncode}): "
                    f"{(r.stderr or r.stdout).strip()[:500]}",
                    stage="movie_compiler",
                )
        except FileNotFoundError as exc:
            raise StageExecutionError(
                f"ffmpeg not found at {self._ffmpeg!r} — cannot compile movie "
                f"without a real ffmpeg binary (no placeholders allowed)",
                stage="movie_compiler",
            ) from exc
        finally:
            if concat_file.exists():
                concat_file.unlink()


class SubtitleStage(BaseStage):
    """Generate SRT subtitle file from script content."""

    name = "subtitles"

    def execute(self, context: PipelineContext) -> PipelineContext:
        if context.script is None:
            raise StageExecutionError("SubtitleStage requires a script", stage=self.name)
        self._log.info("stage.start stage=%s script_len=%d", self.name, len(context.script.content))

        lines = [l.strip() for l in context.script.content.split("\n") if l.strip()]
        total_duration = context.script.estimated_duration_seconds or max(30, len(lines) * 3)
        words = " ".join(lines).split()
        if not words:
            words = ["placeholder"]
        words_per_chunk = max(1, len(words) // max(1, total_duration // 3))
        chunks = [words[i:i + words_per_chunk] for i in range(0, len(words), words_per_chunk)]

        if not chunks:
            chunks = [words]

        srt_lines: list[str] = []
        chunk_duration = total_duration / len(chunks)
        for i, chunk in enumerate(chunks):
            start_sec = i * chunk_duration
            end_sec = min((i + 1) * chunk_duration, total_duration)
            start_ts = self._to_srt_time(start_sec)
            end_ts = self._to_srt_time(end_sec)
            srt_lines.append(str(i + 1))
            srt_lines.append(f"{start_ts} --> {end_ts}")
            srt_lines.append(" ".join(chunk))
            srt_lines.append("")

        srt_content = "\n".join(srt_lines)
        srt_path = str(context.workspace_dir / f"{context.execution_id}.srt")
        try:
            Path(srt_path).write_text(srt_content, encoding="utf-8")
        except OSError as exc:
            self._log.warning("subtitle.write_failed path=%s error=%s", srt_path, exc)

        result = SubtitleResult(
            format="srt",
            content=srt_content,
            file_path=srt_path if Path(srt_path).exists() else None,
            word_count=len(words),
            line_count=len(chunks),
        )
        self._log.info("stage.finish stage=%s chunks=%d words=%d", self.name, len(chunks), len(words))
        return replace(context, subtitles=result)

    @staticmethod
    def _to_srt_time(sec: float) -> str:
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = int(sec % 60)
        ms = int((sec - int(sec)) * 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


class ThumbnailStage(BaseStage):
    """Extract a thumbnail frame from the generated video using FFmpeg."""

    name = "thumbnail"

    def __init__(self, ffmpeg_path: str = "ffmpeg", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._ffmpeg = ffmpeg_path

    def execute(self, context: PipelineContext) -> PipelineContext:
        if context.video_manifest is None:
            raise StageExecutionError("ThumbnailStage requires a video_manifest", stage=self.name)
        self._log.info("stage.start stage=%s video=%s", self.name, context.video_manifest.output_path)

        video_path = Path(context.video_manifest.output_path)
        thumb_path = str(video_path.with_suffix(".jpg"))
        source_frame = None

        if video_path.exists() and video_path.stat().st_size > 0:
            import subprocess
            mid_point = context.video_manifest.duration_seconds // 2 if context.video_manifest.duration_seconds > 0 else 1
            cmd = [
                self._ffmpeg, "-y",
                "-ss", str(mid_point),
                "-i", str(video_path),
                "-vframes", "1",
                "-q:v", "2",
                "-s", "1280x720",
                thumb_path,
            ]
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                if r.returncode == 0:
                    source_frame = f"frame_at_{mid_point}s"
                else:
                    self._log.warning("thumbnail.ffmpeg_failed stderr=%s", r.stderr[:200])
            except FileNotFoundError:
                self._log.warning("thumbnail.ffmpeg_not_found")
            except subprocess.TimeoutExpired:
                self._log.warning("thumbnail.ffmpeg_timeout")

        result = ThumbnailResult(
            output_path=thumb_path,
            source_frame=source_frame,
        )
        self._log.info("stage.finish stage=%s output=%s frame=%s", self.name, thumb_path, source_frame or "none")
        return replace(context, thumbnail=result)


class MetadataStage(BaseStage):
    """Generate SEO-optimized title, description, and tags from the script and plan."""

    name = "metadata"

    def __init__(
        self,
        generate_text: Callable[[str], str] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._generate = generate_text

    def execute(self, context: PipelineContext) -> PipelineContext:
        if self._generate is None:
            raise StageExecutionError("MetadataStage requires a generate_text callable", stage=self.name)
        if context.plan is None:
            raise StageExecutionError("MetadataStage requires a plan", stage=self.name)
        if context.script is None:
            raise StageExecutionError("MetadataStage requires a script", stage=self.name)

        self._log.info("stage.start stage=%s topic=%s", self.name, context.plan.topic)

        prompt = (
            f"Generate YouTube metadata for a video.\n"
            f"Title: {context.script.title}\n"
            f"Topic: {context.plan.topic}\n"
            f"Style: {context.plan.content_style}\n"
            f"Tone: {context.plan.emotional_tone}\n"
            f"Keywords: {', '.join(context.plan.search_keywords[:5])}\n"
            f"Hashtags: {', '.join(context.plan.hashtags)}\n\n"
            f"Provide:\n"
            f"1) An SEO-optimized title (max 100 chars)\n"
            f"2) A compelling description (2-3 paragraphs)\n"
            f"3) 5-10 comma-separated tags"
        )
        raw = self._generate(prompt)
        parts = [p.strip() for p in raw.split("\n") if p.strip()]
        ai_title = context.script.title
        ai_desc = raw
        ai_tags = context.plan.hashtags[:5]

        for p in parts:
            if p.lower().startswith("title") or p.lower().startswith("1)"):
                candidate = p.split(":", 1)[-1].strip() if ":" in p else p[2:].strip()
                if candidate and len(candidate) <= 100:
                    ai_title = candidate
            elif p.lower().startswith("tag"):
                tag_part = p.split(":", 1)[-1].strip() if ":" in p else p
                parsed = [t.strip().strip("#").strip() for t in tag_part.split(",")]
                parsed = [t for t in parsed if t]
                if parsed:
                    ai_tags = tuple(parsed[:10])

        result = MetadataResult(
            title=ai_title,
            description=ai_desc.strip(),
            tags=tuple(ai_tags),
            category=self._infer_category(context.plan.topic),
            language=context.plan.language,
        )
        self._log.info("stage.finish stage=%s title=%r tags=%d", self.name, result.title, len(result.tags))
        return replace(
            context,
            output_metadata=result,
            metadata={"title": result.title, "description": result.description},
        )

    @staticmethod
    def _infer_category(topic: str) -> str:
        topic_lower = topic.lower()
        if any(w in topic_lower for w in ("game", "gaming", "playthrough", "esports")):
            return "Gaming"
        if any(w in topic_lower for w in ("music", "song", "album", "concert")):
            return "Music"
        if any(w in topic_lower for w in ("cook", "food", "recipe")):
            return "Howto & Style"
        if any(w in topic_lower for w in ("tutorial", "how to", "guide", "learn")):
            return "Education"
        if any(w in topic_lower for w in ("news", "current", "politics", "world")):
            return "News & Politics"
        if any(w in topic_lower for w in ("tech", "technology", "review", "gadget")):
            return "Science & Technology"
        if any(w in topic_lower for w in ("travel", "vlog", "daily")):
            return "Travel & Events"
        return "Entertainment"


class UploadStage(BaseStage):
    """Upload the video to YouTube using the YouTube Data API."""

    name = "upload"

    def __init__(
        self,
        upload_video: Callable[[str, MetadataResult], str] | None = None,
        platform: str = "youtube",
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._upload = upload_video
        self._platform = platform

    def execute(self, context: PipelineContext) -> PipelineContext:
        if context.video_manifest is None:
            raise StageExecutionError("UploadStage requires a video_manifest", stage=self.name)
        self._log.info("stage.start stage=%s video=%s", self.name, context.video_manifest.output_path)

        video_path = context.video_manifest.output_path
        metadata = context.output_metadata or MetadataResult(title="Untitled", description="")

        if self._upload is not None:
            video_id = self._upload(video_path, metadata)
            url = f"https://youtube.com/watch?v={video_id}" if video_id else None
            status = "uploaded" if video_id else "failed"
            self._log.info("upload.result video_id=%s url=%s", video_id, url)
        else:
            video_id = None
            url = None
            status = "pending"

        result = UploadResult(
            platform=self._platform,
            video_id=video_id,
            url=url,
            status=status,
            upload_response={"path": video_path, "title": metadata.title},
        )
        self._log.info("stage.finish stage=%s video_id=%s status=%s", self.name, video_id, status)
        return replace(context, upload=result, upload_result=result)


class NotificationStage(BaseStage):
    """Send a completion notification via configured channels."""

    name = "notification"

    def __init__(
        self,
        send_notification: Callable[[str], None] | None = None,
        channels: tuple[str, ...] = ("log",),
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._send = send_notification
        self._channels = channels

    def execute(self, context: PipelineContext) -> PipelineContext:
        video_id = context.upload.video_id if context.upload else None
        exec_id = context.execution_id
        self._log.info("stage.start stage=%s video_id=%s exec=%s", self.name, video_id, exec_id)

        url = context.upload.url if context.upload and context.upload.url else None
        title = context.output_metadata.title if context.output_metadata else "Untitled"
        stats = f" stages={len(context.completed_stages)} errors={len(context.errors)}"

        if video_id and url:
            message = (
                f"Video '{title}' (exec={exec_id}) completed successfully.\n"
                f"URL: {url}\n"
                f"Duration stages: {stats}"
            )
        else:
            message = (
                f"Video '{title}' (exec={exec_id}) completed (no upload).\n"
                f"Stats: {stats}"
            )

        sent = False
        if "console" in self._channels or "log" in self._channels:
            self._log.info("notification message=%s", message)
            sent = True

        if self._send is not None:
            try:
                self._send(message)
                sent = True
            except Exception as exc:
                self._log.warning("notification.send_failed error=%s", exc)

        result = NotificationResult(
            channels=self._channels,
            sent=sent,
            message=message,
        )
        self._log.info("stage.finish stage=%s sent=%s channels=%s", self.name, sent, self._channels)
        return replace(context, notification=result)


# ---------------------------------------------------------------------------
# Default stage factory
# ---------------------------------------------------------------------------


class VoiceoverStage(BaseStage):
    """Generate TTS voiceover audio from the script content."""

    name = "voiceover"

    def __init__(
        self,
        generate_audio: Callable[[str, str], str] | None = None,
        output_dir: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._generate_audio = generate_audio
        self._output_dir = output_dir

    def execute(self, context: PipelineContext) -> PipelineContext:
        if context.script is None:
            raise StageExecutionError("VoiceoverStage requires a script", stage=self.name)
        self._log.info("stage.start stage=%s script_len=%d", self.name, len(context.script.content))

        output_dir = Path(self._output_dir) if self._output_dir else context.workspace_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        audio_path = str(output_dir / f"{context.execution_id}_voiceover.mp3")

        if self._generate_audio is not None:
            try:
                result_path = self._generate_audio(context.script.content, audio_path)
                if result_path:
                    audio_path = result_path
            except Exception as exc:
                self._log.warning("voiceover.generation_failed error=%s", exc)

        manifest = context.asset_manifest
        if manifest is not None:
            manifest_dict = {
                "assets": manifest.assets,
                "total_size_bytes": manifest.total_size_bytes,
                "audio_path": audio_path,
                "voiceover_path": audio_path,
                "background_music_path": manifest.background_music_path,
                "image_paths": manifest.image_paths,
                "video_clips": manifest.video_clips,
            }
        else:
            manifest_dict = {
                "assets": (),
                "total_size_bytes": 0,
                "audio_path": audio_path,
                "voiceover_path": audio_path,
                "image_paths": (),
                "video_clips": (),
            }
        new_manifest = AssetManifest(**{
            k: v for k, v in manifest_dict.items()
            if k in AssetManifest.__dataclass_fields__
        })
        self._log.info("stage.finish stage=%s audio=%s", self.name, audio_path)
        return replace(context, asset_manifest=new_manifest, asset_package=new_manifest)


def build_default_stages(
    planner: Planner,
    generate_text: Callable[[str], str] | None = None,
    upload_video: Callable[[str, MetadataResult], str] | None = None,
    send_notification: Callable[[str], None] | None = None,
    render_video: Callable[[PipelineContext], str] | None = None,
    search_assets: Callable[[str, int], list[dict[str, Any]]] | None = None,
    generate_audio: Callable[[str, str], str] | None = None,
    generate_music: Callable[[str, str], str] | None = None,
    provider_factory: Any | None = None,
    event_bus: EventBus | None = None,
) -> list[PipelineStage]:
    return [
        PlannerStage(planner=planner),
        ResearchStage(generate_text=generate_text),
        ScriptStage(generate_text=generate_text),
        ScenePlannerStage(),
        PromptOptimizerStage(generate_text=generate_text),
        AssetCollectionStage(search_assets=search_assets),
        VideoGenerationStage(
            provider_factory=provider_factory,
            event_bus=event_bus,
            strict_verification=provider_factory is not None,
        ),
        VoiceoverStage(generate_audio=generate_audio),
        MusicStage(generate_music=generate_music),
        SoundEffectsStage(generate_audio=generate_audio),
        MovieCompilerStage(),
        SubtitleStage(),
        ThumbnailStage(),
        MetadataStage(generate_text=generate_text),
        UploadStage(upload_video=upload_video),
        NotificationStage(send_notification=send_notification),
    ]


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class _RunOptions:
    start_stage: str | None
    allow_skip: bool
    resume: bool
    dry_run: bool


class Pipeline:
    def __init__(
        self,
        stages: Sequence[PipelineStage],
        *,
        config: PipelineConfig,
        logger: logging.Logger | None = None,
        checkpoint_hook: CheckpointHook | None = None,
    ) -> None:
        if not stages:
            raise PipelineConfigurationError(
                "Pipeline requires at least one stage"
            )
        seen: set[str] = set()
        for stage in stages:
            name = getattr(stage, "name", None)
            if not isinstance(name, str) or not name:
                raise PipelineConfigurationError(
                    "Every stage must have a non-empty 'name' attribute"
                )
            if name in seen:
                raise PipelineConfigurationError(
                    f"Duplicate stage name: {name!r}"
                )
            seen.add(name)

        self._stages: tuple[PipelineStage, ...] = tuple(stages)
        self._config = config
        self._log = logger or _LOG
        self._hook: CheckpointHook = checkpoint_hook or NullCheckpointHook()
        self._log.debug(
            "Pipeline initialised stages=%s execution_id=%s",
            [s.name for s in self._stages], self._config.execution_id,
        )

    @property
    def stages(self) -> tuple[PipelineStage, ...]:
        return self._stages

    @property
    def config(self) -> PipelineConfig:
        return self._config

    def run(
        self,
        prompt: str,
        *,
        start_stage: str | None = None,
        allow_skip: bool = False,
        resume: bool = False,
        dry_run: bool = False,
    ) -> PipelineContext:
        options = _RunOptions(
            start_stage=start_stage,
            allow_skip=allow_skip,
            resume=resume,
            dry_run=dry_run,
        )
        self._validate_start_stage(options.start_stage)

        context = PipelineContext.bootstrap(prompt, config=self._config)
        self._log.info(
            "pipeline.start execution_id=%s stages=%d resume=%s dry_run=%s "
            "start_stage=%s",
            context.execution_id, len(self._stages), resume, dry_run,
            start_stage,
        )
        run_start = time.perf_counter()

        if dry_run:
            self._log.info(
                "pipeline.dry_run execution_id=%s planned=%s",
                context.execution_id,
                [s.name for s in self._stages],
            )
            self._log.info(
                "pipeline.finish execution_id=%s status=dry_run "
                "duration_ms=%d",
                context.execution_id,
                int((time.perf_counter() - run_start) * 1000),
            )
            return context

        start_index = self._resolve_start_index(options.start_stage)
        for index, stage in enumerate(self._stages):
            stage_name = stage.name
            if index < start_index:
                context = self._record_prestaged(
                    context, stage_name, reason="before start_stage"
                )
                continue

            if self._should_skip_stage(stage, context, options):
                context = self._record_skipped(context, stage_name, "should_skip")
                if not allow_skip:
                    raise StageExecutionError(
                        f"Stage {stage_name!r} requested to be skipped but "
                        f"allow_skip=False",
                        stage=stage_name,
                    )
                continue

            context = context.with_stage_started(stage_name)
            try:
                context = self._invoke_stage(stage, context)
            except PipelineError:
                raise
            except Exception as exc:
                from app.agents.planner import PlannerError
                if isinstance(exc, PlannerError):
                    self._log.error(
                        "stage.failed stage=%s planner_error=%s",
                        stage_name, exc,
                    )
                    context = context.with_stage_failed(stage_name, str(exc))
                    raise

                self._log.exception(
                    "stage.failed stage=%s error=%s", stage_name, exc
                )
                context = context.with_stage_failed(stage_name, str(exc))
                if self._config.fail_fast:
                    raise StageExecutionError(
                        f"Stage {stage_name!r} failed: {exc}",
                        stage=stage_name,
                        cause=exc,
                    ) from exc

        total_ms = int((time.perf_counter() - run_start) * 1000)
        self._log.info(
            "pipeline.finish execution_id=%s completed=%s duration_ms=%d "
            "warnings=%d errors=%d",
            context.execution_id,
            context.completed_stages,
            total_ms,
            len(context.warnings),
            len(context.errors),
        )
        return context

    def _invoke_stage(
        self,
        stage: PipelineStage,
        context: PipelineContext,
    ) -> PipelineContext:
        name = stage.name
        self._log.info(
            "stage.start stage=%s execution_id=%s",
            name, context.execution_id,
        )
        t0 = time.perf_counter()
        try:
            new_context = stage.execute(context)
        finally:
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            self._log.info(
                "stage.finish stage=%s execution_id=%s duration_ms=%d",
                name, context.execution_id, elapsed_ms,
            )
        if not isinstance(new_context, PipelineContext):
            raise StageExecutionError(
                f"Stage {name!r} returned {type(new_context).__name__}; "
                f"expected PipelineContext",
                stage=name,
            )
        return new_context.with_stage_completed(name, duration_ms=elapsed_ms)

    def _record_prestaged(
        self,
        context: PipelineContext,
        stage_name: str,
        *,
        reason: str,
    ) -> PipelineContext:
        self._log.info(
            "stage.prestaged stage=%s reason=%s", stage_name, reason,
        )
        updated = context.with_stage_completed(
            stage_name, duration_ms=0,
        ).with_warning(f"[{stage_name}] pre-completed: {reason}")
        self._fire_checkpoint(updated, stage_name, StageStatus.COMPLETED, 0)
        return updated

    def _record_skipped(
        self,
        context: PipelineContext,
        stage_name: str,
        reason: str,
    ) -> PipelineContext:
        self._log.info(
            "stage.skipped stage=%s reason=%s", stage_name, reason,
        )
        updated = context.with_stage_skipped(stage_name, reason)
        self._fire_checkpoint(
            updated, stage_name, StageStatus.SKIPPED, 0,
        )
        return updated

    def _fire_checkpoint(
        self,
        context: PipelineContext,
        stage_name: str,
        status: StageStatus,
        duration_ms: int,
    ) -> None:
        record = CheckpointRecord(
            execution_id=context.execution_id,
            stage=stage_name,
            status=status,
            completed_at=context.last_completed_at or _utc_now_iso(),
            duration_ms=duration_ms,
        )
        try:
            self._hook.on_checkpoint(record)
        except Exception:
            self._log.exception(
                "checkpoint.hook_failed stage=%s", stage_name,
            )

    def _should_skip_stage(
        self,
        stage: PipelineStage,
        context: PipelineContext,
        options: _RunOptions,
    ) -> bool:
        if not isinstance(stage, BaseStage):
            return False
        try:
            return bool(stage.should_skip(context))
        except Exception:
            self._log.exception(
                "stage.should_skip_error stage=%s", stage.name,
            )
            return False

    def _validate_start_stage(self, start_stage: str | None) -> None:
        if start_stage is None:
            return
        names = {s.name for s in self._stages}
        if start_stage not in names:
            raise PipelineConfigurationError(
                f"start_stage={start_stage!r} is not a registered stage. "
                f"Available: {sorted(names)}"
            )

    def _resolve_start_index(self, start_stage: str | None) -> int:
        if start_stage is None:
            return 0
        for index, stage in enumerate(self._stages):
            if stage.name == start_stage:
                return index
        return 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _new_execution_id() -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"exec_{ts}_{uuid.uuid4().hex[:8]}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(k): _safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_safe(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _safe(to_dict())
        except Exception:
            return f"<{type(value).__name__} to_dict() failed>"
    return f"<{type(value).__name__}>"


def _file_size(path: str | Path) -> int | None:
    """Return the size of ``path`` in bytes, or ``None`` if unavailable."""
    try:
        size = Path(path).stat().st_size
    except OSError:
        return None
    return int(size)


_KNOWN_VIDEO_CODECS = {
    "h264", "hevc", "h265", "vp9", "av1", "mpeg4", "mpeg2video",
    "mjpeg", "png", "bmp", "gif",  # image codecs — rejected when present as video
}
_VALID_VIDEO_CODECS = _KNOWN_VIDEO_CODECS - {"mjpeg", "png", "bmp", "gif"}
_VALID_AUDIO_CODECS = {
    "aac", "mp3", "mp2", "opus", "vorbis", "flac", "pcm_s16le",
    "pcm_s24le", "ac3", "eac3", "alac",
}


class RealGenerationVerifier:
    """Gatekeeper that rejects invalid AI video-generation outputs.

    A generated scene is only accepted when the downloaded file:

    * exists and is non-empty (not a corrupt/truncated stub),
    * contains a real video stream with a valid codec, positive
      resolution, a sane frame rate and positive duration,
    * is not black, not a solid colour, and actually contains motion
      (two sampled frames differ),
    * has valid audio when an audio stream is present (and always when
      ``require_audio`` is set),
    * and — under strict verification — matches the requested fps,
      duration, resolution and codec.

    Anything else raises :class:`ValueError` with a human-readable
    reason; the stage translates that into a FAILED scene so invalid
    output is never accepted silently.
    """

    def __init__(
        self,
        ffmpeg_path: str = "ffmpeg",
        ffprobe_path: str = "ffprobe",
        require_audio: bool = False,
    ) -> None:
        self._ffmpeg = ffmpeg_path
        self._ffprobe = ffprobe_path
        self._require_audio = require_audio

    def verify(
        self,
        path: str | Path,
        *,
        expected_fps: float | None = None,
        expected_duration_seconds: float | None = None,
        expected_resolution: tuple[int, int] | None = None,
        expected_codec: str | None = None,
    ) -> dict[str, Any]:
        return verify_generated_video(
            path,
            ffmpeg_path=self._ffmpeg,
            ffprobe_path=self._ffprobe,
            expected_fps=expected_fps,
            expected_duration_seconds=expected_duration_seconds,
            expected_resolution=expected_resolution,
            expected_codec=expected_codec,
            require_audio=self._require_audio,
        )


def verify_generated_video(
    path: str | Path,
    *,
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str = "ffprobe",
    expected_fps: float | None = None,
    expected_duration_seconds: float | None = None,
    expected_resolution: tuple[int, int] | None = None,
    expected_codec: str | None = None,
    require_audio: bool = False,
) -> dict[str, Any]:
    """Validate that *path* is a real, non-solid AI-generated video.

    Checks, in order:
    1. File exists and is larger than a degenerate empty/corrupt stub.
    2. ffprobe finds a video stream with a valid codec, positive
       resolution, a sane frame rate, and positive duration.
    3. When expectations are given, the probed values must match them
       (fps within ±2, duration within ±10%, exact resolution, codec).
    4. When ``require_audio`` is set, an audio stream with a known
       codec must be present; otherwise a present audio stream is
       validated but its absence is not an error.
    5. Two sampled frames are not solid color and are not byte-identical
       (i.e. the video actually has moving content).

    Raises
    ------
    ValueError
        Any check fails, with a human-readable reason.
    """
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError:
        raise ValueError(f"video output missing: {path}") from None
    if size <= 0:
        raise ValueError(f"video output is empty (0 bytes): {path}")
    if size < 512:
        raise ValueError(f"video output suspiciously small ({size} bytes): {path}")

    probe = _probe_video_ffprobe(p, ffprobe_path)
    streams = probe.get("streams") or []
    if not streams:
        raise ValueError(f"no video stream found in {path}")
    stream = streams[0]
    width = int(stream.get("width") or 0)
    height = int(stream.get("height") or 0)
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid video resolution {width}x{height} in {path}")
    duration = _probe_video_duration(stream, probe.get("format") or {})
    if duration is None or duration <= 0:
        raise ValueError(f"invalid video duration {duration!r} in {path}")

    codec = str(stream.get("codec_name") or "").lower()
    if not codec:
        raise ValueError(f"video stream in {path} has no codec")
    if codec not in _VALID_VIDEO_CODECS:
        raise ValueError(f"invalid video codec {codec!r} in {path}")

    fps = _probe_video_fps(stream, duration)
    if fps is None or fps <= 0:
        raise ValueError(f"invalid frame rate in {path}")

    audio_codec: str | None = None
    audio_probe = _probe_audio_ffprobe(p, ffprobe_path)
    audio_streams = audio_probe.get("streams") or []
    if audio_streams:
        audio_codec = str(audio_streams[0].get("codec_name") or "").lower()
        if audio_codec and audio_codec not in _VALID_AUDIO_CODECS:
            raise ValueError(f"invalid audio codec {audio_codec!r} in {path}")
    if require_audio and not audio_codec:
        raise ValueError(f"no audio stream found in {path}")

    if expected_fps is not None and abs(fps - float(expected_fps)) > 2.0:
        raise ValueError(
            f"fps mismatch: got {fps:.2f}, expected {expected_fps}"
        )
    if expected_duration_seconds is not None:
        diff = abs(duration - float(expected_duration_seconds))
        if diff > max(1.0, float(expected_duration_seconds) * 0.1):
            raise ValueError(
                f"duration mismatch: got {duration:.2f}s, "
                f"expected ~{expected_duration_seconds}s"
            )
    if expected_resolution is not None and (width, height) != tuple(expected_resolution):
        raise ValueError(
            f"resolution mismatch: got {width}x{height}, "
            f"expected {expected_resolution[0]}x{expected_resolution[1]}"
        )
    if expected_codec is not None and codec != str(expected_codec).lower():
        raise ValueError(
            f"codec mismatch: got {codec!r}, expected {expected_codec!r}"
        )

    _assert_moving_video(p, duration, ffmpeg_path)
    return {
        "width": width,
        "height": height,
        "duration": duration,
        "fps": round(fps, 3),
        "codec": codec,
        "audio_codec": audio_codec,
        "file_size_bytes": size,
    }


def _probe_video_ffprobe(path: str | Path, ffprobe_path: str) -> dict[str, Any]:
    """Run ffprobe against *path* and return parsed JSON (streams + format)."""
    cmd = [
        ffprobe_path, "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", (
            "stream=codec_type,codec_name,width,height,duration,nb_frames,avg_frame_rate"
        ),
        "-show_entries", "format=duration,size",
        "-of", "json",
        str(path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except Exception as exc:
        raise ValueError(f"ffprobe unavailable: {exc}") from exc
    if proc.returncode != 0:
        raise ValueError(
            f"ffprobe failed for {path}: "
            f"{(proc.stderr or proc.stdout).strip()[:300]}"
        )
    try:
        return json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"ffprobe output was not JSON: {exc}") from exc


def _probe_audio_ffprobe(path: str | Path, ffprobe_path: str) -> dict[str, Any]:
    """Probe the first audio stream (codec_name only).  Empty on failure."""
    cmd = [
        ffprobe_path, "-v", "error",
        "-select_streams", "a:0",
        "-show_entries", "stream=codec_type,codec_name,duration",
        "-of", "json",
        str(path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except Exception:
        return {}
    if proc.returncode != 0:
        return {}
    try:
        return json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return {}


def _probe_video_fps(stream: dict[str, Any], duration: float) -> float | None:
    """Derive frames-per-second from ffprobe metadata.

    Prefers ``avg_frame_rate`` (``num/den``) and falls back to
    ``nb_frames / duration``.
    """
    raw = stream.get("avg_frame_rate")
    if isinstance(raw, str) and raw not in ("", "0/0", "N/A"):
        try:
            num, _, den = raw.partition("/")
            den = den or "1"
            value = float(num) / float(den)
        except (ValueError, ZeroDivisionError):
            value = 0.0
        if value > 0:
            return value
    try:
        frames = int(stream.get("nb_frames") or 0)
    except (TypeError, ValueError):
        frames = 0
    if frames > 0 and duration > 0:
        return frames / duration
    return None


def _probe_video_duration(
    stream: dict[str, Any],
    format_info: dict[str, Any],
) -> float | None:
    for src in (stream, format_info):
        raw = src.get("duration")
        if raw:
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            if value > 0:
                return value
    return None


def _frame_luma(
    path: str | Path,
    timestamp: float,
    ffmpeg_path: str,
) -> tuple[float, float, bytes]:
    """Decode one gray frame at *timestamp*; return (mean, stdev, raw bytes)."""
    cmd = [
        ffmpeg_path, "-v", "error",
        "-i", str(path),
        "-ss", f"{timestamp:.3f}",
        "-frames:v", "1",
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=60)
    except Exception as exc:
        raise ValueError(f"ffmpeg unavailable: {exc}") from exc
    if proc.returncode != 0 or not proc.stdout:
        raise ValueError(
            f"could not decode frame at t={timestamp:.3f}s: "
            f"{proc.stderr.decode(errors='replace')[:200]}"
        )
    data = proc.stdout
    mean = sum(data) / len(data)
    variance = sum((b - mean) ** 2 for b in data) / len(data)
    return mean, variance ** 0.5, data


def _assert_moving_video(
    path: str | Path,
    duration: float,
    ffmpeg_path: str,
) -> None:
    t1 = max(0.0, min(duration * 0.2, duration * 0.5))
    t2 = min(duration * 0.8, max(duration - 0.05, duration * 0.5))
    if t2 <= t1:
        t2 = min(duration, t1 + 0.05)
    _, std1, frame1 = _frame_luma(path, t1, ffmpeg_path)
    _, std2, frame2 = _frame_luma(path, t2, ffmpeg_path)
    if std1 < 2.0 and std2 < 2.0:
        raise ValueError(
            f"video appears to be a solid color "
            f"(luma stddev {std1:.2f}, {std2:.2f})"
        )
    if frame1 == frame2:
        raise ValueError("video appears static (identical sampled frames)")


def write_silent_mp3(
    path: str | Path,
    ffmpeg_path: str = "ffmpeg",
    duration_sec: int = 3,
) -> str:
    """Write a real (playable) silent MP3 placeholder with FFmpeg.

    Falls back to an empty file only if FFmpeg itself fails, so the
    caller can still run.  Downstream consumers (MovieCompiler) skip
    empty audio tracks defensively.
    """
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_path, "-y",
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
        "-t", str(duration_sec),
        "-c:a", "libmp3lame", "-q:a", "9",
        str(dest),
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except Exception as exc:
        _LOG.warning("silent_mp3.failed path=%s error=%s", dest, exc)
    if not dest.exists() or dest.stat().st_size == 0:
        dest.write_text("")
    return str(dest)
