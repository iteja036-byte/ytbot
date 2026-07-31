from __future__ import annotations

import pytest

from app.providers._poll import poll_with_backoff
from app.providers.exceptions import ProviderGenerationError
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


# ── Minimal test provider that exercises every terminal state ──────────


class _CompleteProvider(LocalVideoProviderMixin, VideoProviderInterface):
    """Completes after one poll."""
    async def generate_scene(self, request: VideoGenerationRequest) -> VideoJobHandle:
        return VideoJobHandle(provider="test", job_id="j1", scene_id=request.scene_id)

    async def check_status(self, handle: VideoJobHandle) -> VideoJobStatus:
        return VideoJobStatus(
            handle=handle, status=VideoJobState.COMPLETE, progress=1.0,
            result=VideoGenerationResult(
                scene_id=handle.scene_id, output_path="/tmp/out.mp4",
                duration_frames=120, format="mp4",
            ),
        )

    async def cancel_generation(self, handle: VideoJobHandle) -> None:
        pass

    async def get_capabilities(self) -> VideoProviderCapabilities:
        return VideoProviderCapabilities(provider_name="test")


class _FailedProvider(LocalVideoProviderMixin, VideoProviderInterface):
    """Fails after one poll."""
    async def generate_scene(self, request: VideoGenerationRequest) -> VideoJobHandle:
        return VideoJobHandle(provider="test", job_id="j2", scene_id=request.scene_id)

    async def check_status(self, handle: VideoJobHandle) -> VideoJobStatus:
        return VideoJobStatus(
            handle=handle, status=VideoJobState.FAILED, progress=0.0,
            error="test failure",
        )

    async def cancel_generation(self, handle: VideoJobHandle) -> None:
        pass

    async def get_capabilities(self) -> VideoProviderCapabilities:
        return VideoProviderCapabilities(provider_name="test")


# ── Test poll_with_backoff ─────────────────────────────────────────────


class TestPollWithBackoff:
    @pytest.mark.anyio
    async def test_complete_with_progress_callback(self) -> None:
        provider = _CompleteProvider()
        handle = await provider.generate_scene(
            VideoGenerationRequest(scene_id="s1", prompt="test")
        )
        statuses: list[VideoJobStatus] = []

        result = await poll_with_backoff(
            handle,
            provider.check_status,
            initial_interval=0.05,
            max_timeout=5.0,
            progress_callback=statuses.append,
        )

        assert result.scene_id == "s1"
        assert result.output_path == "/tmp/out.mp4"
        assert len(statuses) >= 1
        assert statuses[-1].status is VideoJobState.COMPLETE

    @pytest.mark.anyio
    async def test_failure_raises(self) -> None:
        provider = _FailedProvider()
        handle = await provider.generate_scene(
            VideoGenerationRequest(scene_id="s2", prompt="fail")
        )

        with pytest.raises(ProviderGenerationError, match="test failure"):
            await poll_with_backoff(
                handle, provider.check_status,
                initial_interval=0.05, max_timeout=5.0,
            )


# ── Test subscribe_progress ────────────────────────────────────────────


class TestSubscribeProgress:
    @pytest.mark.anyio
    async def test_yields_terminal_complete(self) -> None:
        provider = _CompleteProvider()
        handle = await provider.generate_scene(
            VideoGenerationRequest(scene_id="s3", prompt="test")
        )
        results: list[str] = []
        final_output: str | None = None

        async for status in provider.subscribe_progress(handle):
            results.append(status.status.value)
            if status.status is VideoJobState.COMPLETE:
                final_output = await provider.download_result(handle)

        assert results[-1] == "COMPLETE"
        assert final_output == "/tmp/out.mp4"

    @pytest.mark.anyio
    async def test_yields_terminal_failed(self) -> None:
        provider = _FailedProvider()
        handle = await provider.generate_scene(
            VideoGenerationRequest(scene_id="s4", prompt="fail")
        )
        results: list[str] = []

        with pytest.raises(ProviderGenerationError, match="test failure"):
            async for status in provider.subscribe_progress(handle):
                results.append(status.status.value)

        assert results[-1] == "FAILED"

    @pytest.mark.anyio
    async def test_respects_poll_kwargs(self) -> None:
        provider = _CompleteProvider()
        handle = await provider.generate_scene(
            VideoGenerationRequest(scene_id="s5", prompt="test")
        )
        # Fast polling — should complete in < 1s
        async for status in provider.subscribe_progress(
            handle, initial_interval=0.01, max_timeout=5.0,
        ):
            if status.status is VideoJobState.COMPLETE:
                break


# ── Test download_result via LocalVideoProviderMixin ───────────────────


class TestDownloadResult:
    @pytest.mark.anyio
    async def test_local_mixin_returns_known_path(self) -> None:
        """LocalVideoProviderMixin returns output_path from check_status."""
        provider = _CompleteProvider()
        handle = await provider.generate_scene(
            VideoGenerationRequest(scene_id="s6", prompt="test")
        )
        path = await provider.download_result(handle)
        assert path == "/tmp/out.mp4"

    @pytest.mark.anyio
    async def test_raises_when_missing_result(self) -> None:
        class _EmptyProvider(LocalVideoProviderMixin, VideoProviderInterface):
            async def generate_scene(self, request: VideoGenerationRequest) -> VideoJobHandle:
                return VideoJobHandle(provider="test", job_id="j3", scene_id=request.scene_id)
            async def check_status(self, handle: VideoJobHandle) -> VideoJobStatus:
                return VideoJobStatus(handle=handle, status=VideoJobState.COMPLETE, progress=1.0)
            async def cancel_generation(self, handle: VideoJobHandle) -> None:
                pass
            async def get_capabilities(self) -> VideoProviderCapabilities:
                return VideoProviderCapabilities(provider_name="test")

        provider = _EmptyProvider()
        handle = await provider.generate_scene(
            VideoGenerationRequest(scene_id="s7", prompt="empty")
        )
        with pytest.raises(ProviderGenerationError, match="no result"):
            await provider.download_result(handle)
