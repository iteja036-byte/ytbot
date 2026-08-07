from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.agents.planner import Planner, ProductionPlan
from app.pipeline.domain_models import (
    SceneContract,
    SceneStatus,
    scene_completed,
)
from app.providers.config import GlobalConfig
from app.providers.factory import ProviderFactory
from app.pipeline.pipeline import (
    AssetCollectionStage,
    BaseStage,
    MetadataStage,
    MovieCompilerStage,
    MusicStage,
    NotificationStage,
    Pipeline,
    PipelineConfig,
    PipelineContext,
    PipelineStage,
    PlannerStage,
    PromptOptimizerStage,
    ResearchStage,
    ScenePlannerStage,
    ScriptStage,
    SoundEffectsStage,
    StageExecutionError,
    SubtitleStage,
    ThumbnailStage,
    UploadStage,
    VideoGenerationStage,
    VoiceoverStage,
    build_default_stages,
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
from tests.conftest import make_mock_generate, sample_plan_factory


def _bootstrap(prompt: str = "test video", workspace: Path | None = None) -> PipelineContext:
    return PipelineContext.bootstrap(
        prompt, config=PipelineConfig(workspace_dir=workspace or Path("/tmp")),
    )


class TestPlannerStage:
    def test_execute(self, sample_plan: ProductionPlan) -> None:
        planner = Planner()
        planner.create_plan = lambda p: sample_plan
        stage = PlannerStage(planner=planner)
        ctx = _bootstrap()
        result = stage.execute(ctx)
        assert result.plan is not None
        assert result.plan.plan_id == sample_plan.plan_id

    def test_name(self) -> None:
        stage = PlannerStage(planner=Planner())
        assert stage.name == "planner"


class TestResearchStage:
    def test_execute_with_generate(self, sample_plan: ProductionPlan) -> None:
        stage = ResearchStage(generate_text=make_mock_generate())
        ctx = _bootstrap().with_stage_started("research")
        ctx = ctx.with_stage_completed("planner", duration_ms=0)
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            completed_stages=ctx.completed_stages,
            plan=sample_plan,
        )
        result = stage.execute(ctx)
        assert result.research is not None
        assert result.research.summary != ""

    def test_execute_without_generate(self) -> None:
        stage = ResearchStage()
        ctx = _bootstrap()
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)

    def test_execute_without_plan(self) -> None:
        stage = ResearchStage(generate_text=make_mock_generate())
        ctx = _bootstrap()
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)


class TestScriptStage:
    def test_execute(self, sample_plan: ProductionPlan) -> None:
        stage = ScriptStage(generate_text=make_mock_generate())
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
        )
        result = stage.execute(ctx)
        assert result.script is not None
        assert result.script.content != ""

    def test_execute_without_generate(self) -> None:
        stage = ScriptStage()
        ctx = _bootstrap()
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)


class TestAssetCollectionStage:
    def test_execute_with_script(self, sample_plan: ProductionPlan, sample_script_content: str) -> None:
        stage = AssetCollectionStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
            script=ScriptResult(title="Test", content=sample_script_content, estimated_duration_seconds=60),
        )
        result = stage.execute(ctx)
        assert result.asset_manifest is not None
        assert result.asset_package is not None

    def test_execute_with_search(self, sample_plan: ProductionPlan, sample_script_content: str) -> None:
        def search(query: str, max_results: int) -> list[dict[str, Any]]:
            return [
                {"type": "image", "path": "/tmp/img1.jpg", "size": 1024},
                {"type": "video", "path": "/tmp/clip1.mp4", "size": 2048},
            ]
        stage = AssetCollectionStage(search_assets=search)
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
            script=ScriptResult(title="Test", content=sample_script_content, estimated_duration_seconds=60),
        )
        result = stage.execute(ctx)
        assert result.asset_manifest is not None

    def test_execute_without_script(self) -> None:
        stage = AssetCollectionStage()
        ctx = _bootstrap()
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)


