"""HTTP backends for :class:`RemoteVideoGenerationProvider`.

Each backend adapts a *different* GPU execution surface to the same
lifecycle contract (submit → poll → cancel → download), so the pipeline
only ever talks to one ``VideoProviderInterface``.

Backends
--------
* :class:`ComfyUIBackend`  — local or remote ComfyUI (``/prompt``,
  ``/history``, ``/queue``, ``/view``, ``/interrupt``, ``/system_stats``,
  optional WS progress on ``/ws``).
* :class:`RunPodBackend`   — RunPod serverless-style JSON API
  (``POST /run`` → ``id``, ``GET /status/{id}``, ``POST /cancel/{id}``).
* :class:`GenericHTTPBackend` — fully config-driven adapter for any
  JSON HTTP GPU backend (Vast.ai, Modal, self-hosted workers, …).
"""

from __future__ import annotations

import base64
import logging
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import httpx

from app.providers.exceptions import (
    ProviderGenerationError,
    ProviderInfrastructureError,
    ProviderInvalidRequestError,
    ProviderRateLimitError,
)
from app.providers.models import (
    HealthCheckResult,
    VideoGenerationResult,
    VideoJobHandle,
    VideoJobState,
    VideoJobStatus,
    VideoProviderCapabilities,
)
from app.providers.remote.config import RemoteBackendConfig

_LOG = logging.getLogger("app.providers.remote.backends")

_DEFAULT_CAPABILITIES: dict[str, Any] = {
    "supported_formats": ("mp4",),
    "max_resolution": (1920, 1080),
    "min_resolution": (384, 384),
    "max_duration_seconds": 30,
    "min_duration_seconds": 2,
    "supported_fps": (8, 12, 15, 16, 24, 30),
    "supports_text_to_video": True,
    "supports_image_to_video": False,
    "supports_negative_prompt": True,
    "supports_shorts": True,
    "supports_long_form": False,
    "max_concurrent_jobs": 1,
}


def _get_path(obj: Any, path: str | None) -> Any:
    """Read a dotted ``a.b.c`` path from a JSON object, or ``None``."""
    if not path:
        return None
    current: Any = obj
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _first_of(obj: Any, paths: tuple[str, ...]) -> Any:
    for path in paths:
        value = _get_path(obj, path)
        if value is not None:
            return value
    return None


def _raise_for_http_status(resp: httpx.Response, context: str) -> None:
    """Translate an HTTP error response into a typed provider exception."""
    if resp.is_success:
        return
    status = resp.status_code
    detail = resp.text[:400] or f"HTTP {status}"
    if status == 429:
        raise ProviderRateLimitError(f"{context}: {detail}")
    if status in (400, 422):
        raise ProviderInvalidRequestError(f"{context}: {detail}")
    if status in (401, 403):
        raise ProviderInfrastructureError(
            f"authentication/authorization failed for {context}: {detail}"
        )
    if status // 100 == 5:
        raise ProviderInfrastructureError(f"{context}: {detail}")
    raise ProviderGenerationError(f"{context}: HTTP {status} {detail}")


def _raise_for_request_error(exc: httpx.RequestError, context: str) -> None:
    raise ProviderInfrastructureError(f"{context}: {exc}") from exc


def _new_job_status(
    handle: VideoJobHandle,
    state: VideoJobState,
    *,
    progress: float = 0.0,
    error: str | None = None,
    result: VideoGenerationResult | None = None,
) -> VideoJobStatus:
    return VideoJobStatus(
        handle=handle,
        status=state,
        progress=progress,
        result=result,
        error=error,
    )


