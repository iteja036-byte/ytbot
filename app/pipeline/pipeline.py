"""Production-grade orchestration engine for the video creation platform.

This module is the central execution engine of the application. It does
not implement any production step itself; it only orchestrates
collaborators. Every future feature plugs in by implementing
:class:`PipelineStage` and registering it on a :class:`Pipeline`.

Design pillars
--------------
* **Inversion of control** - the pipeline never instantiates stages.
  Callers wire stages (and the :class:`Planner`) via the constructor.
* **Single shared context** - :class:`PipelineContext` is the only
  state passed between stages. No globals, no module-level caches.
* **Common contract** - every stage implements the
  :class:`PipelineStage` protocol (``name`` + ``execute(context)``).
  The pipeline never inspects stage internals.
* **Deterministic ordering** - stages run in the order they appear in
  the registry. New stages are added by appending to the list.
* **Failure transparency** - planner exceptions propagate unwrapped;
  other stages raise :class:`StageExecutionError` which preserves
  stage, message, and original cause.
* **Checkpoint-ready** - every successful stage produces a checkpoint
  via an injected :class:`CheckpointHook`. Persistence is the hook's
  job, not the pipeline's.
* **Resume-aware** - ``Pipeline.run`` accepts ``start_stage``,
  ``allow_skip``, ``resume``, ``dry_run``. Today they steer logging
  and stage skipping; tomorrow they can drive a real resume store.
"""

from __future__ import annotations

import logging
import time
import uuid
from abc import abstractmethod
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from app.agents.planner import (
    Planner,
    PlannerConfig,
    ProductionPlan,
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
    "ScriptStage",
    "DownloadStage",
    "ClipSelectionStage",
    "EditorStage",
    "ReviewStage",
    "UploadStage",
]

_LOG = logging.getLogger("app.pipeline.pipeline")


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class StageStatus(str, Enum):
    """Lifecycle status of a stage within an execution."""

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
    """The pipeline was misconfigured (missing stage, bad config, ...)."""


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

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        base = super().__str__()
        return f"[{self.stage}] {base}"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class PipelineConfig:
    """Static configuration for a :class:`Pipeline` instance."""

    workspace_dir: Path = field(default_factory=lambda: Path("workspace"))
    execution_id: str | None = None  # auto-generated when None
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
    """Immutable snapshot of progress after a stage completes."""

    execution_id: str
    stage: str
    status: StageStatus
    completed_at: str
    duration_ms: int


class CheckpointHook(Protocol):
    """Strategy interface for persisting checkpoint records.

    Implementations are injected into :class:`Pipeline`; the pipeline
    itself does not know how (or whether) checkpoints are persisted.
    """

    def on_checkpoint(self, record: CheckpointRecord) -> None: ...


class NullCheckpointHook:
    """Default no-op hook. Used when no persistence is required."""

    def on_checkpoint(self, record: CheckpointRecord) -> None:  # noqa: D401
        """Discard the checkpoint."""
        return None


# ---------------------------------------------------------------------------
# Stage protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class PipelineStage(Protocol):
    """Common contract every stage must satisfy.

    Concrete stages may subclass :class:`BaseStage` for free
    bookkeeping, or implement this protocol directly.
    """

    name: str

    def execute(self, context: "PipelineContext") -> "PipelineContext":
        """Run the stage, returning a (possibly updated) context."""
        ...