class TestVideoGenerationStage:
    def test_no_provider_factory_fails_scene_loudly(
        self, sample_plan: ProductionPlan,
    ) -> None:
        """Production must never silently fall back to a placeholder video
        when no provider is configured. The scene must be marked FAILED
        with no output_path so downstream stages can refuse to compile."""
        stage = VideoGenerationStage(ffmpeg_path="ffmpeg")
        ctx = _bootstrap()
        scenes = (
            SceneContract(scene_id="s001", job_id=ctx.execution_id, prompt="A test scene",
                          estimated_duration_seconds=3, status=SceneStatus.PENDING),
        )
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
            scenes=scenes,
        )
        result = stage.execute(ctx)
        assert all(s.status == SceneStatus.FAILED for s in result.scenes)
        assert all(s.output_path is None for s in result.scenes)

    def test_execute_without_scenes(self) -> None:
        stage = VideoGenerationStage()
        ctx = _bootstrap()
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)

    def test_execute_with_stub_provider(self, sample_plan: ProductionPlan) -> None:
        factory = ProviderFactory(
            config=GlobalConfig(video_default_provider="stub"),
            allow_test_providers=True,
        )
        stage = VideoGenerationStage(
            provider_factory=factory, ffmpeg_path="ffmpeg",
            poll_config={"initial_interval": 0.1, "max_timeout": 5.0},
        )
        ctx = _bootstrap()
        scenes = (
            SceneContract(scene_id="s001", job_id=ctx.execution_id, prompt="A test scene",
                          estimated_duration_seconds=3, status=SceneStatus.PENDING),
        )
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
            scenes=scenes,
        )
        result = stage.execute(ctx)
        assert all(s.status == SceneStatus.COMPLETE for s in result.scenes)
        assert all(s.output_path is not None for s in result.scenes)
        assert all(Path(s.output_path).exists() for s in result.scenes)

    def test_execute_provider_error_marks_scene_failed_no_fake_video(
        self, sample_plan: ProductionPlan,
    ) -> None:
        """A misconfigured provider must fail the scene — never fall back
        to a fake/placeholder video."""
        factory = ProviderFactory(config=GlobalConfig(video_default_provider="nonexistent"))
        stage = VideoGenerationStage(provider_factory=factory, ffmpeg_path="ffmpeg")
        ctx = _bootstrap()
        scenes = (
            SceneContract(scene_id="s001", job_id=ctx.execution_id, prompt="A test scene",
                          estimated_duration_seconds=3, status=SceneStatus.PENDING),
        )
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
            scenes=scenes,
        )
        result = stage.execute(ctx)
        assert all(s.status == SceneStatus.FAILED for s in result.scenes)
        assert all(s.output_path is None for s in result.scenes)
        assert result.generated_videos == ()


class TestSubtitleStage:
    def test_execute(self, sample_script_content: str) -> None:
        stage = SubtitleStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=ScriptResult(title="Test", content=sample_script_content, estimated_duration_seconds=60),
        )
        result = stage.execute(ctx)
        assert result.subtitles is not None
        assert result.subtitles.content != ""
        assert result.subtitles.word_count > 0
        assert result.subtitles.line_count > 0

    def test_srt_format(self, sample_script_content: str) -> None:
        stage = SubtitleStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=ScriptResult(title="Test", content=sample_script_content, estimated_duration_seconds=60),
        )
        result = stage.execute(ctx)
        assert "-->" in result.subtitles.content

    def test_execute_without_script(self) -> None:
        stage = SubtitleStage()
        ctx = _bootstrap()
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)


class TestThumbnailStage:
    def test_execute(self) -> None:
        stage = ThumbnailStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            video_manifest=VideoManifest(output_path="/tmp/test.mp4", duration_seconds=60),
        )
        result = stage.execute(ctx)
        assert result.thumbnail is not None
        assert result.thumbnail.output_path == "/tmp/test.jpg"

    def test_execute_without_video(self) -> None:
        stage = ThumbnailStage()
        ctx = _bootstrap()
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)


