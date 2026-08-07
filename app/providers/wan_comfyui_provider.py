from __future__ import annotations

import logging
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

from app.providers.exceptions import (
    ProviderContentModeratedError,
    ProviderGenerationError,
    ProviderInvalidRequestError,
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
from app.providers.wan_workflow_builder import WanWorkflowBuilder
from app.providers.workflow import WorkflowBuilder

_LOG = logging.getLogger("app.providers.wan_comfyui")

# Regex patterns for content-policy rejections in ComfyUI error messages.
_CONTENT_MODERATION_PATTERNS = (
    re.compile(r"content.*policy", re.IGNORECASE),
    re.compile(r"safety.*check", re.IGNORECASE),
    re.compile(r"moderat", re.IGNORECASE),
    re.compile(r"\bnsfw\b", re.IGNORECASE),
    re.compile(r"blocked.*prompt", re.IGNORECASE),
    re.compile(r"inappropriate", re.IGNORECASE),
    re.compile(r"violates.*policy", re.IGNORECASE),
    re.compile(r"rejected.*prompt", re.IGNORECASE),
)


class WanComfyUIProvider(VideoProviderInterface):
    """Wan 2.x video generation via the ComfyUI REST API.

    Architecture
    ------------
    ``generate_scene``
        POST /prompt      → returns ComfyUI ``prompt_id`` as job handle.
    ``check_status``
        GET /history/{id} → completed / failed.
        GET /queue        → distinguishes QUEUED vs PROCESSING.
    ``download_result``
        GET /view         → saves output video to local filesystem.
    ``cancel_generation``
        POST /interrupt   → aborts the running prompt.

    Error translation
    -----------------
    HTTP 400 / 422      → :exc:`ProviderInvalidRequestError`
    HTTP 429            → :exc:`ProviderRateLimitError`
    Content-mod flags   → :exc:`ProviderContentModeratedError`
    HTTP 5xx / network  → :exc:`ProviderGenerationError` / :exc:`VideoProviderError`
    """

    def __init__(
        self,
        config: object | None = None,
        client: httpx.AsyncClient | None = None,
        workflow_builder: WanWorkflowBuilder | None = None,
    ) -> None:
        if config is None:
            base_url = "http://127.0.0.1:8188"
            timeout_s = 300.0
            default_model = "Wan2.1-T2V-14B_fp16.safetensors"
            builder = workflow_builder or WanWorkflowBuilder.default()
            output_dir: str | None = None
        elif hasattr(config, "base_url"):
            base_url = config.base_url or "http://127.0.0.1:8188"
            timeout_s = getattr(config, "timeout_seconds", 300.0) or 300.0
            default_model = (
                getattr(config, "default_model", None)
                or "Wan2.1-T2V-14B_fp16.safetensors"
            )
            extra: dict[str, Any] = getattr(config, "extra", {}) or {}
            builder = workflow_builder or _builder_from_extra(extra)
            output_dir = extra.get("output_dir")
        else:
            base_url = "http://127.0.0.1:8188"
            timeout_s = 300.0
            default_model = "Wan2.1-T2V-14B_fp16.safetensors"
            builder = workflow_builder or WanWorkflowBuilder.default()
            output_dir = None

        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_s
        self._default_model = default_model
        self._builder = builder
        self._output_dir = output_dir
        self._client = client
        self._client_loop = None
        self._owns_client = client is None

    def _http(self) -> httpx.AsyncClient:
        """Return an ``AsyncClient`` bound to the *current* event loop.

        When an explicit client is injected (tests, callers that manage
        their own transport) it is returned as-is. Otherwise the provider
        lazily creates its own client on first use and transparently
        recreates it when the running event loop changes — so the same
        provider instance is safe to drive from repeated ``asyncio.run``
        calls (e.g. a health check followed by generation).
        """
        import asyncio

        if not self._owns_client:
            return self._client
        loop = asyncio.get_running_loop()
        if self._client is None or self._client_loop is not loop:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout, connect=10.0),
            )
            self._client_loop = loop
        return self._client

    # ── Public interface ─────────────────────────────────────────────────

    async def generate_scene(
        self,
        request: VideoGenerationRequest,
    ) -> VideoJobHandle:
        workflow = self._builder.build(
            request,
            default_model=self._default_model,
        )
        payload = {"prompt": workflow}
        
        # Log the exact JSON request being sent
        import json
        request_json = json.dumps(payload, indent=2)
        _LOG.info(f"WAN_COMFYUI_REQUEST: {request_json}")
        print(f"WAN_COMFYUI_REQUEST: {request_json}")  # Also print to stdout as requested

        try:
            resp = await self._http().post(
                f"{self._base_url}/prompt",
                json=payload,
            )
        except httpx.RequestError as exc:
            raise VideoProviderError(
                f"ComfyUI connection error for {request.scene_id}: {exc}"
            ) from exc

        # Log the HTTP response
        response_status = resp.status_code
        response_text = resp.text
        _LOG.info(f"WAN_COMFYUI_RESPONSE_STATUS: {response_status}")
        _LOG.info(f"WAN_COMFYUI_RESPONSE_BODY: {response_text}")
        print(f"WAN_COMFYUI_RESPONSE_STATUS: {response_status}")  # Also print to stdout
        print(f"WAN_COMFYUI_RESPONSE_BODY: {response_text}")   # Also print to stdout

        self._raise_for_error(resp, context="submit")

        body = resp.json()
        prompt_id: str = body["prompt_id"]

        return VideoJobHandle(
            provider="wan_comfyui",
            job_id=prompt_id,
            scene_id=request.scene_id,
        )

    async def health_check(self) -> HealthCheckResult:
        """Verify connectivity to the ComfyUI server.

        Hits ``GET /system_stats``. Never raises — returns
        :class:`HealthCheckResult` with ``healthy`` flag and, on
        failure, a human-readable ``error``.
        """
        t0 = time.perf_counter()
        try:
            resp = await self._http().get(f"{self._base_url}/system_stats")
            resp.raise_for_status()
            latency_ms = (time.perf_counter() - t0) * 1000.0
            return HealthCheckResult(
                healthy=True,
                latency_ms=round(latency_ms, 2),
            )
        except httpx.RequestError as exc:
            return HealthCheckResult(
                healthy=False,
                error=f"ComfyUI unreachable at {self._base_url}: {exc}",
            )
        except Exception as exc:  # noqa: BLE001 - translate any response error
            return HealthCheckResult(
                healthy=False,
                error=f"ComfyUI health check failed: {exc}",
            )

    async def check_status(
        self,
        handle: VideoJobHandle,
    ) -> VideoJobStatus:
        # 1. Try history first (fast path for completed/failed).
        try:
            resp = await self._http().get(
                f"{self._base_url}/history/{handle.job_id}",
            )
            resp.raise_for_status()
            history = resp.json()
        except httpx.HTTPStatusError:
            history = {}
        except httpx.RequestError as exc:
            raise VideoProviderError(
                f"ComfyUI connection error for {handle.job_id}: {exc}"
            ) from exc

        if handle.job_id in history:
            return self._status_from_history(handle, history[handle.job_id])

        # 2. Not in history — check the queue.
        try:
            q_resp = await self._http().get(f"{self._base_url}/queue")
            q_resp.raise_for_status()
            queue_data = q_resp.json()
        except httpx.RequestError:
            return VideoJobStatus(
                handle=handle,
                status=VideoJobState.PROCESSING,
                progress=0.5,
            )

        return self._status_from_queue(handle, queue_data)

    async def download_result(
        self,
        handle: VideoJobHandle,
        destination: str = "",
    ) -> str:
        try:
            resp = await self._http().get(
                f"{self._base_url}/history/{handle.job_id}",
            )
        except httpx.RequestError as exc:
            raise VideoProviderError(
                f"ComfyUI connection error while downloading {handle.job_id}: {exc}"
            ) from exc
        self._raise_for_error(resp, context="download")
        history = resp.json()

        record = history.get(handle.job_id)
        if record is None:
            raise ProviderGenerationError(
                f"Job {handle.job_id} not found in ComfyUI history"
            )

        outputs = record.get("outputs", {})
        filename, subfolder, file_type = self._find_output_file(outputs)
        if filename is None:
            raise ProviderGenerationError(
                f"Job {handle.job_id} completed but no video output found "
                f"in history outputs: {list(outputs.keys())}"
            )

        # Resolve local save path.
        save_dir = Path(destination) if destination else (
            Path(self._output_dir) if self._output_dir
            else Path(tempfile.gettempdir()) / "wan_comfyui"
        )
        save_dir.mkdir(parents=True, exist_ok=True)
        local_path = str(save_dir / filename)

        # Download via ComfyUI /view endpoint.
        params: dict[str, str] = {
            "filename": filename,
            "type": file_type or "output",
        }
        if subfolder:
            params["subfolder"] = subfolder

        try:
            dl_resp = await self._http().get(
                f"{self._base_url}/view",
                params=params,
            )
            dl_resp.raise_for_status()
            with open(local_path, "wb") as f:
                f.write(dl_resp.content)
        except httpx.HTTPStatusError as exc:
            # No silent fallback - surface the exact failure
            raise ProviderGenerationError(
                f"ComfyUI /view download failed for {filename}: "
                f"HTTP {exc.response.status_code} - {exc.response.text[:200]}"
            ) from exc
        except httpx.RequestError as exc:
            # No silent fallback - surface the exact failure
            raise VideoProviderError(
                f"ComfyUI /view unreachable while downloading {filename}: {exc}"
            ) from exc

        return local_path

    async def cancel_generation(
        self,
        handle: VideoJobHandle,
    ) -> None:
        try:
            resp = await self._http().post(
                f"{self._base_url}/interrupt",
                json={"prompt_id": handle.job_id},
            )
            resp.raise_for_status()
            _LOG.info("cancel_ok job=%s", handle.job_id)
        except httpx.HTTPStatusError:
            _LOG.warning("cancel_failed job=%s (non-critical)", handle.job_id)
        except httpx.RequestError:
            _LOG.warning("cancel_unreachable job=%s (non-critical)", handle.job_id)

    async def get_capabilities(self) -> VideoProviderCapabilities:
        return VideoProviderCapabilities(
            provider_name="wan_comfyui",
            supported_formats=("mp4",),
            max_resolution=(1920, 1080),
            min_resolution=(384, 384),
            max_duration_seconds=30,
            min_duration_seconds=2,
            supported_fps=(8, 12, 15, 16, 24, 30),
            supports_text_to_video=True,
            supports_image_to_video=False,
            supports_negative_prompt=True,
            supports_shorts=True,
            supports_long_form=False,
            max_concurrent_jobs=1,
            tier="local_gpu",
            models=(
                "Wan2.1-T2V-14B_fp16.safetensors",
                "Wan2.1-T2V-1.3B_fp16.safetensors",
                "Wan2.1-I2V-14B_fp16.safetensors",
            ),
            supported_aspect_ratios=("16:9", "9:16", "1:1", "4:3", "3:2"),
            guidance_scale_range=(0.0, 10.0),
            inference_steps_range=(1, 100),
            supports_style_preset=False,
            supports_camera_motion=False,
            supports_character_consistency=False,
            supports_audio_conditioning=False,
            supports_video_to_video=False,
        )

    # ── Status parsing ───────────────────────────────────────────────────

    def _status_from_history(
        self,
        handle: VideoJobHandle,
        record: dict[str, Any],
    ) -> VideoJobStatus:
        status_info = record.get("status", {})
        completed = status_info.get("completed", False)
        error_msg = (
            status_info.get("error_message")
            or record.get("error")
            or ""
        )

        if completed:
            result = VideoGenerationResult(
                scene_id=handle.scene_id,
                output_path="",
                duration_frames=0,
                format="mp4",
                metadata={"comfyui_prompt_id": handle.job_id},
                provider_job_id=handle.job_id,
            )
            return VideoJobStatus(
                handle=handle,
                status=VideoJobState.COMPLETE,
                progress=1.0,
                result=result,
            )

        if error_msg:
            return VideoJobStatus(
                handle=handle,
                status=VideoJobState.FAILED,
                progress=0.0,
                error=error_msg,
            )

        return VideoJobStatus(
            handle=handle,
            status=VideoJobState.PROCESSING,
            progress=0.5,
        )

    def _status_from_queue(
        self,
        handle: VideoJobHandle,
        queue_data: dict[str, Any],
    ) -> VideoJobStatus:
        queue_running = queue_data.get("queue_running", [])
        queue_pending = queue_data.get("queue_pending", [])

        for entry in queue_running:
            if entry.get("prompt_id") == handle.job_id:
                return VideoJobStatus(
                    handle=handle,
                    status=VideoJobState.PROCESSING,
                    progress=0.5,
                )

        for entry in queue_pending:
            if entry.get("prompt_id") == handle.job_id:
                return VideoJobStatus(
                    handle=handle,
                    status=VideoJobState.QUEUED,
                    progress=0.0,
                )

        # Job not found anywhere — transient: assume still processing.
        return VideoJobStatus(
            handle=handle,
            status=VideoJobState.PROCESSING,
            progress=0.5,
        )

    # ── Output file discovery ────────────────────────────────────────────

    def _find_output_file(
        self,
        outputs: dict[str, Any],
    ) -> tuple[str | None, str, str]:
        for node_id, node_output in outputs.items():
            # Check for a dedicated video field.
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
                    fname: str = img.get("filename", "") or ""
                    if fname.lower().endswith((".mp4", ".webm", ".gif")):
                        return (fname, img.get("subfolder", ""), img.get("type", "output"))

        # Second pass: accept any file.
        for node_id, node_output in outputs.items():
            images = node_output.get("images") or []
            for img in images:
                if isinstance(img, dict):
                    fname = img.get("filename", "") or ""
                    if fname:
                        return (fname, img.get("subfolder", ""), img.get("type", "output"))

        return (None, "", "")

    # ── Error translation ────────────────────────────────────────────────

    def _raise_for_error(
        self,
        resp: httpx.Response,
        context: str = "",
    ) -> None:
        if resp.is_success:
            return

        status = resp.status_code
        body_text = resp.text
        body: dict[str, Any] = {}
        try:
            body = resp.json()
        except Exception:
            pass

        raw_error = body.get("error", "")
        if isinstance(raw_error, dict):
            error_detail = (
                raw_error.get("message")
                or raw_error.get("details", "")
                or str(raw_error)
            )
            error_type = str(raw_error.get("type", ""))
        else:
            error_detail = str(raw_error) if raw_error else ""
            error_type = ""

        error_detail = (
            error_detail
            or body.get("detail")
            or body_text
            or f"HTTP {status}"
        )
        error_detail_str = str(error_detail)

        if _is_content_moderation(error_detail_str, error_type):
            raise ProviderContentModeratedError(
                f"Content moderation blocked job ({context}): {error_detail_str}"
            )

        if status == 429:
            raise ProviderRateLimitError(
                f"ComfyUI rate limit ({context}): {error_detail_str}"
            )

        if status in (400, 422):
            raise ProviderInvalidRequestError(
                f"ComfyUI invalid request ({context}): {error_detail_str}"
            )

        status_family = status // 100
        if status_family == 5:
            raise ProviderGenerationError(
                f"ComfyUI server error ({context}, HTTP {status}): {error_detail_str}"
            )

        raise ProviderGenerationError(
            f"ComfyUI {context} failed (HTTP {status}): {error_detail_str}"
        )

    # ── Local fallback ───────────────────────────────────────────────────

    def _fallback_local_copy(
        self,
        filename: str,
        subfolder: str,
        file_type: str,
        local_path: str,
    ) -> str:
        comfy_dir = _resolve_comfy_output_dir(self._base_url)
        if not comfy_dir:
            raise ProviderGenerationError(
                f"Cannot download {filename}: /view failed and "
                f"ComfyUI output directory not found"
            )

        src = comfy_dir
        if subfolder:
            src = src / subfolder
        src = src / filename

        if not src.exists():
            raise ProviderGenerationError(
                f"Output file not found at {src} (local fallback)"
            )

        shutil.copy2(str(src), local_path)
        _LOG.info("local_fallback_ok src=%s dst=%s", src, local_path)
        return local_path

    # ── Lifecycle ────────────────────────────────────────────────────────

    async def close(self) -> None:
        import asyncio

        if self._client is None:
            return
        if not self._owns_client:
            await self._client.aclose()
            self._client = None
            return
        loop = asyncio.get_running_loop()
        if self._client_loop is not loop:
            # The client is bound to a different (possibly closed) loop —
            # its resources were reclaimed when that loop closed. Just
            # drop the reference instead of touching a dead pool.
            self._client = None
            self._client_loop = None
            return
        await self._client.aclose()
        self._client = None
        self._client_loop = None