class RemoteBackend(ABC):
    """Lifecycle contract every remote backend implements."""

    name = "remote"

    @abstractmethod
    async def capabilities(self, config: RemoteBackendConfig) -> VideoProviderCapabilities: ...

    @abstractmethod
    async def health(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
    ) -> HealthCheckResult: ...

    @abstractmethod
    async def submit(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        request: Any,
        workflow: dict[str, Any] | None,
        inputs: dict[str, Any],
    ) -> str: ...

    @abstractmethod
    async def status(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        handle: VideoJobHandle,
    ) -> VideoJobStatus: ...

    @abstractmethod
    async def cancel(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        handle: VideoJobHandle,
    ) -> None: ...

    @abstractmethod
    async def download(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        handle: VideoJobHandle,
        status: VideoJobStatus,
        destination: str,
    ) -> str: ...

    async def upload_file(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        local_path: str,
        field_name: str,
    ) -> str:
        """Upload a temporary asset (image / video / LoRA) for this job.

        Default: embed the file as a base64 data URI — works for any
        backend that accepts inline file payloads.  Backends with a
        native upload endpoint override this.
        """
        return f"data:application/octet-stream;base64,{_encode_base64(local_path)}"

    async def queue_status(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
    ) -> dict[str, Any]:
        return {}

    def websocket_url(
        self,
        config: RemoteBackendConfig,
        job_id: str,
    ) -> str | None:
        return None

    async def close(self) -> None:
        return None


def _encode_base64(local_path: str) -> str:
    data = Path(local_path).read_bytes()
    return base64.b64encode(data).decode("ascii")


# ── ComfyUI ────────────────────────────────────────────────────────────────