class TestMetadataStage:
    def test_execute(self, sample_plan: ProductionPlan) -> None:
        stage = MetadataStage(generate_text=make_mock_generate())
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
            script=ScriptResult(title="AI Video", content="Script content", estimated_duration_seconds=60),
        )
        result = stage.execute(ctx)
        assert result.output_metadata is not None
        assert result.output_metadata.title != ""

    def test_infer_category(self) -> None:
        stage = MetadataStage(generate_text=make_mock_generate())
        assert MetadataStage._infer_category("Gaming review") == "Gaming"
        assert MetadataStage._infer_category("Music video") == "Music"
        assert MetadataStage._infer_category("How to cook") == "Howto & Style"
        assert MetadataStage._infer_category("Tech review") == "Science & Technology"
        assert MetadataStage._infer_category("Travel vlog") == "Travel & Events"
        assert MetadataStage._infer_category("General content") == "Entertainment"
        assert MetadataStage._infer_category("Learn Python") == "Education"
        assert MetadataStage._infer_category("World news today") == "News & Politics"

    def test_execute_without_generate(self) -> None:
        stage = MetadataStage()
        ctx = _bootstrap()
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)


class TestUploadStage:
    def test_execute_with_upload(self) -> None:
        def upload(path: str, metadata: MetadataResult) -> str:
            return "vid_123"

        stage = UploadStage(upload_video=upload)
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            video_manifest=VideoManifest(output_path="/tmp/video.mp4"),
            output_metadata=MetadataResult(title="Test Video", description="A test"),
        )
        result = stage.execute(ctx)
        assert result.upload is not None
        assert result.upload.video_id == "vid_123"
        assert result.upload.status == "uploaded"

    def test_execute_without_uploader(self) -> None:
        stage = UploadStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            video_manifest=VideoManifest(output_path="/tmp/video.mp4"),
        )
        result = stage.execute(ctx)
        assert result.upload is not None
        assert result.upload.status == "pending"

    def test_execute_without_video(self) -> None:
        stage = UploadStage()
        ctx = _bootstrap()
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)


class TestNotificationStage:
    def test_execute(self) -> None:
        messages: list[str] = []

        def send(msg: str) -> None:
            messages.append(msg)

        stage = NotificationStage(send_notification=send)
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            output_metadata=MetadataResult(title="Test", description="desc"),
        )
        result = stage.execute(ctx)
        assert result.notification is not None
        assert result.notification.sent

    def test_execute_with_upload(self) -> None:
        messages: list[str] = []

        def send(msg: str) -> None:
            messages.append(msg)

        stage = NotificationStage(send_notification=send)
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            upload=UploadResult(
                video_id="vid_123",
                url="https://youtube.com/watch?v=vid_123",
                status="uploaded",
            ),
            output_metadata=MetadataResult(title="Test", description="desc"),
        )
        result = stage.execute(ctx)
        assert result.notification is not None
        assert "vid_123" in result.notification.message or "youtube" in result.notification.message


class TestVoiceoverStage:
    def test_execute(self, sample_script_content: str) -> None:
        stage = VoiceoverStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=ScriptResult(title="Test", content=sample_script_content, estimated_duration_seconds=60),
        )
        result = stage.execute(ctx)
        assert result.asset_manifest is not None

    def test_execute_with_audio_gen(self, sample_script_content: str, tmp_path: Path) -> None:
        def generate(text: str, path: str) -> str:
            Path(path).write_text("audio data")
            return path

        stage = VoiceoverStage(generate_audio=generate)
        ctx = _bootstrap(workspace=tmp_path)
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=ScriptResult(title="Test", content=sample_script_content, estimated_duration_seconds=60),
        )
        result = stage.execute(ctx)
        assert result.asset_manifest is not None

    def test_execute_without_script(self) -> None:
        stage = VoiceoverStage()
        ctx = _bootstrap()
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)


class TestTypeValidation:
    def test_research_result_validation(self) -> None:
        r = ResearchResult(topic="", summary="")
        errors = r.validate()
        assert len(errors) == 2

        r = ResearchResult(topic="AI", summary="About AI")
        errors = r.validate()
        assert errors == []

    def test_script_result_validation(self) -> None:
        s = ScriptResult(title="", content="")
        errors = s.validate()
        assert len(errors) == 2

        s = ScriptResult(title="Test", content="Content")
        errors = s.validate()
        assert errors == []

    def test_video_manifest_validation(self) -> None:
        v = VideoManifest(output_path="")
        errors = v.validate()
        assert len(errors) == 1

        v = VideoManifest(output_path="/tmp/vid.mp4")
        errors = v.validate()
        assert errors == []

    def test_metadata_validation(self) -> None:
        m = MetadataResult(title="", description="")
        errors = m.validate()
        assert len(errors) == 2

        m = MetadataResult(title="Test", description="Desc")
        errors = m.validate()
        assert errors == []


