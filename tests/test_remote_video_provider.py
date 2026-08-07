from __future__ import annotations

import base64
import json
import tempfile
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.providers.config import GlobalConfig, VideoProviderConfig
from app.providers.exceptions import (
    ProviderGenerationError,
    ProviderInfrastructureError,
    ProviderRateLimitError,
)
from app.providers.factory import ProviderFactory
from app.providers.models import (
    VideoGenerationRequest,
    VideoJobState,
)
from app.providers.remote.backends import (
    ComfyUIBackend,
    GenericHTTPBackend,
    RunPodBackend,
    backend_from_config,
)
from app.providers.remote.provider import RemoteVideoGenerationProvider
from app.providers.remote.config import RemoteBackendConfig


def _sample_request() -> VideoGenerationRequest:
    return VideoGenerationRequest(
        scene_id="scene-001",
        prompt="A cinematic sunrise over mountains",
        negative_prompt="blurry",
        duration_seconds=4,
        width=1920,
        height=1080,
        fps=8,
        seed=7,
    )


def _mock_client(routes: dict[tuple[str, str], Any]) -> httpx.AsyncClient:
    async def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        for (method, suffix), response_data in routes.items():
            if request.method == method and suffix in url_str:
                if isinstance(response_data, httpx.Response):
                    return response_data
                return httpx.Response(200, json=response_data)
        return httpx.Response(404, json={"error": f"no route for {request.method} {url_str}"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _remote_config(backend: str = "comfyui", **extra: Any) -> VideoProviderConfig:
    extras: dict[str, Any] = {"backend": backend, "ws_enabled": False}
    extras.update(extra)
    return VideoProviderConfig(
        api_key="key-123",
        base_url="http://remote",
        timeout_seconds=10,
        max_retries=0,
        extra=extras,
    )


def _fast_poll() -> dict[str, float]:
    return {
        "initial_interval": 0.01,
        "max_timeout": 5.0,
        "backoff_factor": 1.0,
        "max_interval": 0.05,
        "jitter": 0.0,
    }


def _workflow_path(tmp_path: Path) -> str:
    template = {
        "name": "mini_wan",
        "placeholders": {
            "prompt": {"type": "string"},
            "width": {"type": "int"},
            "height": {"type": "int"},
            "fps": {"type": "int"},
            "duration": {"type": "int"},
        },
        "graph": {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "m.ckpt"}},
            "2": {
                "class_type": "VideoCombine",
                "inputs": {
                    "prompt": "{{prompt}}",
                    "width": "{{width}}",
                    "height": "{{height}}",
                    "frame_rate": "{{fps}}",
                    "length": "{{duration}}",
                },
            },
        },
    }
    p = tmp_path / "workflow.json"
    p.write_text(json.dumps(template), encoding="utf-8")
    return str(p)


def _comfyui_config(tmp_path: Path, **extra: Any) -> VideoProviderConfig:
    return _remote_config(backend="comfyui", workflow=_workflow_path(tmp_path), **extra)


# ── Construction / registration ───────────────────────────────────────────


class TestConstruction:
    def test_provider_requires_base_url(self) -> None:
        with pytest.raises(ProviderInfrastructureError, match="REMOTE_BASE_URL"):
            RemoteVideoGenerationProvider(config=VideoProviderConfig())

    def test_unknown_backend_raises_infrastructure_error(self) -> None:
        config = _remote_config(backend="nope")
        with pytest.raises(ProviderInfrastructureError, match="unknown remote backend"):
            RemoteVideoGenerationProvider(config=config)

    def test_backend_selection_from_config(self) -> None:
        assert isinstance(backend_from_config(RemoteBackendConfig(backend="comfyui")), ComfyUIBackend)
        assert isinstance(backend_from_config(RemoteBackendConfig(backend="runpod")), RunPodBackend)
        assert isinstance(backend_from_config(RemoteBackendConfig(backend="vast")), GenericHTTPBackend)
        assert isinstance(backend_from_config(RemoteBackendConfig(backend="modal")), GenericHTTPBackend)
        assert isinstance(backend_from_config(RemoteBackendConfig(backend="generic")), GenericHTTPBackend)

    def test_factory_instantiates_remote_from_config_only(self) -> None:
        factory = ProviderFactory(config=GlobalConfig(
            video_default_provider="remote",
            video_providers={"remote": _remote_config(backend="runpod")},
        ))
        provider = factory.create_video()
        assert isinstance(provider, RemoteVideoGenerationProvider)
        assert provider.backend_name == "runpod"

    def test_missing_remote_config_raises_from_factory(self) -> None:
        factory = ProviderFactory(config=GlobalConfig(video_default_provider="remote"))
        with pytest.raises(ProviderInfrastructureError):
            factory.create_video()