class ComfyUIBackend(RemoteBackend):
    """Local or remote ComfyUI (the native ComfyUI HTTP API)."""

    name = "comfyui"

    async def capabilities(self, config: RemoteBackendConfig) -> VideoProviderCapabilities:
        caps = dict(_DEFAULT_CAPABILITIES)
        caps.update(config.capabilities)
        return VideoProviderCapabilities(
            provider_name="remote_comfyui",
            models=(config.model,) if config.model else (),
            **caps,
        )

    async def health(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
    ) -> HealthCheckResult:
        try:
            resp = await client.get(f"{config.base_url}/system_stats")
            resp.raise_for_status()
            return HealthCheckResult(healthy=True)
        except Exception as exc:  # noqa: BLE001 - any failure ⇒ unhealthy
            return HealthCheckResult(
                healthy=False,
                error=f"ComfyUI unreachable at {config.base_url}: {exc}",
            )

    async def submit(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        request: Any,
        workflow: dict[str, Any] | None,
        inputs: dict[str, Any],
    ) -> str:
        if workflow is None:
            raise ProviderGenerationError(
                "ComfyUI backend requires a workflow template (WORKFLOW=)"
            )
        try:
            resp = await client.post(
                f"{config.base_url}/prompt",
                json={"prompt": workflow},
            )
        except httpx.RequestError as exc:
            _raise_for_request_error(exc, "comfyui submit")
        _raise_for_http_status(resp, "comfyui submit")
        body = resp.json()
        prompt_id = _get_path(body, "prompt_id")
        if not prompt_id:
            raise ProviderGenerationError(
                f"ComfyUI submit returned no prompt_id: {body}"
            )
        return str(prompt_id)

    async def status(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        handle: VideoJobHandle,
    ) -> VideoJobStatus:
        try:
            resp = await client.get(f"{config.base_url}/history/{handle.job_id}")
            resp.raise_for_status()
        except httpx.HTTPStatusError:
            history: dict[str, Any] = {}
        except httpx.RequestError as exc:
            _raise_for_request_error(exc, f"comfyui status {handle.job_id}")
        else:
            history = resp.json()

        record = history.get(handle.job_id)
        if record is not None:
            status_info = record.get("status", {}) or {}
            if status_info.get("completed"):
                return _new_job_status(
                    handle,
                    VideoJobState.COMPLETE,
                    progress=1.0,
                    result=VideoGenerationResult(
                        scene_id=handle.scene_id,
                        output_path="",
                        duration_frames=0,
                        format="mp4",
                        metadata={"comfyui_prompt_id": handle.job_id},
                        provider_job_id=handle.job_id,
                    ),
                )
            error_msg = (
                status_info.get("error_message")
                or record.get("error")
                or ""
            )
            if error_msg:
                return _new_job_status(
                    handle, VideoJobState.FAILED, error=error_msg,
                )

        try:
            q_resp = await client.get(f"{config.base_url}/queue")
            q_resp.raise_for_status()
        except httpx.RequestError:
            return _new_job_status(handle, VideoJobState.PROCESSING, progress=0.5)
        queue_data = q_resp.json()
        running = queue_data.get("queue_running", [])
        pending = queue_data.get("queue_pending", [])
        if any(e.get("prompt_id") == handle.job_id for e in running):
            return _new_job_status(handle, VideoJobState.PROCESSING, progress=0.5)
        if any(e.get("prompt_id") == handle.job_id for e in pending):
            return _new_job_status(handle, VideoJobState.QUEUED, progress=0.0)
        return _new_job_status(handle, VideoJobState.PROCESSING, progress=0.5)

    async def cancel(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        handle: VideoJobHandle,
    ) -> None:
        try:
            resp = await client.post(
                f"{config.base_url}/interrupt",
                json={"prompt_id": handle.job_id},
            )
            resp.raise_for_status()
        except Exception as exc:  # noqa: BLE001 - cancellation is best-effort
            _LOG.warning(
                "comfyui.cancel_failed job=%s error=%s", handle.job_id, exc,
            )

    async def download(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        handle: VideoJobHandle,
        status: VideoJobStatus,
        destination: str,
    ) -> str:
        result = status.result
        record = {}
        if result is not None:
            record = result.metadata or {}
        try:
            resp = await client.get(f"{config.base_url}/history/{handle.job_id}")
        except httpx.RequestError as exc:
            _raise_for_request_error(exc, f"comfyui download {handle.job_id}")
        _raise_for_http_status(resp, f"comfyui download {handle.job_id}")
        history = resp.json()
        entry = history.get(handle.job_id) or {}
        outputs = entry.get("outputs", {}) or {}
        filename, subfolder, file_type = _find_comfyui_output(outputs)
        if not filename:
            raise ProviderGenerationError(
                f"ComfyUI job {handle.job_id} completed but no video output found"
            )

        dest_dir = Path(destination)
        dest_dir.mkdir(parents=True, exist_ok=True)
        local_path = str(dest_dir / filename)
        params: dict[str, str] = {"filename": filename, "type": file_type or "output"}
        if subfolder:
            params["subfolder"] = subfolder
        try:
            dl = await client.get(f"{config.base_url}/view", params=params)
            dl.raise_for_status()
            Path(local_path).write_bytes(dl.content)
        except httpx.HTTPStatusError:
            _fallback_comfyui_local_copy(filename, subfolder, local_path)
        except httpx.RequestError as exc:
            _raise_for_request_error(exc, f"comfyui view download {handle.job_id}")
        return local_path

    async def upload_file(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        local_path: str,
        field_name: str,
    ) -> str:
        path = Path(local_path)
        files = {"image": (path.name, path.read_bytes())}
        try:
            resp = await client.post(
                config.upload_url or f"{config.base_url}/upload/image",
                files=files,
            )
        except httpx.RequestError as exc:
            _raise_for_request_error(exc, "comfyui upload")
        _raise_for_http_status(resp, "comfyui upload")
        body = resp.json()
        name = _get_path(body, "name") or path.name
        return str(name)

    def websocket_url(
        self,
        config: RemoteBackendConfig,
        job_id: str,
    ) -> str | None:
        return config.websocket_url or _ws_url_for(config.base_url, "/ws")

    async def queue_status(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
    ) -> dict[str, Any]:
        try:
            resp = await client.get(f"{config.base_url}/queue")
            resp.raise_for_status()
        except httpx.RequestError as exc:
            _raise_for_request_error(exc, "comfyui queue")
        return resp.json()


def _find_comfyui_output(outputs: dict[str, Any]) -> tuple[str | None, str, str]:
    for node_id, node_output in outputs.items():
        vid = node_output.get("video")
        if vid is not None:
            entry = vid if isinstance(vid, dict) else (vid[0] if isinstance(vid, list) and vid else None)
            if entry:
                return (
                    entry.get("filename"),
                    entry.get("subfolder", ""),
                    entry.get("type", "output"),
                )
        images = node_output.get("images") or []
        for img in images:
            if isinstance(img, dict):
                fname = img.get("filename", "") or ""
                if fname.lower().endswith((".mp4", ".webm", ".gif")):
                    return (fname, img.get("subfolder", ""), img.get("type", "output"))
    for node_id, node_output in outputs.items():
        images = node_output.get("images") or []
        for img in images:
            if isinstance(img, dict):
                fname = img.get("filename", "") or ""
                if fname:
                    return (fname, img.get("subfolder", ""), img.get("type", "output"))
    return (None, "", "")


