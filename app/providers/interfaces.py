from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any

from app.providers.exceptions import (
    ProviderGenerationError,
    ProviderJobTimeoutError,
)
from app.providers.models import (
    GenerationRequest,
    GenerationResponse,
    StreamingChunk,
    EmbeddingRequest,
    EmbeddingResponse,
    HealthCheckResult,
    VideoGenerationRequest,
    VideoJobHandle,
    VideoJobStatus,
    VideoProviderCapabilities,
)

_LOG = logging.getLogger(__name__)


class ProviderInterface(ABC):

    @abstractmethod
    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        ...

    @abstractmethod
    def stream(
        self, request: GenerationRequest,
    ) -> AsyncIterator[StreamingChunk]:
        ...

    @abstractmethod
    async def embeddings(
        self, request: EmbeddingRequest,
    ) -> EmbeddingResponse:
        ...

    @abstractmethod
    async def health_check(self) -> HealthCheckResult:
        ...


class VideoProviderInterface(ABC):
    """Sibling to ProviderInterface — video generation only.

    All methods are async. Every parameter and return type is a project
    domain model or vendor-neutral primitive. No vendor types escape.

    The interface defines *capability* (what a provider *can* do).
    Behaviour (how to poll, backoff, subscribe) lives in the shared
    utility ``poll_with_backoff`` and the default ``subscribe_progress``
    implementation below — keeping the interface free of framework
    concerns and avoiding circular dependencies.
    """

    @abstractmethod
    async def generate_scene(
        self,
        request: VideoGenerationRequest,
    ) -> VideoJobHandle:
        """Submit a single scene for video generation.

        Parameters
        ----------
        request
            Fully resolved generation parameters (prompt,
            dimensions, duration, seed, optional image ref,
            model selection, guidance scale, etc.).

        Returns
        -------
        VideoJobHandle
            Opaque handle used for polling, cancellation,
            and downloading the result.
        """
        ...

    @abstractmethod
    async def check_status(
        self,
        handle: VideoJobHandle,
    ) -> VideoJobStatus:
        """Poll the generation job for current state.

        Parameters
        ----------
        handle
            The job handle returned by :meth:`generate_scene`.

        Returns
        -------
        VideoJobStatus
            Current state with optional result on completion.
        """
        ...

    @abstractmethod
    async def cancel_generation(
        self,
        handle: VideoJobHandle,
    ) -> None:
        """Attempt to cancel an in-flight generation.

        Parameters
        ----------
        handle
            The job handle to cancel.

        Notes
        -----
        Implementors should log a warning when the provider has
        no cancellation endpoint — never raise.
        """
        ...

    @abstractmethod
    async def get_capabilities(self) -> VideoProviderCapabilities:
        """Return the static capabilities of this provider engine.

        Returns
        -------
        VideoProviderCapabilities
            Self-descriptive schema used by the Pipeline Manager
            for provider selection and parameter validation.
        """
        ...

    @abstractmethod
    async def download_result(
        self,
        handle: VideoJobHandle,
        destination: str = "",
    ) -> str:
        """Persist the completed generation to the local filesystem.

        Parameters
        ----------
        handle
            The job handle returned by :meth:`generate_scene`.
        destination
            Preferred output path or directory.  The provider
            **must** write the final output to this location or
            update its internal ``output_path`` to point here.

        Returns
        -------
        str
            The local filesystem path of the downloaded output.

        Raises
        ------
        ProviderGenerationError
            The job is not in a terminal COMPLETE state or the
            result payload is missing.
        """
        ...

    async def subscribe_progress(
        self,
        handle: VideoJobHandle,
        **poll_kwargs: Any,
    ) -> AsyncIterator[VideoJobStatus]:
        """Yield progress updates until terminal state reached.

        Default implementation polls ``check_status`` via the
        shared ``poll_with_backoff`` utility with adaptive backoff.

        Providers that natively support push-based progress
        (WebSocket, SSE) **should override** this method to yield
        status updates from their streaming channel directly.

        Parameters
        ----------
        handle
            The job handle returned by :meth:`generate_scene`.
        **poll_kwargs
            Forwarded to :func:`poll_with_backoff`.  Callers may
            override timing defaults (``initial_interval``,
            ``max_timeout``, etc.) without modifying the interface.

        Yields
        ------
        VideoJobStatus
            Each poll response including the terminal COMPLETE /
            FAILED state.

        Raises
        ------
        ProviderGenerationError
            Job failed or was cancelled.
        ProviderJobTimeoutError
            Job did not finish within the provider's configured timeout.
        """
        from app.providers._poll import poll_with_backoff

        queue: asyncio.Queue[VideoJobStatus | Exception | None] = asyncio.Queue()

        async def _poll() -> None:
            try:
                await poll_with_backoff(
                    handle,
                    self.check_status,
                    progress_callback=lambda s: queue.put_nowait(s),
                    **poll_kwargs,
                )
            except (ProviderGenerationError, ProviderJobTimeoutError) as exc:
                await queue.put_nowait(exc)
            finally:
                await queue.put_nowait(None)

        task = asyncio.ensure_future(_poll())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            task.cancel()


class LocalVideoProviderMixin:
    """Mixin for providers that write output directly to the local filesystem.

    The default ``download_result`` returns the ``output_path`` already
    present in the completed ``VideoGenerationResult`` — no download or
    copy is required because the provider wrote the file in-place during
    ``generate_scene`` (or its internal polling loop).

    Usage::

        class MyLocalProvider(LocalVideoProviderMixin, VideoProviderInterface):
            ...
    """

    async def download_result(
        self,
        handle: VideoJobHandle,
        destination: str = "",
    ) -> str:
        """Return the local output path from the completed job status.

        .. note::
           Subclasses that write to a temporary location during
           generation **should override** this method to copy/move
           the file to *destination* before returning.
        """
        status = await self.check_status(handle)
        if status.result is not None and status.result.output_path:
            return status.result.output_path
        raise ProviderGenerationError(
            f"Job {handle.job_id} (scene={handle.scene_id}) has no result to download"
        )