# ── ComfyUI backend lifecycle ─────────────────────────────────────────────


class TestComfyUIBackend:
    @pytest.mark.anyio
    async def test_full_lifecycle_through_provider(self, tmp_path: Path) -> None:
        history = {"n": 0}

        async def handler(request: httpx.Request) -> httpx.Response:
            url_str = str(request.url)
            if request.method == "POST" and url_str.endswith("/prompt"):
                return httpx.Response(200, json={"prompt_id": "cf-001"})
            if request.method == "GET" and url_str.endswith("/system_stats"):
                return httpx.Response(200, json={"system": {}})
            if request.method == "GET" and url_str.endswith("/queue"):
                return httpx.Response(
                    200, json={"queue_running": [{"prompt_id": "cf-001"}], "queue_pending": []},
                )
            if request.method == "GET" and "/history/" in url_str:
                history["n"] += 1
                if history["n"] >= 3:
                    return httpx.Response(200, json={
                        "cf-001": {
                            "outputs": {
                                "8": {
                                    "class_type": "VideoCombine",
                                    "images": [
                                        {"filename": "out.mp4", "subfolder": "", "type": "output"},
                                    ],
                                },
                            },
                            "status": {"completed": True},
                        },
                    })
                return httpx.Response(200, json={})
            if request.method == "GET" and "/view" in url_str:
                return httpx.Response(200, content=b"VIDEOBIN")
            return httpx.Response(404, json={"error": f"no route for {request.method} {url_str}"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = RemoteVideoGenerationProvider(config=_comfyui_config(tmp_path), client=client)

        health = await provider.health_check()
        assert health.healthy is True

        handle = await provider.generate_scene(_sample_request())
        assert handle.provider == "remote_comfyui"
        assert handle.job_id == "cf-001"

        seen_states = []
        async for status in provider.subscribe_progress(handle, **_fast_poll()):
            seen_states.append(status.status)
        assert VideoJobState.COMPLETE in seen_states

        output = await provider.download_result(handle, destination=str(tmp_path))
        assert Path(output).read_bytes() == b"VIDEOBIN"

    @pytest.mark.anyio
    async def test_auth_headers_attached(self, tmp_path: Path) -> None:
        captured: list[dict[str, str]] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            captured.append(dict(request.headers))
            url_str = str(request.url)
            if url_str.endswith("/prompt"):
                return httpx.Response(200, json={"prompt_id": "cf-002"})
            if url_str.endswith("/system_stats"):
                return httpx.Response(200, json={"system": {}})
            if "/history/" in url_str:
                return httpx.Response(200, json={})
            if "/queue" in url_str:
                return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
            return httpx.Response(404, json={})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = RemoteVideoGenerationProvider(config=_comfyui_config(tmp_path), client=client)
        await provider.generate_scene(_sample_request())
        submit_headers = captured[0]
        assert submit_headers.get("authorization") == "Bearer key-123"

    @pytest.mark.anyio
    async def test_submit_retries_on_rate_limit(self, tmp_path: Path) -> None:
        attempts = {"n": 0}

        async def handler(request: httpx.Request) -> httpx.Response:
            attempts["n"] += 1
            if request.url.path.endswith("/prompt"):
                if attempts["n"] < 3:
                    return httpx.Response(429, json={"error": "slow down"})
                return httpx.Response(200, json={"prompt_id": "cf-003"})
            if request.url.path.endswith("/system_stats"):
                return httpx.Response(200, json={"system": {}})
            return httpx.Response(404, json={})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        config = _comfyui_config(tmp_path, max_retries=3)
        provider = RemoteVideoGenerationProvider(config=config, client=client)
        handle = await provider.generate_scene(_sample_request())
        assert handle.job_id == "cf-003"
        assert attempts["n"] == 3

    @pytest.mark.anyio
    async def test_submit_exhausts_retries(self, tmp_path: Path) -> None:
        attempts = {"n": 0}

        async def handler(request: httpx.Request) -> httpx.Response:
            attempts["n"] += 1
            return httpx.Response(429, json={"error": "still slow"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        config = _comfyui_config(tmp_path, max_retries=2)
        provider = RemoteVideoGenerationProvider(config=config, client=client)
        with pytest.raises(ProviderInfrastructureError, match="failed after"):
            await provider.generate_scene(_sample_request())

    @pytest.mark.anyio
    async def test_upload_asset_posts_image(self, tmp_path: Path) -> None:
        asset = tmp_path / "ref.png"
        asset.write_bytes(b"PNGIMG")
        captured: list[dict[str, Any]] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            captured.append({"url": str(request.url), "body": request.read()})
            url_str = str(request.url)
            if url_str.endswith("/upload/image"):
                return httpx.Response(200, json={"name": "ref.png", "subfolder": ""})
            if url_str.endswith("/prompt"):
                return httpx.Response(200, json={"prompt_id": "cf-004"})
            if url_str.endswith("/system_stats"):
                return httpx.Response(200, json={"system": {}})
            if "/history/" in url_str:
                return httpx.Response(200, json={})
            if "/queue" in url_str:
                return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
            return httpx.Response(404, json={})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = RemoteVideoGenerationProvider(config=_comfyui_config(tmp_path), client=client)
        request = VideoGenerationRequest(
            scene_id=_sample_request().scene_id,
            prompt=_sample_request().prompt,
            negative_prompt=_sample_request().negative_prompt,
            duration_seconds=_sample_request().duration_seconds,
            width=_sample_request().width,
            height=_sample_request().height,
            fps=_sample_request().fps,
            seed=_sample_request().seed,
            image_path=str(asset),
        )
        await provider.generate_scene(request)
        upload = [c for c in captured if "upload/image" in c["url"]]
        assert upload, "no upload request made"
        assert b"PNGIMG" in upload[0]["body"]

    @pytest.mark.anyio
    async def test_comfyui_without_workflow_rejected(self) -> None:
        client = _mock_client({("POST", "/prompt"): {"prompt_id": "cf-005"}})
        provider = RemoteVideoGenerationProvider(config=_remote_config(), client=client)
        with pytest.raises(ProviderGenerationError, match="requires a workflow"):
            await provider.generate_scene(_sample_request())


# ── RunPod backend lifecycle ──────────────────────────────────────────────


class TestRunPodBackend:
    @pytest.mark.anyio
    async def test_full_lifecycle_with_base64_output(self, tmp_path: Path) -> None:
        video_bytes = b"RUNPOD-VIDEO-BYTES"
        payload = base64.b64encode(video_bytes).decode("ascii")
        states = {"n": 0}

        async def handler(request: httpx.Request) -> httpx.Response:
            url_str = str(request.url)
            if request.method == "POST" and url_str.endswith("/run"):
                return httpx.Response(200, json={"id": "rp-001"})
            if request.method == "GET" and "/status/rp-001" in url_str:
                states["n"] += 1
                if states["n"] >= 2:
                    return httpx.Response(200, json={
                        "status": "COMPLETED",
                        "output": [{"video_base64": f"base64,{payload}"}],
                    })
                return httpx.Response(200, json={"status": "IN_QUEUE", "queue_position": 3})
            if request.method == "GET" and url_str.endswith("/health"):
                return httpx.Response(200, json={"status": "ok"})
            return httpx.Response(404, json={"error": f"no route {request.method} {url_str}"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = RemoteVideoGenerationProvider(
            config=_remote_config(backend="runpod"), client=client,
        )

        health = await provider.health_check()
        assert health.healthy is True

        handle = await provider.generate_scene(_sample_request())
        assert handle.job_id == "rp-001"

        states_seen = []
        async for status in provider.subscribe_progress(handle, **_fast_poll()):
            states_seen.append(status.status)
        assert VideoJobState.QUEUED in states_seen
        assert VideoJobState.COMPLETE in states_seen

        output = await provider.download_result(handle, destination=str(tmp_path))
        assert Path(output).read_bytes() == video_bytes

    @pytest.mark.anyio
    async def test_failed_job_reported(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            url_str = str(request.url)
            if request.method == "POST" and url_str.endswith("/run"):
                return httpx.Response(200, json={"id": "rp-002"})
            if "/status/rp-002" in url_str:
                return httpx.Response(200, json={"status": "FAILED", "error": "OOM"})
            return httpx.Response(404, json={})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider = RemoteVideoGenerationProvider(
            config=_remote_config(backend="runpod"), client=client,
        )
        handle = await provider.generate_scene(_sample_request())
        with pytest.raises(ProviderGenerationError, match="OOM"):
            async for _ in provider.subscribe_progress(handle, **_fast_poll()):
                pass


# ── Generic backend ───────────────────────────────────────────────────────


class TestGenericBackend:
    @pytest.mark.anyio
    async def test_custom_endpoint_map(self, tmp_path: Path) -> None:
        video_bytes = b"GENERIC-VIDEO"

        async def handler(request: httpx.Request) -> httpx.Response:
            url_str = str(request.url)
            if request.method == "POST" and url_str.endswith("/jobs"):
                return httpx.Response(200, json={"id": "g-001"})
            if request.method == "GET" and "/jobs/g-001/state" in url_str:
                return httpx.Response(200, json={
                    "phase": "DONE",
                    "result": {"url": "http://cdn/video.mp4"},
                })
            if request.method == "GET" and "http://cdn/video.mp4" in url_str:
                return httpx.Response(200, content=video_bytes)
            return httpx.Response(404, json={"error": f"no route {request.method} {url_str}"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        config = _remote_config(
            backend="generic",
            submit_path="/jobs",
            submit_id_path="id",
            status_path="/jobs/{job_id}/state",
            status_field="phase",
            status_complete="DONE",
            status_running="RUNNING",
            status_result_path="result",
            download_url_path="url",
        )
        provider = RemoteVideoGenerationProvider(config=config, client=client)
        handle = await provider.generate_scene(_sample_request())
        assert handle.job_id == "g-001"

        async for status in provider.subscribe_progress(handle, **_fast_poll()):
            assert status.status in (VideoJobState.PROCESSING, VideoJobState.COMPLETE)

        output = await provider.download_result(handle, destination=str(tmp_path))
        assert Path(output).read_bytes() == video_bytes


# ── Payload building ──────────────────────────────────────────────────────


class TestPayloadBuilding:
    def test_flat_inputs_without_workflow(self) -> None:
        provider = RemoteVideoGenerationProvider(
            config=_remote_config(backend="runpod"),
            client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))),
        )
        workflow, inputs = provider._build_payload(_sample_request())
        assert workflow is None
        assert inputs["prompt"] == "A cinematic sunrise over mountains"
        assert inputs["width"] == 1920
        assert inputs["height"] == 1080
        assert inputs["fps"] == 8
        assert inputs["duration"] == 4
        assert inputs["model"] == ""

    def test_workflow_template_builds_graph(self, tmp_path: Path) -> None:
        template = {
            "name": "mini",
            "placeholders": {
                "prompt": {"type": "string"},
                "duration": {"type": "int"},
            },
            "graph": {
                "1": {
                    "class_type": "CheckpointLoaderSimple",
                    "inputs": {"prompt": "{{prompt}}"},
                },
                "2": {
                    "class_type": "KSampler",
                    "inputs": {"steps": "{{duration}}"},
                },
            },
        }
        template_path = tmp_path / "template.json"
        template_path.write_text(json.dumps(template), encoding="utf-8")
        config = _remote_config(backend="comfyui", workflow=str(template_path))
        provider = RemoteVideoGenerationProvider(
            config=config,
            client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))),
        )
        workflow, inputs = provider._build_payload(_sample_request())
        assert workflow is not None
        assert workflow["1"]["inputs"]["prompt"] == "A cinematic sunrise over mountains"
        assert workflow["2"]["inputs"]["steps"] == 4 * 8
