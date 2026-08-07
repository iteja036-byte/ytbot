"""Remote video-generation provider — the production execution path.

:class:`RemoteVideoGenerationProvider` implements the same
:class:`VideoProviderInterface` as the local ``WanComfyUIProvider``, but
delegates the actual GPU work to any HTTP-compatible backend through a
pluggable :class:`RemoteBackend` (ComfyUI, RunPod, Vast.ai, Modal, or a
config-driven generic JSON API).  The pipeline cannot tell the
difference: it submits a ``VideoGenerationRequest`` and consumes the
standard submit → poll → download lifecycle.

Design rules
------------
* No local GPU is ever required.
* No fake/placeholder output is ever produced.  If the remote endpoint
  is unreachable or rejects the job, a typed
  :exc:`ProviderInfrastructureError` (or other
  ``VideoProviderError`` subclass) is raised — the stage marks the scene
  FAILED and surfaces the exact reason.
* Retries use exponential backoff; polling uses the shared
  ``poll_with_backoff`` utility.
* Websocket progress is used when the backend advertises a WS endpoint
  and ``websockets`` is installed; otherwise it transparently falls back
  to HTTP polling.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.providers.exceptions import (
    ProviderGenerationError,
    ProviderInfrastructureError,
    ProviderJobTimeoutError,
    ProviderRateLimitError,
    VideoProviderError,
)
from app.providers.interfaces import VideoProviderInterface
from app.providers.models import (
    HealthCheckResult,
    VideoGenerationRequest,
    VideoGenerationResult,
    VideoJobHandle,
    VideoJobState,
    VideoJobStatus,
    VideoProviderCapabilities,
)
from app.providers.remote.backends import RemoteBackend, backend_from_config
from app.providers.remote.config import RemoteBackendConfig
from app.providers.workflow import WorkflowBuilder

_LOG = logging.getLogger("app.providers.remote")

_TERMINAL_STATES = frozenset(
    {VideoJobState.COMPLETE, VideoJobState.FAILED, VideoJobState.CANCELLED}
)
_RETRYABLE = (
    ProviderInfrastructureError,
    ProviderJobTimeoutError,
    ProviderRateLimitError,
)
_WORKFLOW_PLACEHOLDER_KEYS = (
    "prompt",
    "negative_prompt",
    "model",
    "width",
    "height",
    "fps",
    "duration",
    "seed",
    "steps",
    "cfg",
)


class RemoteVideoGenerationProvider(VideoProviderInterface):
    """Submit video-generation jobs to a remote GPU backend.

    Parameters
    ----------
    config
        A ``VideoProviderConfig`` carrying ``base_url``, ``api_key``,
        ``default_model``, ``timeout_seconds``, ``max_retries`` and an
        ``extra`` dict that configures the backend (see
        :class:`RemoteBackendConfig`).
    """

    def __init__(
        self,
        config: object | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._config: RemoteBackendConfig = RemoteBackendConfig.from_provider_config(config)
        if not self._config.base_url:
            raise ProviderInfrastructureError(
                "remote provider requires REMOTE_BASE_URL (config.base_url)"
            )
        self._backend: RemoteBackend = backend_from_config(self._config)
        self._workflow_builder: WorkflowBuilder | None = None
        if self._config.workflow:
            self._workflow_builder = WorkflowBuilder.from_file(self._config.workflow)
        self._client: httpx.AsyncClient | None = client
        self._client_loop: asyncio.AbstractEventLoop | None = None
        self._owns_client = client is None
        if client is not None and self._config.auth_headers:
            client.headers.update(self._config.auth_headers)

    @property
    def backend_name(self) -> str:
        return self._backend.name

    # ── Loop-bound HTTP client (same pattern as WanComfyUIProvider) ──────

    def _http(self) -> httpx.AsyncClient:
        if self._client is None or (
            self._owns_client and self._client_loop is not asyncio.get_running_loop()
        ):
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    self._config.timeout_seconds,
                    connect=self._config.connect_timeout,
                ),
                headers=self._config.auth_headers,
            )
            self._client_loop = asyncio.get_running_loop()
        return self._client

    async def close(self) -> None:
        if self._client is None or not self._owns_client:
            return
        loop = asyncio.get_running_loop()
        if self._client_loop is loop:
            await self._client.aclose()
        self._client = None
        self._client_loop = None

    # ── Interface: capabilities / health ─────────────────────────────────

    async def get_capabilities(self) -> VideoProviderCapabilities:
        caps = await self._backend.capabilities(self._config)
        if self._config.capabilities_url:
            try:
                resp = await self._http().get(self._config.capabilities_url)
                resp.raise_for_status()
                caps = _merge_capabilities(caps, resp.json())
            except Exception as exc:  # noqa: BLE001 - capability probing is optional
                _LOG.warning("capabilities_url fetch failed: %s", exc)
        return caps

    async def health_check(self) -> HealthCheckResult:
        return await self._backend.health(self._http(), self._config)

    # ── Interface: lifecycle ─────────────────────────────────────────────

    async def generate_scene(
        self,
        request: VideoGenerationRequest,
    ) -> VideoJobHandle:
        workflow, inputs = self._build_payload(request)
        inputs = await self._upload_assets(request, inputs)

        _LOG.info(
            "remote.submit scene=%s backend=%s url=%s model=%s",
            request.scene_id,
            self._backend.name,
            self._config.base_url,
            request.model or self._config.model,
        )

        async def _attempt() -> str:
            return await self._backend.submit(
                self._http(),
                self._config,
                request,
                workflow,
                inputs,
            )

        job_id = await _with_retries(
            _attempt,
            max_retries=self._config.max_retries,
            label=f"submit scene={request.scene_id}",
        )
        return VideoJobHandle(
            provider=f"remote_{self._backend.name}",
            job_id=job_id,
            scene_id=request.scene_id,
        )

    async def check_status(
        self,
        handle: VideoJobHandle,
    ) -> VideoJobStatus:
        return await self._backend.status(self._http(), self._config, handle)

    async def cancel_generation(
        self,
        handle: VideoJobHandle,
    ) -> None:
        await self._backend.cancel(self._http(), self._config, handle)

    async def download_result(
        self,
        handle: VideoJobHandle,
        destination: str = "",
    ) -> str:
        status = await self.check_status(handle)
        if status.status is not VideoJobState.COMPLETE:
            raise ProviderInfrastructureError(
                f"cannot download job {handle.job_id}: state is {status.status.value}"
            )
        return await self._backend.download(
            self._http(), self._config, handle, status, destination,
        )

    async def subscribe_progress(
        self,
        handle: VideoJobHandle,
        **poll_kwargs: Any,
    ) -> AsyncIterator[VideoJobStatus]:
        ws_stream = await self._try_open_ws(handle)
        if ws_stream is not None:
            try:
                async for status in ws_stream:
                    yield status
                    if status.status in _TERMINAL_STATES:
                        return
            except Exception as exc:  # noqa: BLE001 - ws is best-effort
                _LOG.warning(
                    "remote.ws_progress_ended job=%s error=%s falling back to polling",
                    handle.job_id,
                    exc,
                )
        async for status in super().subscribe_progress(handle, **poll_kwargs):
            yield status

    async def queue_status(self) -> dict[str, Any]:
        return await self._backend.queue_status(self._http(), self._config)

    # ── Payload construction ─────────────────────────────────────────────

    def _build_payload(
        self,
        request: VideoGenerationRequest,
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Return ``(workflow, inputs)``.

        When a workflow template is configured, the request is mapped onto
        its placeholders (ComfyUI-style graph).  Otherwise a flat JSON
        ``inputs`` object is produced for generic / RunPod-style APIs.
        """
        inputs: dict[str, Any] = {
            "prompt": request.prompt,
            "negative_prompt": request.negative_prompt,
            "width": request.width,
            "height": request.height,
            "fps": request.fps,
            "duration": request.duration_seconds,
            "model": request.model or self._config.model,
        }
        if request.seed is not None:
            inputs["seed"] = request.seed
        if request.guidance_scale is not None:
            inputs["cfg"] = request.guidance_scale
        if request.inference_steps is not None:
            inputs["steps"] = request.inference_steps
        if request.lora:
            inputs["lora"] = request.lora
        if request.image_path:
            inputs["image"] = request.image_path
        if request.reference_image_path:
            inputs["reference_image"] = request.reference_image_path
        if request.reference_video_path:
            inputs["reference_video"] = request.reference_video_path

        if self._workflow_builder is None:
            return None, inputs

        values: dict[str, Any] = {}
        declared = set(self._workflow_builder.template.placeholders)
        for key in _WORKFLOW_PLACEHOLDER_KEYS:
            if key in declared and key in inputs:
                values[key] = inputs[key]
        if "duration" in declared and "fps" in inputs:
            values["duration"] = int(round(request.duration_seconds * request.fps))
        workflow = self._workflow_builder.build(values)
        return workflow, inputs

    async def _upload_assets(
        self,
        request: VideoGenerationRequest,
        inputs: dict[str, Any],
    ) -> dict[str, Any]:
        """Upload temporary assets referenced by the request.

        Each uploaded asset is recorded in the job inputs under a
        backend-appropriate field (e.g. ComfyUI image name, RunPod base64
        data URI).  Upload failures raise a typed infrastructure error.
        """
        assets: list[tuple[str, str]] = []
        if request.image_path:
            assets.append(("image", request.image_path))
        if request.reference_image_path:
            assets.append(("reference_image", request.reference_image_path))
        if request.reference_video_path:
            assets.append(("reference_video", request.reference_video_path))
        if request.lora and self._workflow_builder is None:
            assets.append(("lora", request.lora))

        for field_name, local_path in assets:
            ref = await self._backend.upload_file(
                self._http(), self._config, local_path, field_name,
            )
            inputs[field_name] = ref
            _LOG.info(
                "remote.upload scene=%s field=%s source=%s ref=%s",
                request.scene_id,
                field_name,
                local_path,
                ref,
            )
        return inputs

    # ── Websocket progress (best-effort, auto-reconnect) ─────────────────

    async def _try_open_ws(
        self,
        handle: VideoJobHandle,
    ) -> AsyncIterator[VideoJobStatus] | None:
        if not self._config.ws_enabled:
            return None
        url = self._backend.websocket_url(self._config, handle.job_id)
        if not url:
            return None
        try:
            import websockets
        except ImportError:
            return None
        ws = await self._connect_ws(url)
        if ws is None:
            return None
        return self._ws_stream(handle, url, ws)

    async def _connect_ws(self, url: str) -> Any:
        try:
            import websockets
        except ImportError:
            return None
        try:
            return await asyncio.wait_for(
                websockets.asyncio.client.connect(
                    url,
                    additional_headers=self._config.auth_headers,
                    open_timeout=5,
                ),
                timeout=8,
            )
        except Exception as exc:  # noqa: BLE001 - ws is best-effort
            _LOG.info("remote.ws_connect_failed url=%s error=%s", url, exc)
            return None

    async def _ws_stream(
        self,
        handle: VideoJobHandle,
        url: str,
        ws: Any,
    ) -> AsyncIterator[VideoJobStatus]:
        reconnect_attempts = 0
        try:
            while True:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=30)
                except Exception:  # noqa: BLE001 - stream interruption
                    reconnect_attempts += 1
                    if reconnect_attempts > 3:
                        break
                    new_ws = await self._connect_ws(url)
                    if new_ws is None:
                        break
                    await self._safe_close(ws)
                    ws = new_ws
                    continue
                status = _parse_ws_message(handle, raw)
                if status is not None:
                    reconnect_attempts = 0
                    yield status
                    if status.status in _TERMINAL_STATES:
                        return
        finally:
            await self._safe_close(ws)

    @staticmethod
    async def _safe_close(ws: Any) -> None:
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass


