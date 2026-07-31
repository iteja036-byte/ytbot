from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.providers.models import VideoGenerationRequest
from app.providers.wan_workflow_builder import WanWorkflowBuilder


# ── Fixtures ────────────────────────────────────────────────────────────


@pytest.fixture
def builder() -> WanWorkflowBuilder:
    return WanWorkflowBuilder.default()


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
        sampler_name="dpmpp_2m",
        scheduler="normal",
    )


# ── Build mapping ───────────────────────────────────────────────────────


class TestBuildMapping:
    def test_injects_request_values(
        self, builder: WanWorkflowBuilder, sample_request: VideoGenerationRequest
    ) -> None:
        wf = builder.build(sample_request)
        assert wf["1"]["inputs"]["ckpt_name"] == "Wan2.1-T2V-14B_fp16.safetensors"
        assert wf["3"]["inputs"]["text"] == "A cinematic sunrise over mountains"
        assert wf["4"]["inputs"]["text"] == "blurry, low quality"
        assert wf["5"]["inputs"]["width"] == 1280
        assert wf["5"]["inputs"]["height"] == 720
        assert wf["5"]["inputs"]["length"] == 120
        assert wf["6"]["inputs"]["seed"] == 42
        assert wf["6"]["inputs"]["steps"] == 25
        assert wf["6"]["inputs"]["cfg"] == 5.5
        assert wf["6"]["inputs"]["sampler_name"] == "dpmpp_2m"
        assert wf["6"]["inputs"]["scheduler"] == "normal"
        assert wf["8"]["inputs"]["frame_rate"] == 24

    def test_computes_length_from_duration_and_fps(
        self, builder: WanWorkflowBuilder
    ) -> None:
        request = VideoGenerationRequest(
            scene_id="s",
            prompt="p",
            duration_seconds=5,
            fps=30,
        )
        wf = builder.build(request)
        assert wf["5"]["inputs"]["length"] == 150
        assert wf["8"]["inputs"]["frame_rate"] == 30

    def test_falls_back_to_template_defaults(self, builder: WanWorkflowBuilder) -> None:
        wf = builder.build(VideoGenerationRequest(scene_id="s", prompt="p"))
        assert wf["1"]["inputs"]["ckpt_name"] == "Wan2.1-T2V-14B_fp16.safetensors"
        assert wf["5"]["inputs"]["width"] == 1920
        assert wf["5"]["inputs"]["height"] == 1080
        assert wf["5"]["inputs"]["length"] == 192
        assert wf["6"]["inputs"]["seed"] == 0
        assert wf["6"]["inputs"]["steps"] == 30
        assert wf["6"]["inputs"]["cfg"] == 5.0
        assert wf["6"]["inputs"]["sampler_name"] == "euler"
        assert wf["6"]["inputs"]["scheduler"] == "beta"
        assert wf["8"]["inputs"]["frame_rate"] == 24

    def test_default_model_override(self, builder: WanWorkflowBuilder) -> None:
        request = VideoGenerationRequest(scene_id="s", prompt="p")
        wf = builder.build(request, default_model="Wan2.1-T2V-1.3B_fp16.safetensors")
        assert wf["1"]["inputs"]["ckpt_name"] == "Wan2.1-T2V-1.3B_fp16.safetensors"

    def test_request_model_takes_precedence(
        self, builder: WanWorkflowBuilder
    ) -> None:
        request = VideoGenerationRequest(
            scene_id="s",
            prompt="p",
            model="custom.safetensors",
        )
        wf = builder.build(request, default_model="Wan2.1-T2V-14B_fp16.safetensors")
        assert wf["1"]["inputs"]["ckpt_name"] == "custom.safetensors"

    def test_generated_workflow_has_no_placeholder_leftovers(
        self, builder: WanWorkflowBuilder, sample_request: VideoGenerationRequest
    ) -> None:
        wf = builder.build(sample_request)
        assert "{{" not in json.dumps(wf)


# ── LoRA handling ───────────────────────────────────────────────────────


class TestLora:
    def test_lora_node_kept_when_provided(self, builder: WanWorkflowBuilder) -> None:
        request = VideoGenerationRequest(
            scene_id="s",
            prompt="p",
            lora="wan_lora.safetensors",
        )
        wf = builder.build(request)
        assert "lora" in wf
        assert wf["lora"]["class_type"] == "LoraLoader"
        assert wf["lora"]["inputs"]["lora_name"] == "wan_lora.safetensors"
        assert wf["lora"]["inputs"]["model"] == ["1", 0]
        assert wf["6"]["inputs"]["model"] == ["lora", 0]
        assert wf["2"]["inputs"]["clip"] == ["lora", 1]

    def test_lora_node_removed_when_empty(self, builder: WanWorkflowBuilder) -> None:
        request = VideoGenerationRequest(scene_id="s", prompt="p")
        wf = builder.build(request)
        assert "lora" not in wf
        assert wf["6"]["inputs"]["model"] == ["1", 0]
        assert wf["2"]["inputs"]["clip"] == ["1", 1]
        assert wf["2"]["class_type"] == "CLIPSetLastLayer"


# ── Loading ─────────────────────────────────────────────────────────────


class TestLoading:
    def test_default_builder_uses_bundled_template(self) -> None:
        builder = WanWorkflowBuilder.default()
        assert builder.workflow_builder.template.name == "wan_2.1_t2v"

    def test_from_file(self) -> None:
        path = (
            Path(__file__).resolve().parent.parent
            / "app" / "providers" / "templates" / "wan_2.1_t2v.json"
        )
        builder = WanWorkflowBuilder.from_file(path)
        assert builder.workflow_builder.template.name == "wan_2.1_t2v"

    def test_build_from_custom_template(self) -> None:
        template: dict[str, Any] = {
            "name": "custom",
            "placeholders": {"prompt": {"type": "string", "default": "d"}},
            "graph": {
                "n": {"class_type": "CustomNode", "inputs": {"text": "{{prompt}}"}},
            },
        }
        from app.providers.workflow import WorkflowBuilder as BaseBuilder

        builder = WanWorkflowBuilder(BaseBuilder.from_dict(template))
        wf = builder.build(VideoGenerationRequest(scene_id="s", prompt="hello"))
        assert wf["n"]["inputs"]["text"] == "hello"


# ── Provider integration ────────────────────────────────────────────────


class TestProviderIntegration:
    @pytest.mark.anyio
    async def test_provider_posts_placeholder_free_workflow(
        self, sample_request: VideoGenerationRequest
    ) -> None:
        posted: list[dict[str, Any]] = []

        async def capture_handler(request: httpx.Request) -> httpx.Response:
            posted.append(json.loads(request.content))
            return httpx.Response(200, json={"prompt_id": "p1"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(capture_handler))
        from app.providers.wan_comfyui_provider import WanComfyUIProvider

        provider = WanComfyUIProvider(client=client)
        handle = await provider.generate_scene(sample_request)

        assert handle.job_id == "p1"
        assert len(posted) == 1
        body_text = json.dumps(posted[0])
        assert "{{" not in body_text
        assert "lora" not in posted[0]["prompt"]
        assert posted[0]["prompt"]["6"]["inputs"]["model"] == ["1", 0]
