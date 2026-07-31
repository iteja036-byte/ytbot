from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


@dataclass(frozen=True, slots=True)
class Message:
    role: str
    content: str


@dataclass(frozen=True, slots=True)
class GenerationRequest:
    messages: tuple[Message, ...]
    model: str | None = None
    temperature: float = 0.7
    max_tokens: int = 1024
    top_p: float = 1.0
    stop: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class GenerationResponse:
    content: str
    model: str
    usage: dict[str, int] | None = None


@dataclass(frozen=True, slots=True)
class StreamingChunk:
    content: str
    done: bool = False


@dataclass(frozen=True, slots=True)
class EmbeddingRequest:
    input: str | tuple[str, ...]
    model: str | None = None


@dataclass(frozen=True, slots=True)
class EmbeddingResponse:
    embeddings: tuple[tuple[float, ...], ...]
    model: str
    usage: dict[str, int] | None = None


@dataclass(frozen=True, slots=True)
class HealthCheckResult:
    healthy: bool
    latency_ms: float | None = None
    error: str | None = None


# ── Video generation models ─────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class VideoProviderCapabilities:
    """Self-descriptive schema exposed by every video provider.

    Pipeline Manager queries this to decide routing and validate
    SceneContract parameters before submission.  All new fields
    default to ``None`` / ``()`` / ``False`` for backward compat.
    """
    provider_name: str
    supported_formats: tuple[str, ...] = ("mp4",)
    max_resolution: tuple[int, int] = (1920, 1080)
    min_resolution: tuple[int, int] = (384, 384)
    max_duration_seconds: int = 30
    min_duration_seconds: int = 2
    supported_fps: tuple[int, ...] = (24, 30)
    supports_text_to_video: bool = True
    supports_image_to_video: bool = False
    supports_negative_prompt: bool = False
    supports_shorts: bool = True
    supports_long_form: bool = False
    max_concurrent_jobs: int = 1
    tier: str = "cloud_api"
    # ── Expanded capabilities (2026-07, provider-agnostic) ──────────
    models: tuple[str, ...] = ()
    supported_aspect_ratios: tuple[str, ...] = ()
    supports_video_to_video: bool = False
    supports_style_preset: bool = False
    supports_camera_motion: bool = False
    supports_character_consistency: bool = False
    supports_audio_conditioning: bool = False
    guidance_scale_range: tuple[float, float] | None = None
    inference_steps_range: tuple[int, int] | None = None
    cost_per_second: float | None = None


@dataclass(frozen=True, slots=True)
class VideoGenerationRequest:
    scene_id: str
    prompt: str
    negative_prompt: str = ""
    duration_seconds: int = 8
    width: int = 1920
    height: int = 1080
    fps: int = 24
    seed: int | None = None
    image_path: str | None = None
    # ── Expanded fields (2026-07, provider-agnostic) ────────────────
    model: str | None = None
    guidance_scale: float | None = None
    inference_steps: int | None = None
    aspect_ratio: str | None = None
    reference_image_path: str | None = None
    reference_video_path: str | None = None
    output_format: str | None = None
    sampler_name: str | None = None
    scheduler: str | None = None
    lora: str | None = None


@dataclass(frozen=True, slots=True)
class VideoJobHandle:
    provider: str
    job_id: str
    scene_id: str


class VideoJobState(str, Enum):
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True, slots=True)
class VideoJobStatus:
    handle: VideoJobHandle
    status: VideoJobState
    progress: float = 0.0
    estimated_remaining_seconds: float | None = None
    result: VideoGenerationResult | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class VideoGenerationResult:
    scene_id: str
    output_path: str
    duration_frames: int
    format: str
    metadata: dict[str, Any] = field(default_factory=dict)
    # ── Expanded result fields (2026-07, provider-agnostic) ─────────
    seed_used: int | None = None
    generation_time_seconds: float | None = None
    cost: float | None = None
    warnings: tuple[str, ...] = ()
    provider_job_id: str | None = None
    resolution: tuple[int, int] | None = None
    fps: int | None = None
    duration_seconds: float | None = None
