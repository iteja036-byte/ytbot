from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.pipeline.domain_models import (
    GeneratedVideo,
    SceneContract,
    SceneStatus,
    VideoPhase,
)
from app.pipeline.event_bus import EventBus, EventType, PipelineEvent
from app.pipeline.pipeline import (
    PipelineConfig,
    PipelineContext,
    VideoGenerationStage,
)
from app.providers.wan_comfyui_provider import WanComfyUIProvider

_VIDEO_BYTES = b"mock mp4 content"
_PROMPT_ID = "int-001"


class _TestFactory:
    """Minimal provider factory injection for the stage."""

    def __init__(self, provider: Any, name: str = "wan") -> None:
        self._provider = provider
        self._video_registry = {"default": name}

    def create_video(self) -> Any:
        return self._provider


class _RecordingBus(EventBus):
    """EventBus that stores every published event for assertions."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[PipelineEvent] = []
        self.subscribe(None, self.events.append)


def _happy_path_transport() -> httpx.AsyncClient:
    history_calls = {"n": 0}
    completed_record = {
        _PROMPT_ID: {
            "outputs": {
                "8": {
                    "class_type": "VideoCombine",
                    "images": [
                        {"filename": "result.mp4", "subfolder": "", "type": "output"},
                    ],
                },
            },
            "status": {"completed": True},
        },
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "POST" and url.endswith("/prompt"):
            return httpx.Response(200, json={"prompt_id": _PROMPT_ID})
        if request.method == "GET" and f"/history/{_PROMPT_ID}" in url:
            history_calls["n"] += 1
            if history_calls["n"] >= 3:
                return httpx.Response(200, json=completed_record)
            return httpx.Response(200, json={})
        if request.method == "GET" and "/queue" in url:
            if history_calls["n"] >= 2:
                return httpx.Response(
                    200, json={"queue_running": [{"prompt_id": _PROMPT_ID}], "queue_pending": []},
                )
            return httpx.Response(
                200, json={"queue_running": [], "queue_pending": [{"prompt_id": _PROMPT_ID}]},
            )
        if request.method == "GET" and "/view" in url:
            return httpx.Response(200, content=_VIDEO_BYTES)
        if request.method == "GET" and url.endswith("/system_stats"):
            return httpx.Response(200, json={"system": {}})
        return httpx.Response(404, json={"error": f"no route for {request.method} {url}"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _poll_config(short: bool = False) -> dict[str, float]:
    if short:
        return {
            "initial_interval": 0.01,
            "max_timeout": 0.2,
            "backoff_factor": 1.5,
            "max_interval": 0.05,
            "jitter": 0.0,
        }
    return {
        "initial_interval": 0.01,
        "max_timeout": 5.0,
        "backoff_factor": 1.5,
        "max_interval": 0.05,
        "jitter": 0.0,
    }


def _bootstrap_context(workspace: Path) -> PipelineContext:
    ctx = PipelineContext.bootstrap(
        "test prompt",
        config=PipelineConfig(workspace_dir=workspace),
    )
    scenes = (
        SceneContract(
            scene_id="scene-001",
            job_id=ctx.execution_id,
            prompt="A cinematic sunrise over mountains",
            negative_prompt="blurry",
            estimated_duration_seconds=4,
            status=SceneStatus.PENDING,
        ),
    )
    return PipelineContext(
        execution_id=ctx.execution_id,
        workspace_dir=ctx.workspace_dir,
        started_at=ctx.started_at,
        original_prompt=ctx.original_prompt,
        updated_at=ctx.updated_at,
        scenes=scenes,
    )


def _progress_phases(bus: _RecordingBus) -> list[str]:
    return [
        e.metadata.get("phase", "")
        for e in bus.events
        if e.event_type == EventType.SCENE_PROGRESS
    ]


class TestEndToEndWanGeneration:
    def test_full_happy_path_generates_and_attaches_video(self) -> None:
        output_dir = Path(tempfile.mkdtemp())
        client = _happy_path_transport()
        provider = WanComfyUIProvider(client=client)
        stage = VideoGenerationStage(
            provider_factory=_TestFactory(provider),
            event_bus=_RecordingBus(),
            output_dir=str(output_dir),
            poll_config=_poll_config(),
        )
        result = stage.execute(_bootstrap_context(output_dir))

        assert result.scenes[0].status == SceneStatus.COMPLETE
        output_path = result.scenes[0].output_path
        assert output_path is not None
        assert Path(output_path).is_absolute()
        assert Path(output_path).parent == output_dir
        assert Path(output_path).read_bytes() == _VIDEO_BYTES

        assert len(result.generated_videos) == 1
        video: GeneratedVideo = result.generated_videos[0]
        assert video.scene_id == "scene-001"
        assert video.provider == "wan_comfyui"
        assert video.provider_job_id == _PROMPT_ID
        assert video.format == "mp4"
        assert video.file_size_bytes == len(_VIDEO_BYTES)
        assert video.output_path == output_path

    def test_happy_path_emits_full_phase_sequence(self) -> None:
        output_dir = Path(tempfile.mkdtemp())
        client = _happy_path_transport()
        provider = WanComfyUIProvider(client=client)
        bus = _RecordingBus()
        stage = VideoGenerationStage(
            provider_factory=_TestFactory(provider),
            event_bus=bus,
            output_dir=str(output_dir),
            poll_config=_poll_config(),
        )
        stage.execute(_bootstrap_context(output_dir))

        phases = _progress_phases(bus)
        assert VideoPhase.WORKFLOW_CREATION.value in phases
        assert VideoPhase.UPLOAD.value in phases
        assert VideoPhase.QUEUED.value in phases
        assert VideoPhase.PROCESSING.value in phases
        assert VideoPhase.DOWNLOADING.value in phases
        assert VideoPhase.COMPLETE.value in phases

        wf_indexes = [
            i for i, p in enumerate(phases) if p == VideoPhase.WORKFLOW_CREATION.value
        ]
        assert wf_indexes
        assert wf_indexes[0] < phases.index(VideoPhase.UPLOAD.value)
        assert phases.index(VideoPhase.UPLOAD.value) < phases.index(VideoPhase.QUEUED.value)
        assert phases.index(VideoPhase.QUEUED.value) < phases.index(VideoPhase.PROCESSING.value)
        assert phases.index(VideoPhase.PROCESSING.value) < phases.index(VideoPhase.DOWNLOADING.value)
        assert phases.index(VideoPhase.DOWNLOADING.value) < phases.index(VideoPhase.COMPLETE.value)

        complete_events = [
            e for e in bus.events
            if e.event_type == EventType.SCENE_PROGRESS
            and e.metadata.get("phase") == VideoPhase.COMPLETE.value
        ]
        assert complete_events
        assert complete_events[0].metadata.get("job_id") == _PROMPT_ID
        assert complete_events[0].metadata.get("scene_id") == "scene-001"

    def test_rate_limit_failure_marks_scene_failed_no_crash(self) -> None:
        output_dir = Path(tempfile.mkdtemp())

        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                429, json={"error": "rate_limit_exceeded"},
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = WanComfyUIProvider(client=client)
        bus = _RecordingBus()
        stage = VideoGenerationStage(
            provider_factory=_TestFactory(provider),
            event_bus=bus,
            output_dir=str(output_dir),
            poll_config=_poll_config(),
        )
        result = stage.execute(_bootstrap_context(output_dir))

        assert result.scenes[0].status == SceneStatus.FAILED
        assert result.generated_videos == ()
        assert result.scenes[0].output_path is None

        failed_events = [
            e for e in bus.events
            if e.event_type == EventType.SCENE_PROGRESS
            and e.metadata.get("phase") == VideoPhase.FAILED.value
        ]
        assert failed_events
        meta = failed_events[0].metadata
        assert meta["error_type"] == "ProviderRateLimitError"
        assert meta["retryable"] is True
        assert meta["retry_attempt_count"] == 0

    def test_content_moderation_failure_is_non_retryable(self) -> None:
        output_dir = Path(tempfile.mkdtemp())

        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                400,
                json={"error": {"message": "prompt violates content policy", "type": "moderation"}},
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = WanComfyUIProvider(client=client)
        bus = _RecordingBus()
        stage = VideoGenerationStage(
            provider_factory=_TestFactory(provider),
            event_bus=bus,
            output_dir=str(output_dir),
            poll_config=_poll_config(),
        )
        result = stage.execute(_bootstrap_context(output_dir))

        assert result.scenes[0].status == SceneStatus.FAILED
        failed_events = [
            e for e in bus.events
            if e.event_type == EventType.SCENE_PROGRESS
            and e.metadata.get("phase") == VideoPhase.FAILED.value
        ]
        assert failed_events
        meta = failed_events[0].metadata
        assert meta["error_type"] == "ProviderContentModeratedError"
        assert meta["retryable"] is False

    def test_job_timeout_marks_scene_failed(self) -> None:
        output_dir = Path(tempfile.mkdtemp())

        async def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if request.method == "GET" and f"/history/{_PROMPT_ID}" in url:
                return httpx.Response(200, json={})
            if request.method == "GET" and "/queue" in url:
                return httpx.Response(
                    200, json={"queue_running": [], "queue_pending": [{"prompt_id": _PROMPT_ID}]},
                )
            if request.method == "POST" and url.endswith("/prompt"):
                return httpx.Response(200, json={"prompt_id": _PROMPT_ID})
            return httpx.Response(404, json={"error": f"no route for {request.method} {url}"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = WanComfyUIProvider(client=client)
        bus = _RecordingBus()
        stage = VideoGenerationStage(
            provider_factory=_TestFactory(provider),
            event_bus=bus,
            output_dir=str(output_dir),
            poll_config=_poll_config(short=True),
        )
        result = stage.execute(_bootstrap_context(output_dir))

        assert result.scenes[0].status == SceneStatus.FAILED
        failed_events = [
            e for e in bus.events
            if e.event_type == EventType.SCENE_PROGRESS
            and e.metadata.get("phase") == VideoPhase.FAILED.value
        ]
        assert failed_events
        assert failed_events[0].metadata["error_type"] == "ProviderJobTimeoutError"
        assert failed_events[0].metadata["retryable"] is True


class TestHealthCheck:
    @pytest.mark.anyio
    async def test_healthy_when_system_stats_ok(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"system": {"comfyui_version": "0.3"}})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = WanComfyUIProvider(client=client)
        result = await provider.health_check()
        assert result.healthy is True
        assert result.error is None
        assert result.latency_ms is not None

    @pytest.mark.anyio
    async def test_unhealthy_when_server_unreachable(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = WanComfyUIProvider(client=client)
        result = await provider.health_check()
        assert result.healthy is False
        assert result.error is not None