class TestScenePlannerStage:
    def test_single_scene_story(self) -> None:
        """A single-paragraph narrative produces exactly one scene."""
        script = ScriptResult(
            title="Test Video",
            content="This is a single scene about artificial intelligence.",
            estimated_duration_seconds=30,
        )
        stage = ScenePlannerStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=script,
        )
        result = stage.execute(ctx)
        assert len(result.scenes) == 1
        scene = result.scenes[0]
        assert scene.title != ""
        assert scene.narrative_goal != ""
        assert scene.visual_description != ""
        assert scene.estimated_duration_seconds >= 3
        assert scene.camera_direction != ""
        assert scene.emotional_tone != ""
        assert scene.transition_type in {"fade_in", "fade_out", "cut"}
        assert isinstance(scene.characters_present, tuple)
        assert scene.status == SceneStatus.PENDING
        assert scene.job_id == ctx.execution_id

    def test_multi_scene_blank_line_separator(self) -> None:
        """Blank-line-separated paragraphs produce multiple scenes."""
        narrative = (
            "Scene one: the introduction to our journey.\n\n"
            "Scene two: the middle of the story with rising action.\n\n"
            "Scene three: the dramatic conclusion and resolution."
        )
        script = ScriptResult(
            title="Test Video",
            content=narrative,
            estimated_duration_seconds=60,
        )
        stage = ScenePlannerStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=script,
        )
        result = stage.execute(ctx)
        assert len(result.scenes) == 3
        # Verify each scene is fully populated
        for scene in result.scenes:
            assert scene.title != ""
            assert scene.narrative_goal != ""
            assert scene.visual_description != ""
            assert scene.estimated_duration_seconds >= 3
            assert scene.camera_direction != ""
            assert scene.emotional_tone != ""
            assert scene.transition_type in {"fade_in", "fade_out", "cut"}
            assert isinstance(scene.characters_present, tuple)

    def test_multi_scene_newline_fallback(self) -> None:
        """Narrative without blank lines falls back to newline splitting."""
        narrative = (
            "First scene content.\n"
            "Second scene content.\n"
            "Third scene content."
        )
        script = ScriptResult(
            title="Test",
            content=narrative,
            estimated_duration_seconds=45,
        )
        stage = ScenePlannerStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=script,
        )
        result = stage.execute(ctx)
        assert len(result.scenes) == 3

    def test_empty_narrative_raises_error(self) -> None:
        """An empty script content raises StageExecutionError."""
        script = ScriptResult(
            title="Empty",
            content="   \n  \n  ",
            estimated_duration_seconds=30,
        )
        stage = ScenePlannerStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=script,
        )
        with pytest.raises(StageExecutionError, match="empty narrative"):
            stage.execute(ctx)

    def test_no_script_in_context_raises_error(self) -> None:
        """Missing script in context raises StageExecutionError."""
        stage = ScenePlannerStage()
        ctx = _bootstrap()
        with pytest.raises(StageExecutionError, match="requires a script"):
            stage.execute(ctx)

    def test_chronological_ordering(self) -> None:
        """Scenes preserve the original narrative order."""
        narrative = (
            "Part one: the beginning.\n\n"
            "Part two: the middle.\n\n"
            "Part three: the end."
        )
        script = ScriptResult(
            title="Order Test",
            content=narrative,
            estimated_duration_seconds=90,
        )
        stage = ScenePlannerStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=script,
        )
        result = stage.execute(ctx)
        assert len(result.scenes) == 3
        assert "beginning" in result.scenes[0].narrative_goal
        assert "middle" in result.scenes[1].narrative_goal
        assert "end" in result.scenes[2].narrative_goal

    def test_transition_types(self) -> None:
        """Single scene gets fade_in; first scene fade_in; last fade_out."""
        narrative = "A.\n\nB.\n\nC.\n\nD."
        script = ScriptResult(
            title="Transitions",
            content=narrative,
            estimated_duration_seconds=60,
        )
        stage = ScenePlannerStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=script,
        )
        result = stage.execute(ctx)
        assert len(result.scenes) == 4
        assert result.scenes[0].transition_type == "fade_in"
        assert result.scenes[1].transition_type == "cut"
        assert result.scenes[2].transition_type == "cut"
        assert result.scenes[3].transition_type == "fade_out"

    def test_deterministic_scene_ids(self) -> None:
        """Same input produces identical scene_ids (deterministic)."""
        narrative = "First paragraph.\n\nSecond paragraph."
        content = ScriptResult(
            title="Deterministic",
            content=narrative,
            estimated_duration_seconds=30,
        )
        stage = ScenePlannerStage()
        ctx1 = _bootstrap("prompt_a")
        ctx1 = PipelineContext(
            execution_id=ctx1.execution_id,
            workspace_dir=ctx1.workspace_dir,
            started_at=ctx1.started_at,
            original_prompt=ctx1.original_prompt,
            script=content,
        )
        ctx2 = _bootstrap("prompt_b")
        ctx2 = PipelineContext(
            execution_id=ctx2.execution_id,
            workspace_dir=ctx2.workspace_dir,
            started_at=ctx2.started_at,
            original_prompt=ctx2.original_prompt,
            script=content,
        )
        r1 = stage.execute(ctx1)
        r2 = stage.execute(ctx2)
        # Same script content → same scene_ids (only job_id prefix differs in first 8 chars)
        assert r1.scenes[0].scene_id[8:] == r2.scenes[0].scene_id[8:]
        assert r1.scenes[1].scene_id[8:] == r2.scenes[1].scene_id[8:]

    def test_emotional_tone_from_plan(self) -> None:
        """Emotional tone propagates from the ProductionPlan when present."""
        script = ScriptResult(
            title="Tone",
            content="A dramatic scene with emotional weight.\n\nA second scene.",
            estimated_duration_seconds=30,
        )
        plan = sample_plan_factory("test")
        stage = ScenePlannerStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=plan,
            script=script,
        )
        result = stage.execute(ctx)
        for scene in result.scenes:
            assert scene.emotional_tone == plan.emotional_tone

    def test_min_duration_config(self) -> None:
        """min_scene_duration_seconds parameter clamps short scenes."""
        script = ScriptResult(
            title="Min Duration",
            content="Short.",
            estimated_duration_seconds=1,
        )
        stage = ScenePlannerStage(min_scene_duration_seconds=5)
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=script,
        )
        result = stage.execute(ctx)
        assert result.scenes[0].estimated_duration_seconds >= 5


