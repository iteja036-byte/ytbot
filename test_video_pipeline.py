#!/usr/bin/env python3
"""Standalone verification script for the video provider pipeline.

Exercises the full ProviderFactory → VideoProviderInterface →
generate_scene → poll_with_backoff → VideoGenerationResult flow
using a mock video provider. No external API dependencies required.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import tempfile
import time
from collections.abc import AsyncIterator

# Ensure the project root is on sys.path so that ``app`` is importable.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from app.providers._poll import poll_with_backoff
from app.providers.config import GlobalConfig, VideoProviderConfig
from app.providers.exceptions import (
    ProviderGenerationError,
    ProviderJobTimeoutError,
    VideoProviderError,
)
from app.providers.factory import ProviderFactory
from app.providers.interfaces import LocalVideoProviderMixin, VideoProviderInterface
from app.providers.models import (
    VideoGenerationRequest,
    VideoGenerationResult,
    VideoJobHandle,
    VideoJobState,
    VideoJobStatus,
    VideoProviderCapabilities,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s  %(message)s",
    stream=sys.stderr,
)
_LOG = logging.getLogger("test_video_pipeline")


# ── Mock provider ─────────────────────────────────────────────────────────


class MockVideoProvider(LocalVideoProviderMixin, VideoProviderInterface):
    """Simulates a video generation engine with a multi-state lifecycle.

    The first ``check_status`` call returns QUEUED, the second returns
    PROCESSING, and every subsequent call returns COMPLETE with a
    deterministic result pointing to a real temporary file.
    """

    def __init__(self, config: VideoProviderConfig) -> None:
        self._config = config
        self._call_count: int = 0
        self._tmpdir: str | None = None

    async def generate_scene(
        self,
        request: VideoGenerationRequest,
    ) -> VideoJobHandle:
        _LOG.info("generate_scene  scene_id=%s  prompt=%r  duration=%ds",
                   request.scene_id, request.prompt, request.duration_seconds)
        self._call_count = 0
        self._tmpdir = tempfile.mkdtemp(prefix="ytbot_mock_")
        return VideoJobHandle(
            provider="mock",
            job_id=f"mock-{request.scene_id}",
            scene_id=request.scene_id,
        )

    async def check_status(
        self,
        handle: VideoJobHandle,
    ) -> VideoJobStatus:
        self._call_count += 1
        state: VideoJobState
        progress: float
        result: VideoGenerationResult | None = None

        if self._call_count == 1:
            state = VideoJobState.QUEUED
            progress = 0.0
        elif self._call_count == 2:
            state = VideoJobState.PROCESSING
            progress = 0.45
        else:
            state = VideoJobState.COMPLETE
            progress = 1.0
            output = os.path.join(self._tmpdir or "/tmp", "scene.mp4")
            # Touch a real file so path-existence verification passes.
            with open(output, "w") as f:
                f.write("mock video content")
            result = VideoGenerationResult(
                scene_id=handle.scene_id,
                output_path=output,
                duration_frames=120,
                format="mp4",
                metadata={"provider": "mock", "generated_by": "test_video_pipeline"},
            )

        status = VideoJobStatus(
            handle=handle,
            status=state,
            progress=progress,
            result=result,
        )
        # Print structured progress to stdout (unbuffered, visible to CI).
        print(f"  [{handle.job_id}] status={state.value}  "
              f"progress={progress:.0%}  "
              f"calls={self._call_count}")
        return status

    async def cancel_generation(self, handle: VideoJobHandle) -> None:
        _LOG.warning("cancel_generation called for %s — no-op (mock)", handle.job_id)

    async def get_capabilities(self) -> VideoProviderCapabilities:
        return VideoProviderCapabilities(
            provider_name="mock",
            supported_formats=("mp4", "webm"),
            max_resolution=(1920, 1080),
            min_resolution=(384, 384),
            max_duration_seconds=30,
            min_duration_seconds=2,
            supports_text_to_video=True,
            supports_image_to_video=False,
            supports_shorts=True,
            supports_long_form=True,
            max_concurrent_jobs=5,
            tier="open_weight",
        )


# ── Main verification routine ─────────────────────────────────────────────


async def main() -> None:
    # 1. Initialise factory with default config.
    config = GlobalConfig(
        video_default_provider="mock",
        video_providers={
            "mock": VideoProviderConfig(
                timeout_seconds=30.0,
                poll_interval_seconds=0.1,
                max_retries=1,
            ),
        },
    )
    factory = ProviderFactory(config)

    # 2. Register and instantiate the mock video provider.
    factory.register_video("mock", MockVideoProvider)
    provider = factory.create_video("mock")

    # 3. Query and display provider capabilities.
    caps = await provider.get_capabilities()
    print(f"Provider:       {caps.provider_name}")
    print(f"Format(s):      {', '.join(caps.supported_formats)}")
    print(f"Max res:        {caps.max_resolution[0]}x{caps.max_resolution[1]}")
    print(f"Max duration:   {caps.max_duration_seconds}s")
    print(f"Max concurrency:{caps.max_concurrent_jobs}")
    print()

    # 4. Build a scene request for a 5-second clip.
    request = VideoGenerationRequest(
        scene_id="scene-001",
        prompt="A cinematic wide shot of a lone figure standing on a ridge at sunset",
        duration_seconds=5,
        width=1920,
        height=1080,
        fps=24,
        seed=42,
    )

    # 5. Submit the generation and capture the job handle.
    print(f"Submitting scene {request.scene_id} ...")
    handle = await provider.generate_scene(request)
    print(f"  → handle: provider={handle.provider}  job_id={handle.job_id}")
    print()

    # 6. Poll with adaptive backoff until completion.
    print("Polling with adaptive backoff:")
    poll_start = time.monotonic()
    result: VideoGenerationResult = await poll_with_backoff(
        handle=handle,
        check_status=provider.check_status,
        initial_interval=0.1,
        max_timeout=15.0,
        backoff_factor=1.5,
        max_interval=2.0,
        jitter=0.05,
    )
    poll_elapsed = time.monotonic() - poll_start
    print()

    # 7. Verify the output.
    print(f"Result received in {poll_elapsed:.2f}s")
    print(f"  scene_id:      {result.scene_id}")
    print(f"  output_path:   {result.output_path}")
    print(f"  duration_frames: {result.duration_frames}")
    print(f"  format:        {result.format}")

    if not os.path.exists(result.output_path):
        _LOG.error("Output file %s does not exist", result.output_path)
        sys.exit(1)
    _LOG.info("Output file exists at %s", result.output_path)

    print()
    print("✓ Robot Verification Successful")
    sys.exit(0)


if __name__ == "__main__":
    asyncio.run(main())