def _fallback_comfyui_local_copy(
    filename: str,
    subfolder: str,
    local_path: str,
) -> str:
    import shutil

    for base in (Path.home() / "ComfyUI" / "output", Path("/workspace/ComfyUI/output")):
        src = base / subfolder / filename if subfolder else base / filename
        if src.is_file():
            shutil.copy2(str(src), local_path)
            return local_path
    raise ProviderGenerationError(
        f"Cannot download {filename}: /view failed and no local ComfyUI output dir"
    )


def _ws_url_for(base_url: str, path: str) -> str:
    host = base_url.replace("http://", "ws://", 1).replace("https://", "wss://", 1)
    return f"{host}{path}"


# ── RunPod / serverless-style ──────────────────────────────────────────────


class RunPodBackend(RemoteBackend):
    """RunPod serverless-style JSON task API.

    ``POST /run`` returns ``{"id": ...}``; ``GET /status/{id}`` returns
    ``{"status": "IN_QUEUE"|"IN_PROGRESS"|"COMPLETED"|"FAILED"|"CANCELLED",
    "output": ..., "queue_position": n}``; ``POST /cancel/{id}`` cancels.
    """

    name = "runpod"

    _STATUS_RUNNING = ("IN_PROGRESS", "RUNNING", "PROCESSING")
    _STATUS_QUEUED = ("IN_QUEUE", "QUEUED", "PENDING")
    _STATUS_COMPLETE = ("COMPLETED", "SUCCEEDED", "DONE")
    _STATUS_FAILED = ("FAILED", "ERROR")
    _STATUS_CANCELLED = ("CANCELLED", "CANCELED", "KILLED")

    async def capabilities(self, config: RemoteBackendConfig) -> VideoProviderCapabilities:
        caps = dict(_DEFAULT_CAPABILITIES)
        caps["tier"] = "cloud_api"
        caps.update(config.capabilities)
        return VideoProviderCapabilities(
            provider_name="remote_runpod",
            models=(config.model,) if config.model else (),
            **caps,
        )

    async def health(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
    ) -> HealthCheckResult:
        try:
            resp = await client.get(config.base_url or f"{config.base_url}/health")
            resp.raise_for_status()
            return HealthCheckResult(healthy=True)
        except httpx.HTTPStatusError:
            # Endpoint reachable even if /health 404s.
            return HealthCheckResult(healthy=True)
        except Exception as exc:  # noqa: BLE001
            return HealthCheckResult(
                healthy=False,
                error=f"RunPod endpoint unreachable at {config.base_url}: {exc}",
            )

    async def submit(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        request: Any,
        workflow: dict[str, Any] | None,
        inputs: dict[str, Any],
    ) -> str:
        payload: dict[str, Any] = {"input": inputs}
        if config.webhook_url:
            payload["webhook"] = config.webhook_url
        try:
            resp = await client.post(f"{config.base_url}/run", json=payload)
        except httpx.RequestError as exc:
            _raise_for_request_error(exc, "runpod submit")
        _raise_for_http_status(resp, "runpod submit")
        body = resp.json()
        job_id = _first_of(body, ("id", "job_id", "run_id"))
        if not job_id:
            raise ProviderGenerationError(f"RunPod submit returned no id: {body}")
        return str(job_id)

    async def status(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        handle: VideoJobHandle,
    ) -> VideoJobStatus:
        try:
            resp = await client.get(f"{config.base_url}/status/{handle.job_id}")
        except httpx.RequestError as exc:
            _raise_for_request_error(exc, f"runpod status {handle.job_id}")
        _raise_for_http_status(resp, f"runpod status {handle.job_id}")
        body = resp.json()
        raw = str(body.get("status", "")).upper()
        queue_position = body.get("queue_position")
        progress = 0.0
        if isinstance(queue_position, (int, float)):
            progress = max(0.0, min(1.0 - queue_position / 100.0, 0.9))
        elif raw in self._STATUS_RUNNING:
            progress = 0.5

        if raw in self._STATUS_COMPLETE:
            result = _result_from_output(
                body.get("output"),
                scene_id=handle.scene_id,
                job_id=handle.job_id,
                provider="remote_runpod",
            )
            return _new_job_status(
                handle, VideoJobState.COMPLETE, progress=1.0, result=result,
            )
        if raw in self._STATUS_FAILED:
            return _new_job_status(
                handle,
                VideoJobState.FAILED,
                error=str(body.get("error") or body.get("output") or "job failed"),
            )
        if raw in self._STATUS_CANCELLED:
            return _new_job_status(handle, VideoJobState.CANCELLED)
        if raw in self._STATUS_RUNNING:
            return _new_job_status(handle, VideoJobState.PROCESSING, progress=progress)
        return _new_job_status(handle, VideoJobState.QUEUED, progress=progress)

    async def cancel(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        handle: VideoJobHandle,
    ) -> None:
        try:
            resp = await client.post(f"{config.base_url}/cancel/{handle.job_id}")
            resp.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("runpod.cancel_failed job=%s error=%s", handle.job_id, exc)

    async def download(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        handle: VideoJobHandle,
        status: VideoJobStatus,
        destination: str,
    ) -> str:
        if status.result is None:
            raise ProviderGenerationError(
                f"RunPod job {handle.job_id} has no output to download"
            )
        output = status.result.metadata.get("raw_output")
        return await _download_from_output(
            client, output, destination, handle.job_id,
        )

    async def queue_status(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
    ) -> dict[str, Any]:
        try:
            resp = await client.get(f"{config.base_url}/queue")
            resp.raise_for_status()
        except httpx.RequestError as exc:
            _raise_for_request_error(exc, "runpod queue")
        return resp.json()