class TestPromptOptimizerStage:
    def test_execute_defaults(self, sample_plan: ProductionPlan) -> None:
        stage = PromptOptimizerStage()
        ctx = _bootstrap()
        scenes = (
            SceneContract(scene_id="s001", job_id=ctx.execution_id, prompt="A wide landscape shot of mountains",
                          visual_prompt="Wide landscape shot of mountains", estimated_duration_seconds=5,
                          status=SceneStatus.PENDING),
        )
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
            scenes=scenes,
        )
        result = stage.execute(ctx)
        assert "Wide angle shot" in result.scenes[0].optimized_prompt

    def test_execute_without_scenes(self) -> None:
        stage = PromptOptimizerStage()
        ctx = _bootstrap()
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)


class TestMusicStage:
    def test_execute_silent_fallback(self, sample_plan: ProductionPlan) -> None:
        stage = MusicStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
        )
        result = stage.execute(ctx)
        assert result.asset_manifest is not None
        assert result.asset_manifest.background_music_path is not None


class TestSoundEffectsStage:
    def test_execute_no_scenes(self, sample_plan: ProductionPlan) -> None:
        stage = SoundEffectsStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
        )
        result = stage.execute(ctx)
        assert result.asset_manifest is not None


class TestMovieCompilerStage:
    def test_execute_without_scene_videos(self, sample_plan: ProductionPlan) -> None:
        """MovieCompiler must FAIL (not fabricate a stub) when the only
        referenced scene video does not actually exist on disk."""
        stage = MovieCompilerStage(ffmpeg_path="ffmpeg")
        ctx = _bootstrap()
        scenes = (
            SceneContract(scene_id="s001", job_id=ctx.execution_id, prompt="Test scene",
                          estimated_duration_seconds=3, status=SceneStatus.COMPLETE,
                          output_path="/tmp/nonexistent_scene_001.mp4"),
        )
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
            scenes=scenes,
        )
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)

    def test_execute_with_all_scenes_failed_raises(self, sample_plan: ProductionPlan) -> None:
        """MovieCompiler must not fabricate a fake video when no scene compiled."""
        stage = MovieCompilerStage(ffmpeg_path="ffmpeg")
        ctx = _bootstrap()
        scenes = (
            SceneContract(scene_id="s001", job_id=ctx.execution_id, prompt="Test scene",
                          estimated_duration_seconds=3, status=SceneStatus.FAILED),
        )
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
            scenes=scenes,
        )
        with pytest.raises(StageExecutionError):
            stage.execute(ctx)

    def test_compile_with_audio_produces_playable_output(
        self, sample_plan: ProductionPlan, tmp_path: Path,
    ) -> None:
        import subprocess

        from app.pipeline.pipeline import write_silent_mp3

        scene_path = tmp_path / "scene_000.mp4"
        subprocess.run(
            ["ffmpeg", "-y",
             "-f", "lavfi", "-i", "color=c=teal:s=640x360:d=2",
             "-c:v", "libx264", "-preset", "ultrafast",
             "-pix_fmt", "yuv420p", str(scene_path)],
            capture_output=True, text=True, timeout=30,
            check=True,
        )
        voiceover_path = write_silent_mp3(tmp_path / "voice.mp3")

        stage = MovieCompilerStage(ffmpeg_path="ffmpeg")
        ctx = _bootstrap()
        scenes = (
            SceneContract(scene_id="s001", job_id=ctx.execution_id, prompt="Test scene",
                          estimated_duration_seconds=3, status=SceneStatus.COMPLETE,
                          output_path=str(scene_path)),
        )
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            plan=sample_plan,
            scenes=scenes,
            asset_manifest=AssetManifest(voiceover_path=voiceover_path),
        )
        result = stage.execute(ctx)
        assert result.video_manifest is not None
        output = Path(result.video_manifest.output_path)
        assert output.exists()
        assert output.stat().st_size > 0

    def test_scene_ids_unique_within_job(self) -> None:
        """Every scene_id in a job is distinct."""
        narrative = "A.\n\nB.\n\nC."
        script = ScriptResult(
            title="Unique IDs",
            content=narrative,
            estimated_duration_seconds=30,
        )
        stage = ScenePlannerStage()
        ctx = _bootstrap()
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=script,
        )
        result = stage.execute(ctx)
        ids = [s.scene_id for s in result.scenes]
        assert len(ids) == len(set(ids)), "scene_ids must be unique"


