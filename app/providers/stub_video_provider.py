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
    """Test-only video provider that renders a synthetic FFmpeg video.

    The first ``check_status`` call returns PROCESSING; the second
    returns COMPLETE with a deterministic output path.  Renders a moving
    ``testsrc2`` test pattern (not a solid colour frame) so generated
    output passes the pipeline's motion verification.  Intended for
    development, testing, and pipeline dry-runs — never production.
    """

    def __init__(self, config: object | None = None, ffmpeg_path: str = "ffmpeg") -> None:
        self._ffmpeg = ffmpeg_path
        self._counter = 0
        self._poll_count: int = 0
        self._output_path: str = ""
        self._request: VideoGenerationRequest | None = None

    async def generate_scene(
        self,
        request: VideoGenerationRequest,
    ) -> VideoJobHandle:
        self._counter += 1
        self._poll_count = 0
        self._request = request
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

    async def download_result(
        self,
        handle: VideoJobHandle,
        destination: str = "",
    ) -> str:
        """Render a real, moving MP4 test pattern into *destination*.

        The local stub writes output in-place during download, so the
        resulting file always exists, is playable, and passes the
        pipeline's motion verification (``testsrc2``, not a solid
        colour frame).  Downstream stages (MovieCompiler, Subtitle,
        etc.) can consume it normally.
        """
        dest = Path(destination) if destination else Path("/tmp")
        dest.mkdir(parents=True, exist_ok=True)
        output_path = dest / f"stub_{handle.scene_id}.mp4"
        req = self._request
        source = (
            f"testsrc2=s={req.width}x{req.height}:d={req.duration_seconds}:r={req.fps}"
            if req is not None
            else "testsrc2=s=1280x720:d=3:r=24"
        )
        cmd = [
            self._ffmpeg, "-y",
            "-f", "lavfi", "-i", source,
            "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p",
            str(output_path),
        ]
        try:
            subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except Exception as exc:
            _LOG.warning("stub.ffmpeg_failed scene=%s error=%s", handle.scene_id, exc)
            output_path.write_bytes(b"")
        self._output_path = str(output_path)
        return str(output_path)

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
