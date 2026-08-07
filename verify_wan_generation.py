"""End-to-end verification of the Wan ComfyUI video-generation path.

Runs the *real* ``WanComfyUIProvider`` against a local mock ComfyUI
HTTP server (live sockets, not a transport stub), drives it through the
full ``VideoGenerationStage`` lifecycle (workflow build → submit → poll
→ download → ``GeneratedVideo`` attachment), and writes a verification
report to ``analysis/e2e_wan_generation_verification.md``.

Usage::

    .venv/bin/python verify_wan_generation.py
"""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from app.pipeline.event_bus import EventBus, EventType, PipelineEvent
from app.pipeline.pipeline import (
    PipelineConfig,
    PipelineContext,
    VideoGenerationStage,
)
from app.pipeline.domain_models import SceneContract, SceneStatus, VideoPhase
from app.providers.config import VideoProviderConfig
from app.providers.wan_comfyui_provider import WanComfyUIProvider


def _render_mp4_bytes(source: str) -> bytes:
    import os
    import tempfile

    fd, tmp = tempfile.mkstemp(suffix=".mp4")
    os.close(fd)
    try:
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-y",
             "-f", "lavfi", "-i", source,
             "-c:v", "libx264", "-preset", "ultrafast",
             tmp],
            capture_output=True, timeout=60,
        )
        if proc.returncode != 0 or not os.path.exists(tmp):
            raise RuntimeError(
                f"ffmpeg failed to render {source}: "
                f"{proc.stderr.decode(errors='replace')[:300]}"
            )
        return Path(tmp).read_bytes()
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


_VIDEO_BYTES = _render_mp4_bytes("testsrc2=s=320x180:d=1:r=8")
_PROMPT_ID = "verification-wan-001"