def _render_small_mp4(tmp_path: Path, name: str, source: str) -> Path:
    import subprocess
    out = tmp_path / name
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", source,
         "-c:v", "libx264", "-preset", "ultrafast",
         "-pix_fmt", "yuv420p", str(out)],
        capture_output=True, text=True, timeout=30, check=True,
    )
    return out


class TestVerifyGeneratedVideo:
    def test_moving_video_passes(self, tmp_path: Path) -> None:
        from app.pipeline.pipeline import verify_generated_video
        video = _render_small_mp4(tmp_path, "moving.mp4", "testsrc2=s=320x180:d=1:r=8")
        result = verify_generated_video(video)
        assert result["width"] == 320
        assert result["height"] == 180
        assert result["duration"] > 0
        assert result["file_size_bytes"] > 0

    def test_solid_color_video_rejected(self, tmp_path: Path) -> None:
        from app.pipeline.pipeline import verify_generated_video
        video = _render_small_mp4(tmp_path, "solid.mp4", "color=c=blue:s=320x180:d=1")
        with pytest.raises(ValueError, match="solid color"):
            verify_generated_video(video)

    def test_missing_file_rejected(self) -> None:
        from app.pipeline.pipeline import verify_generated_video
        with pytest.raises(ValueError, match="missing"):
            verify_generated_video("/tmp/does_not_exist_ytbot.mp4")

    def test_empty_file_rejected(self, tmp_path: Path) -> None:
        from app.pipeline.pipeline import verify_generated_video
        empty = tmp_path / "empty.mp4"
        empty.write_bytes(b"")
        with pytest.raises(ValueError, match="empty"):
            verify_generated_video(empty)

    def test_strict_match_passes(self, tmp_path: Path) -> None:
        from app.pipeline.pipeline import verify_generated_video
        video = _render_small_mp4(tmp_path, "moving.mp4", "testsrc2=s=320x180:d=1:r=8")
        result = verify_generated_video(
            video,
            expected_fps=8,
            expected_duration_seconds=1,
            expected_resolution=(320, 180),
            expected_codec="h264",
        )
        assert result["fps"] == 8.0
        assert result["codec"] == "h264"
        assert "audio_codec" in result

    def test_strict_fps_mismatch_rejected(self, tmp_path: Path) -> None:
        from app.pipeline.pipeline import verify_generated_video
        video = _render_small_mp4(tmp_path, "moving.mp4", "testsrc2=s=320x180:d=1:r=8")
        with pytest.raises(ValueError, match="fps mismatch"):
            verify_generated_video(video, expected_fps=30)

    def test_strict_duration_mismatch_rejected(self, tmp_path: Path) -> None:
        from app.pipeline.pipeline import verify_generated_video
        video = _render_small_mp4(tmp_path, "moving.mp4", "testsrc2=s=320x180:d=1:r=8")
        with pytest.raises(ValueError, match="duration mismatch"):
            verify_generated_video(video, expected_duration_seconds=5)

    def test_strict_resolution_mismatch_rejected(self, tmp_path: Path) -> None:
        from app.pipeline.pipeline import verify_generated_video
        video = _render_small_mp4(tmp_path, "moving.mp4", "testsrc2=s=320x180:d=1:r=8")
        with pytest.raises(ValueError, match="resolution mismatch"):
            verify_generated_video(video, expected_resolution=(640, 360))

    def test_strict_codec_mismatch_rejected(self, tmp_path: Path) -> None:
        from app.pipeline.pipeline import verify_generated_video
        video = _render_small_mp4(tmp_path, "moving.mp4", "testsrc2=s=320x180:d=1:r=8")
        with pytest.raises(ValueError, match="codec mismatch"):
            verify_generated_video(video, expected_codec="vp9")

    def test_require_audio_rejects_silent_video(self, tmp_path: Path) -> None:
        from app.pipeline.pipeline import verify_generated_video
        video = _render_small_mp4(tmp_path, "moving.mp4", "testsrc2=s=320x180:d=1:r=8")
        with pytest.raises(ValueError, match="no audio stream"):
            verify_generated_video(video, require_audio=True)

    def test_audio_stream_detected_and_validated(self, tmp_path: Path) -> None:
        from app.pipeline.pipeline import verify_generated_video
        video = _render_with_audio(tmp_path, "with_audio.mp4")
        result = verify_generated_video(video, require_audio=True)
        assert result["audio_codec"] is not None

    def test_real_generation_verifier_component(self, tmp_path: Path) -> None:
        from app.pipeline.pipeline import RealGenerationVerifier
        video = _render_small_mp4(tmp_path, "moving.mp4", "testsrc2=s=320x180:d=1:r=8")
        report = RealGenerationVerifier().verify(
            video,
            expected_fps=8,
            expected_duration_seconds=1,
            expected_resolution=(320, 180),
        )
        assert report["width"] == 320
        assert report["codec"] == "h264"


def _render_with_audio(tmp_path: Path, name: str) -> Path:
    import subprocess
    out = tmp_path / name
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", "testsrc2=s=320x180:d=1:r=8",
         "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
         "-shortest",
         "-c:v", "libx264", "-preset", "ultrafast",
         "-c:a", "aac",
         "-pix_fmt", "yuv420p", str(out)],
        capture_output=True, text=True, timeout=30, check=True,
    )
    return out
