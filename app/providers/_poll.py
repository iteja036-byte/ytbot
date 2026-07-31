from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from app.providers.exceptions import (
    ProviderGenerationError,
    ProviderJobTimeoutError,
    VideoProviderError,
)
from app.providers.models import VideoGenerationResult, VideoJobHandle, VideoJobState

if TYPE_CHECKING:
    from app.providers.models import VideoJobStatus

_LOG = logging.getLogger("app.providers._poll")


async def poll_with_backoff(
    handle: VideoJobHandle,
    check_status: Callable[[VideoJobHandle], Awaitable[VideoJobStatus]],
    *,
    initial_interval: float = 5.0,
    max_timeout: float = 300.0,
    backoff_factor: float = 1.5,
    max_interval: float = 60.0,
    jitter: float = 0.1,
    progress_callback: Callable[[VideoJobStatus], None] | None = None,
) -> VideoGenerationResult:
    """Poll a video generation job with adaptive backoff timing.

    Parameters
    ----------
    handle
        The job handle returned by ``generate_scene``.
    check_status
        Async callable (typically a bound ``check_status`` method on a
        ``VideoProviderInterface`` instance) that returns the current
        job state.
    initial_interval
        Seconds to wait before the first status check.
    max_timeout
        Maximum wall-clock seconds before raising
        :exc:`ProviderJobTimeoutError`.
    backoff_factor
        Multiplier applied to the interval after each non-terminal poll.
    max_interval
        Maximum sleep interval between polls (cap for the backoff).
    jitter
        Fraction of the interval used for random jitter
        (``sleep = interval * random.uniform(1 - jitter, 1 + jitter)``).
        Set to ``0.0`` to disable jitter.
    progress_callback
        Optional sync callable invoked on every ``check_status``
        response (including terminal states).  Receives the raw
        ``VideoJobStatus`` so callers can emit progress events
        without writing their own polling loop.

    Returns
    -------
    VideoGenerationResult
        The completed generation output.

    Raises
    ------
    ProviderGenerationError
        The job failed, was cancelled, or completed without a result.
    ProviderJobTimeoutError
        The job did not finish within ``max_timeout`` seconds.
    VideoProviderError
        Any other provider error raised by ``check_status`` is re-raised
        immediately without being swallowed.
    """
    interval = initial_interval
    deadline = time.monotonic() + max_timeout

    while True:
        elapsed = time.monotonic()
        if elapsed >= deadline:
            raise ProviderJobTimeoutError(
                f"Job {handle.job_id} (scene={handle.scene_id}, provider={handle.provider}) "
                f"did not complete within {max_timeout:.1f}s"
            )

        try:
            status = await check_status(handle)
        except VideoProviderError:
            raise
        except Exception as exc:
            raise ProviderGenerationError(
                f"Unexpected error polling job {handle.job_id}: {exc}"
            ) from exc

        if progress_callback is not None:
            progress_callback(status)

        if status.status is VideoJobState.COMPLETE:
            if status.result is not None:
                _LOG.info(
                    "Job %s (scene=%s) completed in %.1fs",
                    handle.job_id,
                    handle.scene_id,
                    time.monotonic() - (deadline - max_timeout),
                )
                return status.result
            raise ProviderGenerationError(
                f"Job {handle.job_id} (scene={handle.scene_id}) "
                f"reported COMPLETE but returned no result"
            )

        if status.status is VideoJobState.FAILED:
            raise ProviderGenerationError(
                f"Job {handle.job_id} (scene={handle.scene_id}) failed: "
                f"{status.error or 'unknown error'}"
            )

        if status.status is VideoJobState.CANCELLED:
            raise ProviderGenerationError(
                f"Job {handle.job_id} (scene={handle.scene_id}) was cancelled"
            )

        # Adaptive backoff: grow interval, cap it, add jitter
        sleep_seconds = interval * random.uniform(1.0 - jitter, 1.0 + jitter)
        _LOG.debug(
            "Polling job %s (scene=%s): state=%s progress=%.2f "
            "sleep=%.1fs interval=%.1fs",
            handle.job_id,
            handle.scene_id,
            status.status.value,
            status.progress,
            sleep_seconds,
            interval,
        )
        await asyncio.sleep(sleep_seconds)

        interval = min(interval * backoff_factor, max_interval)