# ── Module-level helpers ──────────────────────────────────────────────────


def _builder_from_extra(extra: dict[str, Any]) -> WanWorkflowBuilder:
    """Resolve a builder from ``VideoProviderConfig.extra``.

    Supported keys:
    * ``workflow_template_path`` (str | Path) — path to a JSON template file.
    * ``workflow_template`` (dict) — inline template dict (see
      :meth:`WorkflowBuilder.from_dict`).

    Falls back to the bundled ``wan_2.1_t2v.json`` template.
    """
    path = extra.get("workflow_template_path")
    if path:
        return WanWorkflowBuilder.from_file(path)
    inline = extra.get("workflow_template")
    if inline is not None:
        return WanWorkflowBuilder(WorkflowBuilder.from_dict(inline))
    return WanWorkflowBuilder.default()


def _is_content_moderation(error_detail: str, error_type: str) -> bool:
    if error_type and "moderat" in error_type.lower():
        return True
    for pattern in _CONTENT_MODERATION_PATTERNS:
        if pattern.search(error_detail):
            return True
    return False


def _resolve_comfy_output_dir(base_url: str) -> Path | None:
    if base_url not in ("http://127.0.0.1:8188", "http://localhost:8188"):
        return None
    candidates = [
        Path.home() / "ComfyUI" / "output",
        Path.home() / "comfyui" / "output",
        Path("/workspace/ComfyUI/output"),
        Path("/opt/ComfyUI/output"),
    ]
    for p in candidates:
        if p.is_dir():
            return p
    return None