class BaseStage:
    """Convenience base class. Stages may subclass this for free
    ``name`` handling and consistent logging, but it is not required -
    any object with a ``name`` attribute and an ``execute(context)``
    method satisfies :class:`PipelineStage`.
    """

    #: Override in subclasses.
    name: str = "unnamed-stage"

    def __init__(self, *, logger: logging.Logger | None = None) -> None:
        self._log = logger or _LOG

    @abstractmethod
    def execute(self, context: "PipelineContext") -> "PipelineContext":
        """Run the stage. Must return the (possibly updated) context."""
        raise NotImplementedError

    # Hooks subclasses may override ---------------------------------------
    def should_skip(self, context: "PipelineContext") -> bool:  # noqa: D401
        """Return ``True`` to skip the stage. Default: never skip."""
        return False


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class PipelineContext:
    """Shared, mutable state passed between every stage.

    The pipeline and stages exchange this single object. Stages must
    return a (possibly replaced) context rather than mutating
    out-of-band state.
    """

    # --- Identity -------------------------------------------------------
    execution_id: str
    workspace_dir: Path
    started_at: str

    # --- Input -----------------------------------------------------------
    original_prompt: str

    # --- Artifacts (filled in by stages) --------------------------------
    plan: ProductionPlan | None = None
    research: Any = None
    script: Any = None
    asset_package: Any = None
    downloaded_assets: list[Any] = field(default_factory=list)
    selected_clips: list[Any] = field(default_factory=list)
    subtitles: Any = None
    final_video: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)
    upload_result: Any = None

    # --- Provenance ------------------------------------------------------
    current_stage: str | None = None
    completed_stages: list[str] = field(default_factory=list)
    stage_durations_ms: dict[str, int] = field(default_factory=dict)
    last_completed_at: str | None = None
    stage_status: dict[str, StageStatus] = field(default_factory=dict)

    # --- Diagnostics -----------------------------------------------------
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    # ----- Factory -------------------------------------------------------

    @classmethod
    def bootstrap(
        cls,
        prompt: str,
        *,
        config: PipelineConfig,
    ) -> "PipelineContext":
        """Construct a fresh context for a new execution."""
        if not prompt or not prompt.strip():
            raise PipelineConfigurationError(
                "PipelineContext.bootstrap requires a non-empty prompt"
            )
        return cls(
            execution_id=config.execution_id or _new_execution_id(),
            workspace_dir=config.workspace_dir,
            started_at=_utc_now_iso(),
            original_prompt=prompt.strip(),
        )

    # ----- Mutation helpers ---------------------------------------------

    def with_stage_started(self, stage: str) -> "PipelineContext":
        return replace(self, current_stage=stage, stage_status={
            **self.stage_status, stage: StageStatus.RUNNING,
        })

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
        return replace(
            self,
            current_stage=None,
            completed_stages=[*self.completed_stages, stage],
            stage_durations_ms={
                **self.stage_durations_ms, stage: duration_ms,
            },
            stage_status=new_status,
            last_completed_at=_utc_now_iso(),
            **updates,
        )

    def with_stage_skipped(self, stage: str, reason: str) -> "PipelineContext":
        new_status = {**self.stage_status, stage: StageStatus.SKIPPED}
        return replace(
            self,
            current_stage=None,
            stage_status=new_status,
            warnings=[*self.warnings, f"[{stage}] skipped: {reason}"],
        )

    def with_stage_failed(self, stage: str, error: str) -> "PipelineContext":
        new_status = {**self.stage_status, stage: StageStatus.FAILED}
        return replace(
            self,
            current_stage=None,
            stage_status=new_status,
            errors=[*self.errors, f"[{stage}] {error}"],
        )

    def with_warning(self, message: str) -> "PipelineContext":
        return replace(self, warnings=[*self.warnings, message])

    def to_dict(self) -> dict[str, Any]:
        """Serialize the context to a JSON-safe dict (artifacts may be
        ``None`` or already-JSON-safe types; we do not deep-coerce).
        """
        return {
            "execution_id": self.execution_id,
            "workspace_dir": str(self.workspace_dir),
            "started_at": self.started_at,
            "original_prompt": self.original_prompt,
            "plan": self.plan.to_dict() if self.plan is not None else None,
            "research": _safe(self.research),
            "script": _safe(self.script),
            "asset_package": _safe(self.asset_package),
            "downloaded_assets": [_safe(a) for a in self.downloaded_assets],
            "selected_clips": [_safe(c) for c in self.selected_clips],
            "subtitles": _safe(self.subtitles),
            "final_video": _safe(self.final_video),
            "metadata": dict(self.metadata),
            "upload_result": _safe(self.upload_result),
            "current_stage": self.current_stage,
            "completed_stages": list(self.completed_stages),
            "stage_durations_ms": dict(self.stage_durations_ms),
            "last_completed_at": self.last_completed_at,
            "stage_status": {
                k: v.value for k, v in self.stage_status.items()
            },
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# Stage implementations
# ---------------------------------------------------------------------------


class PlannerStage(BaseStage):
    """The only real stage in the initial release.

    Delegates to a :class:`Planner` instance to convert the user's
    prompt into a :class:`ProductionPlan`.
    """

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
        return replace(context, plan=plan)


class ResearchStage(BaseStage):
    """Placeholder. Replaced by the Research agent later."""

    name = "research"

    def execute(self, context: PipelineContext) -> PipelineContext:
        raise NotImplementedError(
            "ResearchStage is a placeholder; replace with the Research agent."
        )


class ScriptStage(BaseStage):
    """Placeholder. Replaced by the Script agent later."""

    name = "script"

    def execute(self, context: PipelineContext) -> PipelineContext:
        raise NotImplementedError(
            "ScriptStage is a placeholder; replace with the Script agent."
        )


class DownloadStage(BaseStage):
    """Placeholder. Replaced by the Downloader later."""

    name = "download"

    def execute(self, context: PipelineContext) -> PipelineContext:
        raise NotImplementedError(
            "DownloadStage is a placeholder; replace with the Downloader."
        )


class ClipSelectionStage(BaseStage):
    """Placeholder. Replaced by the Clip Selector later."""

    name = "clip_selection"

    def execute(self, context: PipelineContext) -> PipelineContext:
        raise NotImplementedError(
            "ClipSelectionStage is a placeholder; replace with the Clip Selector."
        )


class EditorStage(BaseStage):
    """Placeholder. Replaced by the Editor later."""

    name = "editor"

    def execute(self, context: PipelineContext) -> PipelineContext:
        raise NotImplementedError(
            "EditorStage is a placeholder; replace with the Editor."
        )


class ReviewStage(BaseStage):
    """Placeholder. Replaced by the Reviewer later."""

    name = "review"

    def execute(self, context: PipelineContext) -> PipelineContext:
        raise NotImplementedError(
            "ReviewStage is a placeholder; replace with the Reviewer."
        )


class UploadStage(BaseStage):
    """Placeholder. Replaced by the Uploader later."""

    name = "upload"

    def execute(self, context: PipelineContext) -> PipelineContext:
        raise NotImplementedError(
            "UploadStage is a placeholder; replace with the Uploader."
        )


# ---------------------------------------------------------------------------
# Default stage factory
# ---------------------------------------------------------------------------


def build_default_stages(planner: Planner) -> list[PipelineStage]:
    """Return the canonical stage list for the current release.

    The order is the canonical execution order. Adding a new stage in
    the future is a matter of:
      1. implementing :class:`PipelineStage`
      2. inserting it in the right slot here
    No pipeline code needs to change.
    """
    return [
        PlannerStage(planner=planner),
        ResearchStage(),
        ScriptStage(),
        DownloadStage(),
        ClipSelectionStage(),
        EditorStage(),
        ReviewStage(),
        UploadStage(),
    ]


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class _RunOptions:
    """Internal, normalized form of the kwargs to :meth:`Pipeline.run`."""

    start_stage: str | None
    allow_skip: bool
    resume: bool
    dry_run: bool


class Pipeline:
    """The orchestrator. Owns no production logic; only stages, config,
    a logger, and a checkpoint hook.
    """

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
        # Reject duplicate stage names early - they break checkpoint
        # bookkeeping and confuse log readers.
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

    # ----- Properties ----------------------------------------------------

    @property
    def stages(self) -> tuple[PipelineStage, ...]:
        return self._stages

    @property
    def config(self) -> PipelineConfig:
        return self._config

    # ----- Public API ----------------------------------------------------

    def run(
        self,
        prompt: str,
        *,
        start_stage: str | None = None,
        allow_skip: bool = False,
        resume: bool = False,
        dry_run: bool = False,
    ) -> PipelineContext:
        """Execute the pipeline end-to-end.

        Parameters
        ----------
        prompt
            The raw user prompt. Required.
        start_stage
            Optional stage name to start from. Earlier stages are
            treated as already completed (their status is recorded
            but they are not executed).
        allow_skip
            When ``True``, a stage whose ``should_skip(context)``
            returns ``True`` is skipped with a warning. When
            ``False`` (the default), a skip decision aborts the run
            with a :class:`StageExecutionError`.
        resume
            Reserved for future resume support. Today, it only
            changes a log line so callers can already wire it in.
        dry_run
            Reserved for future dry-run support. Today, it causes the
            pipeline to log every stage it *would* run, then return
            the freshly-bootstrapped context without invoking any
            stage.

        Returns
        -------
        PipelineContext
            The final context, including all completed stages and
            produced artifacts.

        Raises
        ------
        PipelineConfigurationError
            The pipeline is misconfigured (bad stage name, ...).
        StageExecutionError
            A stage failed. Planner exceptions propagate unwrapped.
        """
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
            # Stages before start_stage are recorded as "completed" by
            # the caller (resume semantics) - the pipeline does not
            # invent their outputs.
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
                # Pipeline-level errors are already structured.
                raise
            except Exception as exc:  # noqa: BLE001 - we rewrap everything
                # Planner errors propagate as-is so the caller can
                # handle plan / AI failures directly. Anything else
                # becomes a StageExecutionError.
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
                # fail_fast=False: continue with the next stage.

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

    # ----- Internals -----------------------------------------------------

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
        except Exception:  # pragma: no cover - defensive
            # A faulty hook must never break the pipeline.
            self._log.exception(
                "checkpoint.hook_failed stage=%s", stage_name,
            )

    def _should_skip_stage(
        self,
        stage: PipelineStage,
        context: PipelineContext,
        options: _RunOptions,
    ) -> bool:
        # Only stages derived from BaseStage expose should_skip.
        if not isinstance(stage, BaseStage):
            return False
        try:
            return bool(stage.should_skip(context))
        except Exception:  # noqa: BLE001 - defensive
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
        # Validated above; unreachable.
        return 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _new_execution_id() -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"exec_{ts}_{uuid.uuid4().hex[:8]}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe(value: Any) -> Any:
    """Best-effort coercion to a JSON-serialisable representation.

    Stages are free to attach any object to the context; when the
    context is serialised, anything with a ``to_dict`` method is
    coerced, anything JSON-primitive is left alone, and everything
    else is stringified with its type name to avoid crashing the
    serialiser.
    """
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
        except Exception:  # noqa: BLE001 - defensive
            return f"<{type(value).__name__} to_dict() failed>"
    return f"<{type(value).__name__}>"
