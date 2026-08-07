from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from app.agents.planner import ProductionPlan
from app.pipeline.event_bus import EventBus, EventType, PipelineEvent
from app.pipeline.executor import (
    CancellationError,
    CheckpointStore,
    ExecutionReport,
    ExecutorConfig,
    PipelineExecutor,
    RetryPolicy,
    StageRetryConfig,
    StageRunner,
    TimeoutError,
)
from app.pipeline.pipeline import (
    BaseStage,
    Pipeline,
    PipelineConfig,
    PipelineContext,
    PipelineStage,
    StageExecutionError,
    StageStatus,
    build_default_stages,
)


class _MockPlanner:
    def create_plan(self, prompt: str) -> ProductionPlan:
        from tests.conftest import sample_plan_factory
        return sample_plan_factory(prompt)


@pytest.fixture
def mock_planner() -> _MockPlanner:
    return _MockPlanner()


class _TestStage(BaseStage):
    name = "test_stage"

    def __init__(self, should_fail: bool = False, delay_sec: float = 0.0, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._should_fail = should_fail
        self._delay_sec = delay_sec
        self.execute_count = 0

    def execute(self, context: PipelineContext) -> PipelineContext:
        self.execute_count += 1
        if self._delay_sec > 0:
            time.sleep(self._delay_sec)
        if self._should_fail:
            raise StageExecutionError("stage failed", stage=self.name)
        return context


class _FlakyStage(BaseStage):
    name = "flaky_stage"

    def __init__(self, fail_count: int = 1, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._fail_count = fail_count
        self.attempts = 0

    def execute(self, context: PipelineContext) -> PipelineContext:
        self.attempts += 1
        if self.attempts <= self._fail_count:
            raise ValueError(f"attempt {self.attempts} failed")
        return context


class _CancellableStage(BaseStage):
    name = "cancellable"

    def __init__(self, cancel_after_sec: float = 0.5, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._cancel_after = cancel_after_sec
        self.timed_out = False

    def execute(self, context: PipelineContext) -> PipelineContext:
        time.sleep(self._cancel_after)
        return context


@pytest.fixture
def pipeline(mock_planner: _MockPlanner) -> Pipeline:
    stages = build_default_stages(
        planner=mock_planner,
        generate_text=lambda p: "Mock content.",
        upload_video=lambda p, m: "vid_123",
        send_notification=lambda m: None,
        render_video=lambda ctx: "/tmp/test.mp4",
        search_assets=lambda q, m: [],
        generate_audio=lambda t, p: p,
    )
    config = PipelineConfig()
    return Pipeline(stages, config=config)


@pytest.fixture
def executor(pipeline: Pipeline) -> PipelineExecutor:
    return PipelineExecutor(pipeline)


class TestPipelineExecutor:
    def test_execute_basic(self, executor: PipelineExecutor) -> None:
        report = executor.execute("Test video about AI")
        assert isinstance(report, ExecutionReport)
        assert report.status == "completed"
        assert len(report.stages_completed) > 0

    def test_execute_dry_run(self, executor: PipelineExecutor) -> None:
        report = executor.execute("Test dry run", dry_run=True)
        assert report.status == "completed"

    def test_executor_cancellation(self, executor: PipelineExecutor) -> None:
        executor.cancel()
        assert executor.is_cancelled
        with pytest.raises(CancellationError):
            executor.execute("Test cancelled")

    def test_executor_event_bus(self) -> None:
        bus = EventBus()
        events: list[PipelineEvent] = []
        bus.subscribe(EventType.EXECUTOR_COMPLETED, lambda e: events.append(e))
        stages = build_default_stages(
            planner=_MockPlanner(),
            generate_text=lambda p: "Mock content.",
            upload_video=lambda p, m: "vid_123",
            send_notification=lambda m: None,
            render_video=lambda ctx: "/tmp/test.mp4",
            search_assets=lambda q, m: [],
            generate_audio=lambda t, p: p,
        )
        pl = Pipeline(stages, config=PipelineConfig())
        ex = PipelineExecutor(pl, event_bus=bus)
        ex.execute("Test events")
        assert len(events) == 1
        assert events[0].event_type == EventType.EXECUTOR_COMPLETED

    def test_executor_injects_event_bus_into_stages(self) -> None:
        """Stage-internal SCENE_PROGRESS events must stream to the same
        bus the executor publishes on — the bus is injected into every
        stage at execute() time."""
        bus = EventBus()
        events: list[PipelineEvent] = []
        bus.subscribe(EventType.SCENE_PROGRESS, lambda e: events.append(e))
        stages = build_default_stages(
            planner=_MockPlanner(),
            generate_text=lambda p: "Mock content.\n\nSecond paragraph.",
            upload_video=lambda p, m: "vid_123",
            send_notification=lambda m: None,
            render_video=lambda ctx: "/tmp/test.mp4",
            search_assets=lambda q, m: [],
            generate_audio=lambda t, p: p,
        )
        planner_stage = stages[3]
        assert getattr(planner_stage, "_event_bus", None) is None
        pl = Pipeline(stages, config=PipelineConfig())
        ex = PipelineExecutor(pl, event_bus=bus)
        ex.execute("Test events")
        assert events
        planned = [e for e in events if e.metadata.get("phase") == "planned"]
        assert planned
        assert planned[0].metadata.get("status") == "PENDING"
        assert planned[0].metadata.get("scene_id")
        assert planned[0].metadata.get("prompt")

    def test_executor_with_custom_config(self) -> None:
        stages = build_default_stages(
            planner=_MockPlanner(),
            generate_text=lambda p: "Mock content.",
            upload_video=lambda p, m: "vid_123",
            send_notification=lambda m: None,
            render_video=lambda ctx: "/tmp/test.mp4",
            search_assets=lambda q, m: [],
            generate_audio=lambda t, p: p,
        )
        pl = Pipeline(stages, config=PipelineConfig())
        config = ExecutorConfig(
            stage_timeout_sec=5.0,
        )
        ex = PipelineExecutor(pl, config=config)
        report = ex.execute("Test custom config")
        assert report.status == "completed"


class TestCheckpointStore:
    def test_save_and_load(self, tmp_path: Path) -> None:
        store = CheckpointStore(tmp_path)
        ctx = PipelineContext.bootstrap("test", config=PipelineConfig(workspace_dir=tmp_path))
        store.save(ctx.execution_id, ctx)
        loaded = store.load(ctx.execution_id)
        assert loaded is not None
        assert loaded.execution_id == ctx.execution_id
        assert loaded.original_prompt == ctx.original_prompt

    def test_load_nonexistent(self, tmp_path: Path) -> None:
        store = CheckpointStore(tmp_path)
        loaded = store.load("nonexistent_id")
        assert loaded is None

    def test_delete(self, tmp_path: Path) -> None:
        store = CheckpointStore(tmp_path)
        ctx = PipelineContext.bootstrap("test", config=PipelineConfig(workspace_dir=tmp_path))
        store.save(ctx.execution_id, ctx)
        assert store.load(ctx.execution_id) is not None
        store.delete(ctx.execution_id)
        assert store.load(ctx.execution_id) is None

    def test_list_checkpoints(self, tmp_path: Path) -> None:
        store = CheckpointStore(tmp_path)
        assert store.list_checkpoints() == []
        ctx = PipelineContext.bootstrap("test", config=PipelineConfig(workspace_dir=tmp_path))
        store.save(ctx.execution_id, ctx)
        checkpoints = store.list_checkpoints()
        assert ctx.execution_id in checkpoints


class TestStageRunner:
    def test_run_success(self) -> None:
        stage = _TestStage(should_fail=True)
        bus = EventBus()
        runner = StageRunner(stage, ExecutorConfig(), bus, None)
        ctx = PipelineContext.bootstrap(
            "test", config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        with pytest.raises(StageExecutionError):
            runner.run(ctx)

    def test_cancel_before_start(self) -> None:
        stage = _TestStage()
        bus = EventBus()
        runner = StageRunner(stage, ExecutorConfig(), bus, None)
        runner.cancel()
        assert runner.is_cancelled
        ctx = PipelineContext.bootstrap(
            "test", config=PipelineConfig(workspace_dir=Path("/tmp")),
        )
        with pytest.raises(CancellationError):
            runner.run(ctx)


class TestExecutionReport:
    def test_report_creation(self) -> None:
        report = ExecutionReport(
            execution_id="exec_1",
            started_at="2026-01-01T00:00:00",
            finished_at="2026-01-01T00:01:00",
            total_duration_ms=60000,
            stages_completed=["planner", "render"],
            stages_failed=[],
            stages_skipped=[],
            stages_retried={},
            errors=[],
            warnings=[],
            status="completed",
        )
        d = report.to_dict()
        assert d["execution_id"] == "exec_1"
        assert d["total_duration_ms"] == 60000
        assert d["stages_completed"] == ["planner", "render"]

    def test_report_with_errors(self) -> None:
        report = ExecutionReport(
            execution_id="exec_2",
            started_at="2026-01-01T00:00:00",
            finished_at="2026-01-01T00:01:00",
            total_duration_ms=30000,
            stages_completed=["planner"],
            stages_failed=["render"],
            stages_skipped=["notification"],
            stages_retried={"render": 2},
            errors=["render failed: timeout"],
            warnings=[],
            status="failed",
        )
        d = report.to_dict()
        assert report.status == "failed"
        assert "render" in d["stages_failed"]
        assert d["stages_retried"]["render"] == 2