def _result_from_output(
    output: Any,
    *,
    scene_id: str,
    job_id: str,
    provider: str,
) -> VideoGenerationResult:
    return VideoGenerationResult(
        scene_id=scene_id,
        output_path="",
        duration_frames=0,
        format="mp4",
        metadata={"raw_output": output, "provider_job_id": job_id},
        provider_job_id=job_id,
    )


async def _download_from_output(
    client: httpx.AsyncClient,
    output: Any,
    destination: str,
    job_id: str,
) -> str:
    dest_dir = Path(destination)
    dest_dir.mkdir(parents=True, exist_ok=True)

    url = _extract_output_url(output)
    if url:
        try:
            resp = await client.get(url)
        except httpx.RequestError as exc:
            _raise_for_request_error(exc, f"download output for {job_id}")
        _raise_for_http_status(resp, f"download output for {job_id}")
        filename = Path(url.split("?")[0]).name or f"{job_id}.mp4"
        local_path = str(dest_dir / filename)
        Path(local_path).write_bytes(resp.content)
        return local_path

    raw = _extract_output_base64(output)
    if raw:
        data = base64.b64decode(raw)
        local_path = str(dest_dir / f"{job_id}.mp4")
        Path(local_path).write_bytes(data)
        return local_path

    raise ProviderGenerationError(
        f"RunPod job {job_id} output contained no downloadable video: {str(output)[:300]}"
    )


def _extract_output_url(output: Any) -> str | None:
    if isinstance(output, str):
        return output if output.startswith("http") else None
    if isinstance(output, list):
        for item in output:
            url = _extract_output_url(item)
            if url:
                return url
        return None
    if isinstance(output, dict):
        for key in ("url", "video_url", "file_url", "link"):
            value = output.get(key)
            if isinstance(value, str) and value.startswith("http"):
                return value
        return None
    return None


def _extract_output_base64(output: Any) -> str | None:
    if isinstance(output, str) and output.startswith(("base64,", "/9j", "AAAA")):
        return output.removeprefix("base64,")
    if isinstance(output, list):
        for item in output:
            raw = _extract_output_base64(item)
            if raw:
                return raw
        return None
    if isinstance(output, dict):
        for key in ("base64", "video_base64", "data"):
            value = output.get(key)
            if isinstance(value, str) and value:
                return value.removeprefix("base64,")
        return None
    return None


