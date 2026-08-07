from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.providers.exceptions import (
    ProviderContentModeratedError,
    ProviderGenerationError,
    ProviderInvalidRequestError,
    ProviderRateLimitError,
    VideoProviderError,
)
from app.providers.models import (
    VideoGenerationRequest,
    VideoJobState,
)
from app.providers.wan_comfyui_provider import WanComfyUIProvider


# ── Helper: build a mock transport ─────────────────────────────────────


def _mock_transport(
    routes: dict[tuple[str, str], dict[str, Any] | httpx.Response],
) -> httpx.AsyncClient:
    """Create an ``AsyncClient`` whose transport matches URL suffixes.

    ``routes`` maps ``(method, url_suffix)`` to either a response dict
    (will be JSON-serialised) or a raw ``httpx.Response``.
    """
    async def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        for (method, suffix), response_data in routes.items():
            if request.method == method and suffix in url_str:
                if isinstance(response_data, httpx.Response):
                    return response_data
                return httpx.Response(200, json=response_data)
        return httpx.Response(404, json={"error": f"no route for {request.method} {url_str}"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ── Fixtures ────────────────────────────────────────────────────────────


@pytest.fixture
def provider() -> WanComfyUIProvider:
    return WanComfyUIProvider()


@pytest.fixture
def sample_request() -> VideoGenerationRequest:
    return VideoGenerationRequest(
        scene_id="scene-001",
        prompt="A cinematic sunrise over mountains",
        negative_prompt="blurry, low quality",
        duration_seconds=5,
        width=1280,
        height=720,
        fps=24,
        seed=42,
        inference_steps=25,
        guidance_scale=5.5,
        model="Wan2.1-T2V-14B_fp16.safetensors",
    )


# ── Test: generate_scene / submission ───────────────────────────────────


class TestGenerateScene:
    @pytest.mark.anyio
    async def test_submits_workflow_and_returns_handle(self, sample_request: VideoGenerationRequest) -> None:
        client = _mock_transport({
            ("POST", "/prompt"): {"prompt_id": "abc-123"},
        })
        provider = WanComfyUIProvider(client=client)
        handle = await provider.generate_scene(sample_request)
        assert handle.provider == "wan_comfyui"
        assert handle.job_id == "abc-123"
        assert handle.scene_id == "scene-001"

    @pytest.mark.anyio
    async def test_injects_workflow_parameters(self, sample_request: VideoGenerationRequest) -> None:
        posted: list[dict[str, Any]] = []

        async def capture_handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            posted.append(body)
            return httpx.Response(200, json={"prompt_id": "p1"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(capture_handler))
        provider = WanComfyUIProvider(client=client)
        await provider.generate_scene(sample_request)

        assert len(posted) == 1
        wf = posted[0]["prompt"]
        # Check injected values
        assert wf["1"]["inputs"]["ckpt_name"] == "Wan2.1-T2V-14B_fp16.safetensors"
        assert wf["3"]["inputs"]["text"] == "A cinematic sunrise over mountains"
        assert wf["4"]["inputs"]["text"] == "blurry, low quality"
        assert wf["5"]["inputs"]["width"] == 1280
        assert wf["5"]["inputs"]["height"] == 720
        assert wf["5"]["inputs"]["length"] == 120  # 5s * 24fps
        assert wf["6"]["inputs"]["seed"] == 42
        assert wf["6"]["inputs"]["steps"] == 25
        assert wf["6"]["inputs"]["cfg"] == 5.5
        assert wf["8"]["inputs"]["frame_rate"] == 24

    @pytest.mark.anyio
    async def test_raises_invalid_request_on_400(self, sample_request: VideoGenerationRequest) -> None:
        client = _mock_transport({
            ("POST", "/prompt"): httpx.Response(400, json={
                "error": {"message": "Invalid node connection", "type": "invalid_connection"},
            }),
        })
        provider = WanComfyUIProvider(client=client)
        with pytest.raises(ProviderInvalidRequestError, match="(?i)invalid node connection"):
            await provider.generate_scene(sample_request)

    @pytest.mark.anyio
    async def test_raises_rate_limit_on_429(self, sample_request: VideoGenerationRequest) -> None:
        client = _mock_transport({
            ("POST", "/prompt"): httpx.Response(429, json={
                "error": "Too many requests",
            }),
        })
        provider = WanComfyUIProvider(client=client)
        with pytest.raises(ProviderRateLimitError, match="rate limit"):
            await provider.generate_scene(sample_request)

    @pytest.mark.anyio
    async def test_raises_content_moderated(self, sample_request: VideoGenerationRequest) -> None:
        client = _mock_transport({
            ("POST", "/prompt"): httpx.Response(400, json={
                "error": {"message": "Prompt rejected by safety filter", "type": "moderation"},
            }),
        })
        provider = WanComfyUIProvider(client=client)
        with pytest.raises(ProviderContentModeratedError, match="(?i)content moderation"):
            await provider.generate_scene(sample_request)

    @pytest.mark.anyio
    async def test_raises_generation_error_on_500(self, sample_request: VideoGenerationRequest) -> None:
        client = _mock_transport({
            ("POST", "/prompt"): httpx.Response(500, json={
                "error": "Internal server error",
            }),
        })
        provider = WanComfyUIProvider(client=client)
        with pytest.raises(ProviderGenerationError, match="(?i)server error"):
            await provider.generate_scene(sample_request)

    @pytest.mark.anyio
    async def test_raises_video_provider_on_connection_error(self, sample_request: VideoGenerationRequest) -> None:
        async def fail_handler(request: httpx.Request) -> httpx.Response:
            msg = "Connection refused"
            raise httpx.ConnectError(msg)

        client = httpx.AsyncClient(transport=httpx.MockTransport(fail_handler))
        provider = WanComfyUIProvider(client=client)
        with pytest.raises(VideoProviderError, match="ComfyUI connection error"):
            await provider.generate_scene(sample_request)

    @pytest.mark.anyio
    async def test_generated_workflow_has_no_placeholders(self, sample_request: VideoGenerationRequest) -> None:
        posted: list[dict[str, Any]] = []

        async def capture_handler(request: httpx.Request) -> httpx.Response:
            posted.append(json.loads(request.content))
            return httpx.Response(200, json={"prompt_id": "p1"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(capture_handler))
        provider = WanComfyUIProvider(client=client)
        await provider.generate_scene(sample_request)

        assert len(posted) == 1
        assert "{{" not in json.dumps(posted[0])
        assert "lora" not in posted[0]["prompt"]
        assert posted[0]["prompt"]["6"]["inputs"]["model"] == ["1", 0]

    @pytest.mark.anyio
    async def test_accepts_custom_workflow_builder(self, sample_request: VideoGenerationRequest) -> None:
        from app.providers.wan_workflow_builder import WanWorkflowBuilder
        from app.providers.workflow import WorkflowBuilder

        template = {
            "name": "custom",
            "placeholders": {"prompt": {"type": "string", "default": ""}},
            "graph": {
                "n": {
                    "class_type": "CustomSampler",
                    "inputs": {"text": "{{prompt}}"},
                },
            },
        }
        builder = WanWorkflowBuilder(WorkflowBuilder.from_dict(template))
        posted: list[dict[str, Any]] = []

        async def capture_handler(request: httpx.Request) -> httpx.Response:
            posted.append(json.loads(request.content))
            return httpx.Response(200, json={"prompt_id": "p2"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(capture_handler))
        provider = WanComfyUIProvider(client=client, workflow_builder=builder)
        handle = await provider.generate_scene(sample_request)

        assert handle.job_id == "p2"
        wf = posted[0]["prompt"]
        assert wf["n"]["inputs"]["text"] == "A cinematic sunrise over mountains"

    @pytest.mark.anyio
    async def test_builder_from_config_extra_path(self, sample_request: VideoGenerationRequest) -> None:
        import tempfile
        from pathlib import Path

        from app.providers.config import VideoProviderConfig

        template = {
            "name": "custom_file",
            "placeholders": {"prompt": {"type": "string", "default": ""}},
            "graph": {
                "n": {
                    "class_type": "CustomSampler",
                    "inputs": {"text": "{{prompt}}"},
                },
            },
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "custom.json"
            template_path.write_text(json.dumps(template), encoding="utf-8")

            config = VideoProviderConfig(extra={"workflow_template_path": str(template_path)})
            posted: list[dict[str, Any]] = []

            async def capture_handler(request: httpx.Request) -> httpx.Response:
                posted.append(json.loads(request.content))
                return httpx.Response(200, json={"prompt_id": "p3"})

            client = httpx.AsyncClient(transport=httpx.MockTransport(capture_handler))
            provider = WanComfyUIProvider(config=config, client=client)
            handle = await provider.generate_scene(sample_request)

        assert handle.job_id == "p3"
        wf = posted[0]["prompt"]
        assert wf["n"]["inputs"]["text"] == "A cinematic sunrise over mountains"


# ── Test: check_status / polling ────────────────────────────────────────


class TestCheckStatus:
    PROMPT_ID = "poll-001"

    @pytest.fixture
    def handle(self) -> Any:
        from app.providers.models import VideoJobHandle
        return VideoJobHandle(provider="wan_comfyui", job_id=self.PROMPT_ID, scene_id="s1")

    @pytest.mark.anyio
    async def test_queued_when_in_pending_queue(self, handle: Any) -> None:
        client = _mock_transport({
            ("GET", f"/history/{self.PROMPT_ID}"): {},
            ("GET", "/queue"): {
                "queue_running": [],
                "queue_pending": [{"prompt_id": self.PROMPT_ID, "inputs": {}}],
            },
        })
        provider = WanComfyUIProvider(client=client)
        status = await provider.check_status(handle)
        assert status.status == VideoJobState.QUEUED
        assert status.progress == 0.0

    @pytest.mark.anyio
    async def test_processing_when_in_running_queue(self, handle: Any) -> None:
        client = _mock_transport({
            ("GET", f"/history/{self.PROMPT_ID}"): {},
            ("GET", "/queue"): {
                "queue_running": [{"prompt_id": self.PROMPT_ID}],
                "queue_pending": [],
            },
        })
        provider = WanComfyUIProvider(client=client)
        status = await provider.check_status(handle)
        assert status.status == VideoJobState.PROCESSING
        assert status.progress == 0.5

    @pytest.mark.anyio
    async def test_complete_when_in_history(self, handle: Any) -> None:
        client = _mock_transport({
            ("GET", f"/history/{self.PROMPT_ID}"): {
                self.PROMPT_ID: {
                    "outputs": {
                        "8": {
                            "class_type": "VideoCombine",
                            "images": [{"filename": "out.mp4", "subfolder": "", "type": "output"}],
                        },
                    },
                    "status": {"completed": True},
                },
            },
        })
        provider = WanComfyUIProvider(client=client)
        status = await provider.check_status(handle)
        assert status.status == VideoJobState.COMPLETE
        assert status.progress == 1.0
        assert status.result is not None
        assert status.result.scene_id == "s1"
        assert status.result.metadata.get("comfyui_prompt_id") == self.PROMPT_ID

    @pytest.mark.anyio
    async def test_failed_when_history_has_error(self, handle: Any) -> None:
        client = _mock_transport({
            ("GET", f"/history/{self.PROMPT_ID}"): {
                self.PROMPT_ID: {
                    "outputs": {},
                    "status": {"completed": False, "error_message": "CUDA OOM"},
                },
            },
        })
        provider = WanComfyUIProvider(client=client)
        status = await provider.check_status(handle)
        assert status.status == VideoJobState.FAILED
        assert "CUDA OOM" in (status.error or "")


# ── Test: download_result ────────────────────────────────────────────────


class TestDownloadResult:
    PROMPT_ID = "dl-001"

    @pytest.fixture
    def handle(self) -> Any:
        from app.providers.models import VideoJobHandle
        return VideoJobHandle(provider="wan_comfyui", job_id=self.PROMPT_ID, scene_id="s1")

    @pytest.mark.anyio
    async def test_downloads_via_view_endpoint(self, handle: Any) -> None:
        tmpdir = tempfile.mkdtemp()
        video_content = b"mock mp4 content"

        client = _mock_transport({
            ("GET", f"/history/{self.PROMPT_ID}"): {
                self.PROMPT_ID: {
                    "outputs": {
                        "8": {
                            "class_type": "VideoCombine",
                            "images": [{"filename": "result.mp4", "subfolder": "", "type": "output"}],
                        },
                    },
                    "status": {"completed": True},
                },
            },
            ("GET", "/view"): httpx.Response(200, content=video_content),
        })
        provider = WanComfyUIProvider(client=client)
        path = await provider.download_result(handle, destination=tmpdir)
        assert path.endswith("result.mp4")
        with open(path, "rb") as f:
            assert f.read() == video_content

    @pytest.mark.anyio
    async def test_raises_when_no_output_in_history(self, handle: Any) -> None:
        client = _mock_transport({
            ("GET", f"/history/{self.PROMPT_ID}"): {
                self.PROMPT_ID: {
                    "outputs": {},
                    "status": {"completed": True},
                },
            },
        })
        provider = WanComfyUIProvider(client=client)
        with pytest.raises(ProviderGenerationError, match="no video output"):
            await provider.download_result(handle)

    @pytest.mark.anyio
    async def test_raises_when_job_not_in_history(self, handle: Any) -> None:
        client = _mock_transport({
            ("GET", f"/history/{self.PROMPT_ID}"): {},
        })
        provider = WanComfyUIProvider(client=client)
        with pytest.raises(ProviderGenerationError, match="not found"):
            await provider.download_result(handle)


# ── Test: subscribe_progress (end-to-end via default impl) ──────────────


class TestSubscribeProgress:
    PROMPT_ID = "sub-001"

    @pytest.fixture
    def handle(self) -> Any:
        from app.providers.models import VideoJobHandle
        return VideoJobHandle(provider="wan_comfyui", job_id=self.PROMPT_ID, scene_id="s1")

    @pytest.mark.anyio
    async def test_yields_queued_then_complete(self, handle: Any) -> None:
        phase: list[int] = [0]  # 0=QUEUED, 1=PROCESSING, 2=COMPLETE

        async def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if "/history/" in url:
                if phase[0] >= 2:
                    return httpx.Response(200, json={
                        handle.job_id: {
                            "outputs": {
                                "8": {
                                    "class_type": "VideoCombine",
                                    "images": [{"filename": "out.mp4", "subfolder": "", "type": "output"}],
                                },
                            },
                            "status": {"completed": True},
                        },
                    })
                return httpx.Response(200, json={})
            if "/queue" in url:
                if phase[0] == 0:
                    phase[0] = 1
                    return httpx.Response(200, json={
                        "queue_running": [],
                        "queue_pending": [{"prompt_id": handle.job_id}],
                    })
                if phase[0] == 1:
                    phase[0] = 2
                    return httpx.Response(200, json={
                        "queue_running": [{"prompt_id": handle.job_id}],
                        "queue_pending": [],
                    })
                return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
            return httpx.Response(404)

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = WanComfyUIProvider(client=client)

        transitions: list[str] = []
        async for status in provider.subscribe_progress(
            handle,
            initial_interval=0.01,
            max_timeout=5.0,
            backoff_factor=1.0,
            max_interval=0.1,
            jitter=0.0,
        ):
            transitions.append(status.status.value)
            if status.status == VideoJobState.COMPLETE:
                break

        assert "QUEUED" in transitions
        assert "PROCESSING" in transitions
        assert "COMPLETE" in transitions

    @pytest.mark.anyio
    async def test_yields_failed(self, handle: Any) -> None:
        async def fail_handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if "/history/" in url:
                return httpx.Response(200, json={
                    handle.job_id: {
                        "outputs": {},
                        "status": {"completed": False, "error_message": "CUDA error"},
                    },
                })
            if "/queue" in url:
                return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
            return httpx.Response(404)

        client = httpx.AsyncClient(transport=httpx.MockTransport(fail_handler))
        provider = WanComfyUIProvider(client=client)

        transitions: list[str] = []
        with pytest.raises(ProviderGenerationError, match="CUDA error"):
            async for status in provider.subscribe_progress(
                handle,
                initial_interval=0.01,
                max_timeout=5.0,
                backoff_factor=1.0,
                max_interval=0.1,
                jitter=0.0,
            ):
                transitions.append(status.status.value)

        assert "FAILED" in transitions


# ── Test: cancel_generation ─────────────────────────────────────────────


class TestCancelGeneration:
    @pytest.mark.anyio
    async def test_sends_interrupt(self) -> None:
        interrupted: list[dict[str, Any]] = []

        async def interrupt_handler(request: httpx.Request) -> httpx.Response:
            interrupted.append(json.loads(request.content))
            return httpx.Response(200, json={"status": "ok"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(interrupt_handler))
        provider = WanComfyUIProvider(client=client)

        from app.providers.models import VideoJobHandle
        handle = VideoJobHandle(provider="wan_comfyui", job_id="cancel-001", scene_id="s1")
        await provider.cancel_generation(handle)

        assert len(interrupted) == 1
        assert interrupted[0]["prompt_id"] == "cancel-001"

    @pytest.mark.anyio
    async def test_logs_warning_on_failure(self) -> None:
        async def fail_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500)

        client = httpx.AsyncClient(transport=httpx.MockTransport(fail_handler))
        provider = WanComfyUIProvider(client=client)

        from app.providers.models import VideoJobHandle
        handle = VideoJobHandle(provider="wan_comfyui", job_id="cancel-002", scene_id="s1")
        # Should not raise
        await provider.cancel_generation(handle)


# ── Test: capabilities ──────────────────────────────────────────────────


class TestCapabilities:
    @pytest.mark.anyio
    async def test_returns_expected_schema(self) -> None:
        provider = WanComfyUIProvider()
        caps = await provider.get_capabilities()
        assert caps.provider_name == "wan_comfyui"
        assert caps.supports_text_to_video is True
        assert caps.supports_negative_prompt is True
        assert caps.tier == "local_gpu"
        assert len(caps.models) >= 1
        assert caps.guidance_scale_range == (0.0, 10.0)
        assert caps.inference_steps_range == (1, 100)


# ── Test: factory registration ──────────────────────────────────────────


class TestFactoryRegistration:
    @pytest.mark.anyio
    async def test_wan_registered_in_factory_defaults(self) -> None:
        from app.providers.config import GlobalConfig
        from app.providers.factory import ProviderFactory
        from app.providers.wan_comfyui_provider import WanComfyUIProvider

        config = GlobalConfig(video_default_provider="wan")
        factory = ProviderFactory(config)
        provider = factory.create_video("wan")
        assert isinstance(provider, WanComfyUIProvider)

    @pytest.mark.anyio
    async def test_stub_registered_only_when_test_providers_allowed(self) -> None:
        from app.providers.config import GlobalConfig
        from app.providers.factory import ProviderFactory
        from app.providers.stub_video_provider import StubVideoProvider

        # Production-default factory MUST NOT expose the stub — selecting
        # "stub" in production would silently substitute testsrc2 videos
        # for real generation. The factory should raise.
        prod_factory = ProviderFactory(config=GlobalConfig())
        with pytest.raises(ValueError, match="Unknown video provider"):
            prod_factory.create_video("stub")

        # Tests opt in explicitly to retain coverage of the stub itself.
        test_factory = ProviderFactory(
            config=GlobalConfig(), allow_test_providers=True,
        )
        provider = test_factory.create_video("stub")
        assert isinstance(provider, StubVideoProvider)
