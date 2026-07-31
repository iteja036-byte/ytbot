from __future__ import annotations

import json
from pathlib import Path
import pytest

from app.agents.planner import ProductionPlan
from app.pipeline.executor import CheckpointStore, ExecutorConfig, PipelineExecutor
from app.pipeline.pipeline import (
    Pipeline,
    PipelineConfig,
    PipelineContext,
    build_default_stages,
)
from tests.conftest import sample_plan_factory


class _MockPlanner:
    def create_plan(self, prompt: str) -> ProductionPlan:
        return sample_plan_factory(prompt)


class TestWorkspacePersistence:
    def test_checkpoint_persistence(self, tmp_path: Path) -> None:
        store = CheckpointStore(tmp_path)
        ctx = PipelineContext.bootstrap(
            "test checkpoint",
            config=PipelineConfig(workspace_dir=tmp_path),
        )
        path = store.save(ctx.execution_id, ctx)
        assert path.exists()
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["execution_id"] == ctx.execution_id
        assert data["original_prompt"] == "test checkpoint"

    def test_checkpoint_roundtrip(self, tmp_path: Path) -> None:
        store = CheckpointStore(tmp_path)
        ctx = PipelineContext.bootstrap(
            "roundtrip test",
            config=PipelineConfig(workspace_dir=tmp_path),
        )
        ctx = ctx.with_stage_completed("planner", duration_ms=50)
        store.save(ctx.execution_id, ctx)
        loaded = store.load(ctx.execution_id)
        assert loaded is not None
        assert loaded.original_prompt == "roundtrip test"
        assert "planner" in loaded.completed_stages
        assert loaded.stage_durations_ms["planner"] == 50

    def test_checkpoint_overwrite(self, tmp_path: Path) -> None:
        store = CheckpointStore(tmp_path)
        ctx1 = PipelineContext.bootstrap("first", config=PipelineConfig(workspace_dir=tmp_path))
        store.save(ctx1.execution_id, ctx1)
        assert store.load(ctx1.execution_id) is not None
        ctx2 = PipelineContext.bootstrap("second", config=PipelineConfig(workspace_dir=tmp_path))
        store.save(ctx2.execution_id, ctx2)
        assert store.load(ctx2.execution_id) is not None
        assert store.load(ctx1.execution_id) is not None

    def test_executor_workspace_creation(self, tmp_path: Path) -> None:
        planner = _MockPlanner()
        stages = build_default_stages(
            planner=planner,
            generate_text=lambda p: "Mock content.",
            upload_video=lambda p, m: "vid_123",
            send_notification=lambda m: None,
            render_video=lambda ctx: "/tmp/test.mp4",
            search_assets=lambda q, m: [],
            generate_audio=lambda t, p: p,
        )
        pl = Pipeline(stages, config=PipelineConfig(workspace_dir=tmp_path))
        config = ExecutorConfig(workspace_dir=tmp_path)
        executor = PipelineExecutor(pl, config=config)
        report = executor.execute("Test workspace creation")
        assert report.status == "completed"

    def test_workspace_dir_creation(self, tmp_path: Path) -> None:
        ctx = PipelineContext.bootstrap(
            "test",
            config=PipelineConfig(workspace_dir=tmp_path / "nested" / "dir"),
        )
        assert ctx.workspace_dir == tmp_path / "nested" / "dir"

    def test_checkpoint_store_directory_creation(self, tmp_path: Path) -> None:
        checkpoints_dir = tmp_path / "deep" / "nested" / "checkpoints"
        store = CheckpointStore(checkpoints_dir)
        ctx = PipelineContext.bootstrap("test", config=PipelineConfig(workspace_dir=tmp_path))
        store.save(ctx.execution_id, ctx)
        assert checkpoints_dir.exists()
        loaded = store.load(ctx.execution_id)
        assert loaded is not None
        assert loaded.original_prompt == "test"

    def test_multiple_checkpoints_same_execution(self, tmp_path: Path) -> None:
        store = CheckpointStore(tmp_path)
        ctx = PipelineContext.bootstrap("test", config=PipelineConfig(workspace_dir=tmp_path))
        ctx1 = ctx.with_stage_completed("planner", duration_ms=50)
        store.save(ctx.execution_id, ctx1)
        ctx2 = ctx1.with_stage_completed("render", duration_ms=200)
        store.save(ctx.execution_id, ctx2)
        loaded = store.load(ctx.execution_id)
        assert loaded is not None
        assert len(loaded.completed_stages) == 2

    def test_corrupted_checkpoint(self, tmp_path: Path) -> None:
        store = CheckpointStore(tmp_path)
        ctx = PipelineContext.bootstrap("test", config=PipelineConfig(workspace_dir=tmp_path))
        path = store.save(ctx.execution_id, ctx)
        path.write_text("corrupted json{")
        loaded = store.load(ctx.execution_id)
        assert loaded is None