# ── Module-level helpers ───────────────────────────────────────────────────


async def _with_retries(
    coro: Any,
    *,
    max_retries: int,
    label: str,
) -> Any:
    """Run ``coro`` with exponential backoff on retryable errors."""
    from app.providers._retry import backoff_delay

    attempt = 0
    while True:
        try:
            return await coro()
        except _RETRYABLE as exc:
            attempt += 1
            if attempt > max_retries:
                raise ProviderInfrastructureError(
                    f"{label} failed after {max_retries} retries: {exc}"
                ) from exc
            _LOG.warning(
                "%s attempt=%d retrying in %ss error=%s",
                label, attempt, 2 ** attempt, exc,
            )
            await backoff_delay(attempt, base=1.0, max_delay=30.0)


def _parse_ws_message(handle: VideoJobHandle, raw: Any) -> VideoJobStatus | None:
    """Translate a websocket frame into a :class:`VideoJobStatus` (or None)."""
    import json

    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None

    msg_type = data.get("type")
    if msg_type == "execution_error":
        message = str(data.get("data", {}).get("message") or "execution error")
        return VideoJobStatus(
            handle=handle,
            status=VideoJobState.FAILED,
            progress=0.0,
            error=message,
        )
    if msg_type == "progress":
        value = data.get("data", {}).get("value")
        maximum = data.get("data", {}).get("max")
        progress = 0.5
        if isinstance(value, (int, float)) and isinstance(maximum, (int, float)) and maximum:
            progress = max(0.0, min(float(value) / float(maximum), 1.0))
        return VideoJobStatus(
            handle=handle, status=VideoJobState.PROCESSING, progress=progress,
        )

    status = data.get("status")
    if isinstance(status, str):
        upper = status.upper()
        if upper in ("COMPLETED", "SUCCEEDED", "DONE"):
            return VideoJobStatus(handle=handle, status=VideoJobState.COMPLETE, progress=1.0)
        if upper in ("FAILED", "ERROR"):
            return VideoJobStatus(
                handle=handle, status=VideoJobState.FAILED,
                error=str(data.get("error") or "job failed"),
            )
        if upper in ("CANCELLED", "CANCELED"):
            return VideoJobStatus(handle=handle, status=VideoJobState.CANCELLED)
        if upper in ("RUNNING", "IN_PROGRESS", "PROCESSING"):
            return VideoJobStatus(handle=handle, status=VideoJobState.PROCESSING, progress=0.5)
        if upper in ("QUEUED", "IN_QUEUE", "PENDING"):
            return VideoJobStatus(handle=handle, status=VideoJobState.QUEUED, progress=0.0)

    if isinstance(data.get("progress"), (int, float)):
        return VideoJobStatus(
            handle=handle,
            status=VideoJobState.PROCESSING,
            progress=max(0.0, min(float(data["progress"]), 1.0)),
        )
    return None


def _merge_capabilities(
    base: VideoProviderCapabilities,
    remote: dict[str, Any],
) -> VideoProviderCapabilities:
    merged = dict(remote)
    kwargs: dict[str, Any] = {"provider_name": base.provider_name}
    for field in (
        "supported_formats", "max_resolution", "min_resolution",
        "max_duration_seconds", "min_duration_seconds", "supported_fps",
        "supports_text_to_video", "supports_image_to_video",
        "supports_negative_prompt", "supports_shorts", "supports_long_form",
        "max_concurrent_jobs", "tier", "models",
    ):
        value = merged.pop(field, getattr(base, field, None))
        if value is not None:
            kwargs[field] = value
    for extra_field, value in merged.items():
        if hasattr(base, extra_field) and value is not None:
            kwargs[extra_field] = value
    return VideoProviderCapabilities(**kwargs)
