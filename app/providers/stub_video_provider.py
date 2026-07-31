from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from app.providers.interfaces import (
    LocalVideoProviderMixin,
    VideoProviderInterface,
)
from app.providers.models import (
    VideoGenerationRequest,
    VideoGenerationResult,
    VideoJobHandle,
    VideoJobState,
    VideoJobStatus,
    VideoProviderCapabilities,
)

_LOG = logging.getLogger("app.providers.stub_video")


class StubVideoProvider(LocalVideoProviderMixin, VideoProviderInterface):
    """Placeholder video provider that generates colored FFmpeg test videos.

    The first ``check_status`` call returns PROCESSING; the second
    returns COMPLETE with a deterministic output path.  Useful for
    development, testing, and pipeline dry-runs when no real AI video
    provider is configured.
    """

    def __init__(self, config: object | None = None, ffmpeg_path: str = "ffmpeg") -> None:
        self._ffmpeg = ffmpeg_path
        self._counter = 0
        self._poll_count: int = 0
        self._output_path: str = ""

    async def generate_scene(
        self,
        request: VideoGenerationRequest,
    ) -> VideoJobHandle:
        self._counter += 1
        self._poll_count = 0
        self._output_path = str(
            Path("/tmp") / f"stub_{request.scene_id}_{self._counter}.mp4"
        )
        return VideoJobHandle(
            provider="stub",
            job_id=f"stub-{self._counter}",
            scene_id=request.scene_id,
        )

    async def check_status(
        self,
        handle: VideoJobHandle,
    ) -> VideoJobStatus:
        self._poll_count += 1
        if self._poll_count >= 2:
            return VideoJobStatus(
                handle=handle,
                status=VideoJobState.COMPLETE,
                progress=1.0,
                result=VideoGenerationResult(
                    scene_id=handle.scene_id,
                    output_path=self._output_path,
                    duration_frames=0,
                    format="mp4",
                ),
            )
        return VideoJobStatus(
            handle=handle,
            status=VideoJobState.PROCESSING,
            progress=0.5,
        )

    async def cancel_generation(
        self,
        handle: VideoJobHandle,
    ) -> None:
        _LOG.info("stub.cancel job_id=%s scene_id=%s", handle.job_id, handle.scene_id)

    async def get_capabilities(self) -> VideoProviderCapabilities:
        return VideoProviderCapabilities(
            provider_name="stub",
            supported_formats=("mp4",),
            max_resolution=(1920, 1080),
            min_resolution=(384, 384),
            max_duration_seconds=60,
            min_duration_seconds=1,
            supported_fps=(24, 30),
            supports_text_to_video=True,
            supports_image_to_video=False,
            supports_negative_prompt=False,
            supports_shorts=True,
            supports_long_form=True,
            max_concurrent_jobs=10,
            tier="development",
        )