class _MockComfyUIHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    history_calls = 0
    last_workflow: dict[str, Any] | None = None

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _send(self, code: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        self._send(code, json.dumps(payload).encode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/system_stats":
            self._send_json(200, {"system": {"comfyui_version": "0.3.25"}})
            return
        if path.startswith("/history/"):
            _MockComfyUIHandler.history_calls += 1
            if _MockComfyUIHandler.history_calls >= 3:
                self._send_json(200, {
                    _PROMPT_ID: {
                        "outputs": {
                            "8": {
                                "class_type": "VideoCombine",
                                "images": [
                                    {"filename": "result.mp4", "subfolder": "", "type": "output"},
                                ],
                            },
                        },
                        "status": {"completed": True},
                    },
                })
            else:
                self._send_json(200, {})
            return
        if path == "/queue":
            if _MockComfyUIHandler.history_calls >= 2:
                self._send_json(200, {
                    "queue_running": [{"prompt_id": _PROMPT_ID}],
                    "queue_pending": [],
                })
            else:
                self._send_json(200, {
                    "queue_running": [],
                    "queue_pending": [{"prompt_id": _PROMPT_ID}],
                })
            return
        if path == "/view":
            self._send(200, _VIDEO_BYTES, content_type="video/mp4")
            return
        self._send_json(404, {"error": f"no route for GET {path}"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/prompt":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            _MockComfyUIHandler.last_workflow = json.loads(raw)
            self._send_json(200, {"prompt_id": _PROMPT_ID})
            return
        if path == "/interrupt":
            self._send_json(200, {})
            return
        self._send_json(404, {"error": f"no route for POST {path}"})


class _RecordingBus(EventBus):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[PipelineEvent] = []
        self.subscribe(None, self.events.append)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> int:
    _MockComfyUIHandler.history_calls = 0
    _MockComfyUIHandler.last_workflow = None

    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockComfyUIHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"

    report: list[str] = ["# E2E Wan ComfyUI Generation — Verification Report", ""]
    failures: list[str] = []

    def check(label: str, ok: bool, detail: str = "") -> None:
        status = "PASS" if ok else "FAIL"
        report.append(f"- [{status}] {label}" + (f" — {detail}" if detail else ""))
        if not ok:
            failures.append(label)

    try:
        output_dir = Path(tempfile.mkdtemp(prefix="ytbot_verify_"))

        # 1. Health check against the "running" server.
        provider = WanComfyUIProvider(
            config=VideoProviderConfig(base_url=base_url),
        )
        health = asyncio.run(provider.health_check())
        check(
            "provider.health_check() against running server",
            health.healthy and health.error is None,
            f"latency_ms={health.latency_ms}",
        )

        # 2. Full stage run through the real provider.
        bus = _RecordingBus()
        stage = VideoGenerationStage(
            provider_factory=_StubFactory(provider),
            event_bus=bus,
            output_dir=str(output_dir),
            poll_config={
                "initial_interval": 0.05,
                "max_timeout": 10.0,
                "backoff_factor": 1.5,
                "max_interval": 0.2,
                "jitter": 0.0,
            },
        )
        ctx = _bootstrap(output_dir)
        result = stage.execute(ctx)

        check("scene marked COMPLETE", result.scenes[0].status == SceneStatus.COMPLETE)
        check("output written inside pipeline output dir", result.scenes[0].output_path is not None and Path(result.scenes[0].output_path).parent == output_dir)
        check("download verification: file bytes match server payload", _VIDEO_BYTES in Path(result.scenes[0].output_path or "").read_bytes())
        check("GeneratedVideo attached to PipelineContext", len(result.generated_videos) == 1)
        check("workflow template loaded & submitted", _MockComfyUIHandler.last_workflow is not None and "prompt" in (_MockComfyUIHandler.last_workflow or {}))

        if result.generated_videos:
            gv = result.generated_videos[0]
            check(
                "GeneratedVideo provenance fields populated",
                gv.scene_id == "scene-001"
                and gv.provider == "wan_comfyui"
                and gv.provider_job_id == _PROMPT_ID
                and gv.format == "mp4",
                f"output={gv.output_path} bytes={gv.file_size_bytes}",
            )

        phases = [
            e.metadata.get("phase", "")
            for e in bus.events
            if e.event_type == EventType.SCENE_PROGRESS
        ]
        required_phases = [
            VideoPhase.WORKFLOW_CREATION.value,
            VideoPhase.UPLOAD.value,
            VideoPhase.QUEUED.value,
            VideoPhase.PROCESSING.value,
            VideoPhase.DOWNLOADING.value,
            VideoPhase.COMPLETE.value,
        ]
        check("all progress phases emitted", all(p in phases for p in required_phases), ",".join(phases))
        check("phase ordering preserved", _ordered(phases, required_phases))

        report.append("")
        report.append(f"Progress phases observed: {', '.join(phases)}")
        report.append(f"Generated video: {result.generated_videos[0].output_path if result.generated_videos else 'NONE'}")
        report.append(f"Event count: {len(bus.events)}")
        report.append(f"Mock ComfyUI endpoint: {base_url}")
        report.append(f"Output directory: {output_dir}")

        asyncio.run(provider.close())
    finally:
        server.shutdown()
        server.server_close()

    overall = "PASS" if not failures else "FAIL"
    report.append("")
    report.append(f"## Result: {overall}" + (f" ({len(failures)} failed)" if failures else ""))
    report.append("")
    report.append(f"Generated {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}")

    out_path = Path(__file__).parent / "analysis" / "e2e_wan_generation_verification.md"
    out_path.write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    print(f"\nReport written to {out_path}")
    return 1 if failures else 0


class _StubFactory:
    def __init__(self, provider: Any) -> None:
        self._provider = provider
        self._video_registry = {"default": "wan"}

    def create_video(self) -> Any:
        return self._provider


def _bootstrap(workspace: Path) -> PipelineContext:
    ctx = PipelineContext.bootstrap(
        "A cinematic sunrise over mountains",
        config=PipelineConfig(workspace_dir=workspace),
    )
    scenes = (
        SceneContract(
            scene_id="scene-001",
            job_id=ctx.execution_id,
            prompt="A cinematic sunrise over mountains",
            negative_prompt="blurry, low quality",
            estimated_duration_seconds=4,
            status=SceneStatus.PENDING,
        ),
    )
    return PipelineContext(
        execution_id=ctx.execution_id,
        workspace_dir=ctx.workspace_dir,
        started_at=ctx.started_at,
        original_prompt=ctx.original_prompt,
        updated_at=ctx.updated_at,
        scenes=scenes,
    )


def _ordered(observed: list[str], expected: list[str]) -> bool:
    indexes = [observed.index(p) if p in observed else -1 for p in expected]
    return all(i >= 0 for i in indexes) and indexes == sorted(indexes)


if __name__ == "__main__":
    raise SystemExit(main())
