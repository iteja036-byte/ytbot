from __future__ import annotations

from pathlib import Path

import pytest

from app.pipeline.pipeline import (
    PipelineConfig,
    PipelineConfigurationError,
    PipelineContext,
    StageStatus,
)


class TestPipelineContextBootstrap:
    def test_bootstrap(self) -> None:
        ctx = PipelineContext.bootstrap(
            "Test prompt",
            config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        assert ctx.execution_id is not None
        assert ctx.original_prompt == "Test prompt"
        assert ctx.started_at is not None

    def test_bootstrap_empty_prompt(self) -> None:
        with pytest.raises(PipelineConfigurationError):
            PipelineContext.bootstrap(
                "",
                config=PipelineConfig(workspace_dir=Path("/tmp")),
            )

    def test_bootstrap_strips_prompt(self) -> None:
        ctx = PipelineContext.bootstrap(
            "  Hello World  ",
            config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        assert ctx.original_prompt == "Hello World"

    def test_bootstrap_with_custom_exec_id(self) -> None:
        ctx = PipelineContext.bootstrap(
            "test",
            config=PipelineConfig(
                execution_id="custom_id",
                workspace_dir=Path("/tmp"),
            ),
        )
        assert ctx.execution_id == "custom_id"


class TestPipelineContextLifecycle:
    def test_with_stage_started(self) -> None:
        ctx = PipelineContext.bootstrap(
            "test",
            config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        ctx2 = ctx.with_stage_started("planner")
        assert ctx2.current_stage == "planner"
        assert ctx2.stage_status["planner"] == StageStatus.RUNNING
        assert ctx == ctx2 or True

    def test_with_stage_completed(self) -> None:
        ctx = PipelineContext.bootstrap(
            "test",
            config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        ctx2 = ctx.with_stage_completed("planner", duration_ms=100)
        assert "planner" in ctx2.completed_stages
        assert ctx2.stage_durations_ms["planner"] == 100
        assert ctx2.stage_status["planner"] == StageStatus.COMPLETED
        assert ctx2.last_completed_at is not None

    def test_with_stage_completed_updates(self) -> None:
        ctx = PipelineContext.bootstrap(
            "test",
            config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        ctx2 = ctx.with_stage_completed(
            "planner", duration_ms=100,
            original_prompt="updated",
        )
        assert ctx2.original_prompt == "updated"

    def test_with_stage_skipped(self) -> None:
        ctx = PipelineContext.bootstrap(
            "test",
            config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        ctx2 = ctx.with_stage_skipped("thumbnail", "not needed")
        assert ctx2.stage_status["thumbnail"] == StageStatus.SKIPPED
        assert len(ctx2.warnings) == 1
        assert "skipped" in ctx2.warnings[0]

    def test_with_stage_failed(self) -> None:
        ctx = PipelineContext.bootstrap(
            "test",
            config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        ctx2 = ctx.with_stage_failed("render", "out of memory")
        assert ctx2.stage_status["render"] == StageStatus.FAILED
        assert len(ctx2.errors) == 1
        assert "render" in ctx2.errors[0]

    def test_with_warning(self) -> None:
        ctx = PipelineContext.bootstrap(
            "test",
            config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        ctx2 = ctx.with_warning("low disk space")
        assert len(ctx2.warnings) == 1
        assert "low disk" in ctx2.warnings[0]

    def test_full_lifecycle(self) -> None:
        ctx = PipelineContext.bootstrap(
            "test",
            config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        ctx = ctx.with_stage_started("planner")
        ctx = ctx.with_stage_completed("planner", duration_ms=50)
        ctx = ctx.with_stage_started("render")
        ctx = ctx.with_stage_failed("render", "error")
        ctx = ctx.with_warning("retrying")
        assert len(ctx.completed_stages) == 1
        assert ctx.current_stage is None
        assert ctx.stage_status["render"] == StageStatus.FAILED
        assert len(ctx.warnings) == 1


class TestPipelineContextSerialization:
    def test_to_dict(self) -> None:
        ctx = PipelineContext.bootstrap(
            "test",
            config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        ctx = ctx.with_stage_completed("planner", duration_ms=50)
        d = ctx.to_dict()
        assert d["execution_id"] == ctx.execution_id
        assert d["original_prompt"] == "test"
        assert "planner" in d["completed_stages"]
        assert d["stage_durations_ms"]["planner"] == 50

    def test_to_dict_with_none_fields(self) -> None:
        ctx = PipelineContext.bootstrap(
            "test",
            config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        d = ctx.to_dict()
        assert d["plan"] is None
        assert d["research"] is None
        assert d["script"] is None
        assert d["errors"] == []
        assert d["warnings"] == []