# ── Generic config-driven backend ──────────────────────────────────────────


class GenericHTTPBackend(RemoteBackend):
    """Fully config-driven adapter for any JSON HTTP GPU backend.

    The endpoint map lives in ``RemoteBackendConfig.extra``::

        submit_path            default "/run"
        submit_input_key       default "input"
        submit_id_path         default "id"
        status_path            default "/status/{job_id}"
        status_field           default "status"
        status_queued          comma list of queued values (default "QUEUED,IN_QUEUE,PENDING")
        status_running         comma list of running values (default "RUNNING,IN_PROGRESS,PROCESSING")
        status_complete        comma list of complete values (default "COMPLETED,SUCCEEDED,DONE")
        status_failed          comma list of failed values (default "FAILED,ERROR")
        status_cancelled       comma list of cancelled values (default "CANCELLED,CANCELED,KILLED")
        status_progress_path   dotted path to a 0..1 progress value (default "progress")
        status_result_path     dotted path to the result payload (default "output")
        status_error_path      dotted path to the error message (default "error")
        cancel_path            default "/cancel/{job_id}"
        download_url_path      dotted path to the result video URL (default "url")
        download_base64_path   dotted path to a base64 video payload
        health_path            default "/health"

    Values like ``submit_path``/``status_path``/``cancel_path`` may contain
    a ``{job_id}`` placeholder.  Everything else (auth header/scheme,
    API key, timeouts) is shared via :class:`RemoteBackendConfig`.
    """

    name = "generic"

    def _extra(self, config: RemoteBackendConfig) -> dict[str, Any]:
        return config.extra

    async def capabilities(self, config: RemoteBackendConfig) -> VideoProviderCapabilities:
        caps = dict(_DEFAULT_CAPABILITIES)
        caps["tier"] = "cloud_api"
        caps.update(config.capabilities)
        return VideoProviderCapabilities(
            provider_name="remote_generic",
            models=(config.model,) if config.model else (),
            **caps,
        )

    async def health(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
    ) -> HealthCheckResult:
        path = self._extra(config).get("health_path", "/health")
        try:
            resp = await client.get(f"{config.base_url}{path}")
            resp.raise_for_status()
            return HealthCheckResult(healthy=True)
        except httpx.HTTPStatusError:
            return HealthCheckResult(healthy=True)
        except Exception as exc:  # noqa: BLE001
            return HealthCheckResult(
                healthy=False,
                error=f"generic endpoint unreachable at {config.base_url}: {exc}",
            )

    async def submit(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        request: Any,
        workflow: dict[str, Any] | None,
        inputs: dict[str, Any],
    ) -> str:
        ex = self._extra(config)
        path = str(ex.get("submit_path", "/run"))
        input_key = str(ex.get("submit_input_key", "input"))
        payload = inputs if not input_key else {input_key: inputs}
        try:
            resp = await client.post(f"{config.base_url}{path}", json=payload)
        except httpx.RequestError as exc:
            _raise_for_request_error(exc, "generic submit")
        _raise_for_http_status(resp, "generic submit")
        body = resp.json()
        job_id = _get_path(body, str(ex.get("submit_id_path", "id")))
        if not job_id:
            job_id = _first_of(body, ("id", "job_id", "run_id"))
        if not job_id:
            raise ProviderGenerationError(f"generic submit returned no id: {body}")
        return str(job_id)

    async def status(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        handle: VideoJobHandle,
    ) -> VideoJobStatus:
        ex = self._extra(config)
        path = str(ex.get("status_path", "/status/{job_id}")).format(
            job_id=handle.job_id
        )
        try:
            resp = await client.get(f"{config.base_url}{path}")
        except httpx.RequestError as exc:
            _raise_for_request_error(exc, f"generic status {handle.job_id}")
        _raise_for_http_status(resp, f"generic status {handle.job_id}")
        body = resp.json()

        raw = str(_get_path(body, str(ex.get("status_field", "status"))) or "").upper()
        complete = _csv(ex.get("status_complete", "COMPLETED,SUCCEEDED,DONE"))
        failed = _csv(ex.get("status_failed", "FAILED,ERROR"))
        cancelled = _csv(ex.get("status_cancelled", "CANCELLED,CANCELED,KILLED"))
        running = _csv(ex.get("status_running", "RUNNING,IN_PROGRESS,PROCESSING"))
        queued = _csv(ex.get("status_queued", "QUEUED,IN_QUEUE,PENDING"))

        progress = float(_get_path(body, str(ex.get("status_progress_path", "progress"))) or 0.0)
        progress = max(0.0, min(progress, 1.0))

        if raw in complete:
            result_payload = _get_path(body, str(ex.get("status_result_path", "output")))
            result = _result_from_output(
                result_payload,
                scene_id=handle.scene_id,
                job_id=handle.job_id,
                provider="remote_generic",
            )
            return _new_job_status(
                handle, VideoJobState.COMPLETE, progress=1.0, result=result,
            )
        if raw in failed:
            error = str(
                _get_path(body, str(ex.get("status_error_path", "error"))) or "job failed"
            )
            return _new_job_status(handle, VideoJobState.FAILED, error=error)
        if raw in cancelled:
            return _new_job_status(handle, VideoJobState.CANCELLED)
        if raw in running:
            return _new_job_status(handle, VideoJobState.PROCESSING, progress=progress)
        if raw in queued:
            return _new_job_status(handle, VideoJobState.QUEUED, progress=progress)
        return _new_job_status(handle, VideoJobState.PROCESSING, progress=progress)

    async def cancel(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        handle: VideoJobHandle,
    ) -> None:
        ex = self._extra(config)
        path = str(ex.get("cancel_path", "/cancel/{job_id}")).format(
            job_id=handle.job_id
        )
        try:
            resp = await client.post(f"{config.base_url}{path}")
            resp.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("generic.cancel_failed job=%s error=%s", handle.job_id, exc)

    async def download(
        self,
        client: httpx.AsyncClient,
        config: RemoteBackendConfig,
        handle: VideoJobHandle,
        status: VideoJobStatus,
        destination: str,
    ) -> str:
        ex = self._extra(config)
        if status.result is None:
            raise ProviderGenerationError(
                f"generic job {handle.job_id} has no output to download"
            )
        output = status.result.metadata.get("raw_output")
        url = _get_path(output, str(ex.get("download_url_path", "url"))) if isinstance(output, dict) else None
        if isinstance(url, str) and url.startswith("http"):
            try:
                resp = await client.get(url)
            except httpx.RequestError as exc:
                _raise_for_request_error(exc, f"download output for {handle.job_id}")
            _raise_for_http_status(resp, f"download output for {handle.job_id}")
            dest_dir = Path(destination)
            dest_dir.mkdir(parents=True, exist_ok=True)
            local = str(dest_dir / f"{handle.job_id}.mp4")
            Path(local).write_bytes(resp.content)
            return local
        raw = _get_path(output, str(ex.get("download_base64_path", "base64"))) if isinstance(output, dict) else None
        if isinstance(raw, str) and raw:
            dest_dir = Path(destination)
            dest_dir.mkdir(parents=True, exist_ok=True)
            local = str(dest_dir / f"{handle.job_id}.mp4")
            Path(local).write_bytes(base64.b64decode(raw.removeprefix("base64,")))
            return local
        return await _download_from_output(
            client, output, destination, handle.job_id,
        )


def _csv(value: str) -> set[str]:
    return {item.strip().upper() for item in str(value).split(",") if item.strip()}


# ── Factory ────────────────────────────────────────────────────────────────


def backend_from_config(config: RemoteBackendConfig) -> RemoteBackend:
    """Instantiate the backend named by ``config.backend``."""
    by_name: dict[str, type[RemoteBackend]] = {
        "comfyui": ComfyUIBackend,
        "runpod": RunPodBackend,
        "vast": GenericHTTPBackend,
        "modal": GenericHTTPBackend,
        "generic": GenericHTTPBackend,
    }
    cls = by_name.get(config.backend.lower())
    if cls is None:
        raise ProviderInfrastructureError(
            f"unknown remote backend {config.backend!r} "
            f"(expected one of: {', '.join(sorted(by_name))})"
        )
    return cls()
