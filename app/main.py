from __future__ import annotations

"""YTBot FastAPI composition root (single-runtime, post 2026-07-29 refactor).

The HTTP path (``POST /api/generate``) drives the **modular pipeline**
(``app.pipeline.Pipeline``) via ``app.pipeline.executor.PipelineExecutor``.
There is no longer a parallel legacy subprocess path; the eight root
scripts (``brain.py``, ``fetch_video.py`` ...) are no longer invoked here.

Backwards-compatible exports (``create_pipeline``, ``run_pipeline``) and
the legacy orchestrator helpers (``_LEGACY_PIPELINE_STEPS``,
``_run_legacy_orchestrator``) are retained so that:
  * ``app.pipeline.pipeline_api`` can keep importing ``create_pipeline``.
  * ``app.orchestrator.cli``'s ``pipeline`` subcommand can keep importing
    ``run_pipeline``.
  * Operators who want to invoke the legacy scripts by hand still have a
    reference implementation on disk.

Do **not** call any ``_legacy_*`` helper from a FastAPI handler — the HTTP
path must use ``_run_modular_orchestrator`` exclusively.
"""

import argparse
import asyncio
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

load_dotenv()

from app.agents.planner import Planner
from app.identity.api import IdentityAPI
from app.identity.service import IdentityService
from app.identity.sqlite_repository import SqliteIdentityRepository
from app.pipeline.domain_models import event_v1_from_pipeline_event
from app.pipeline.event_bus import (
    CompositeEventBus,
    EventBus,
    EventType,
    LoggingEventBus,
    MetricsCollector,
    PipelineEvent,
    TelemetryEventBus,
)
from app.pipeline.executor import ExecutorConfig, PipelineExecutor, RollbackStrategy
from app.pipeline.pipeline import Pipeline, PipelineConfig, PipelineContext, StageStatus, build_default_stages
from app.providers.adapters import (
    AITextAdapter,
    AssetSearchAdapter,
    ConsoleNotificationAdapter,
    FFmpegRenderAdapter,
    TTSAdapter,
    YouTubeUploadAdapter,
)
from app.providers.config import GlobalConfig
from app.providers.factory import ProviderFactory

_LOG = logging.getLogger("app.main")

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT


# ---------------------------------------------------------------------------
# Pipeline construction (kept for backward compat)
# ---------------------------------------------------------------------------

def create_pipeline(
    workspace_dir: str | None = None,
    ffmpeg_path: str = "ffmpeg",
    model: str | None = None,
    pexels_key: str | None = None,
    unsplash_key: str | None = None,
    download_dir: str | None = None,
    client_secrets: str | None = None,
    credentials_path: str | None = None,
    tts_voice: str = "en-US-JennyNeural",
) -> Pipeline:
    workspace = Path(workspace_dir or os.getenv("YTBOT_WORKSPACE", "./workspace"))
    workspace.mkdir(parents=True, exist_ok=True)

    config = PipelineConfig(
        workspace_dir=workspace,
        fail_fast=False,
    )

    planner = Planner()

    ai_adapter = AITextAdapter(model=model)
    ffmpeg = FFmpegRenderAdapter(ffmpeg_path=ffmpeg_path)
    uploader = YouTubeUploadAdapter(
        client_secrets_path=client_secrets,
        credentials_path=credentials_path,
    )
    asset_searcher = AssetSearchAdapter(
        pexels_api_key=pexels_key,
        unsplash_api_key=unsplash_key,
        download_dir=download_dir or str(workspace / "assets"),
    )
    tts = TTSAdapter(voice=tts_voice)
    notifier = ConsoleNotificationAdapter()

    provider_factory = ProviderFactory(config=GlobalConfig())

    stages = build_default_stages(
        planner=planner,
        generate_text=ai_adapter,
        upload_video=uploader,
        send_notification=notifier,
        render_video=ffmpeg,
        search_assets=asset_searcher,
        generate_audio=tts,
        provider_factory=provider_factory,
    )

    return Pipeline(stages, config=config)


def create_executor(
    pipeline: Pipeline,
    workspace_dir: str | None = None,
) -> PipelineExecutor:
    workspace = Path(workspace_dir or os.getenv("YTBOT_WORKSPACE", "./workspace"))
    workspace.mkdir(parents=True, exist_ok=True)

    metrics = MetricsCollector()
    bus = TelemetryEventBus(metrics)

    config = ExecutorConfig(
        workspace_dir=workspace,
        save_checkpoints=True,
        rollback_strategy=RollbackStrategy.RESTART,
        stage_timeout_sec=600,
    )

    return PipelineExecutor(
        pipeline,
        config=config,
        event_bus=bus,
    )


def create_identity_server(db_path: str | None = None) -> IdentityAPI:
    workspace = Path(os.getenv("YTBOT_WORKSPACE", "./workspace"))
    workspace.mkdir(parents=True, exist_ok=True)
    resolved = db_path or str(workspace / "identities.db")
    repo = SqliteIdentityRepository(db_path=resolved)
    service = IdentityService(repository=repo)
    return IdentityAPI(service=service)


async def run_identity_server(
    host: str = "0.0.0.0",
    port: int = 8768,
    db_path: str | None = None,
) -> None:
    import uvicorn

    api = create_identity_server(db_path=db_path)
    config = uvicorn.Config(api.app, host=host, port=port, log_level="info")
    server = uvicorn.Server(config)
    await server.serve()


def run_pipeline(prompt: str, **kwargs: Any) -> Any:
    """Synchronous CLI helper that drives the modular pipeline in-process.

    .. deprecated::
        Retained for backwards compatibility with
        ``app.orchestrator.cli``'s ``pipeline`` subcommand and any external
        smoke-test scripts. Production HTTP traffic flows through
        ``_run_modular_orchestrator`` in a worker thread — this helper is
        **not** invoked from any FastAPI handler.
    """
    pipeline = create_pipeline(**kwargs)
    executor = create_executor(pipeline)

    print(f"[ytbot] starting pipeline — prompt: {prompt[:80]}{'...' if len(prompt) > 80 else ''}")
    print(f"[ytbot] workspace: {kwargs.get('workspace_dir') or os.getenv('YTBOT_WORKSPACE', './workspace')}")
    print()

    report = executor.execute(prompt)

    print()
    print(f"{'='*60}")
    print(f"  Pipeline {'completed' if report.status == 'completed' else 'failed'}")
    print(f"  Execution ID: {report.execution_id}")
    print(f"  Status: {report.status}")
    print(f"  Stages completed: {len(report.stages_completed)}")
    print(f"  Stages failed: {len(report.stages_failed)}")
    print(f"  Stages skipped: {len(report.stages_skipped)}")
    print(f"  Duration: {report.total_duration_ms}ms")
    if report.errors:
        print(f"  Errors:")
        for e in report.errors:
            print(f"    - {e}")
    print(f"{'='*60}")

    return report


# ---------------------------------------------------------------------------
# DEPRECATED: legacy subprocess orchestrator
#
# These helpers exist solely to keep the historical shell-out path callable
# for backwards compatibility. The production HTTP handler in this module
# does NOT invoke them — it uses ``_run_modular_orchestrator`` instead. Do
# not import ``_LEGACY_PIPELINE_STEPS`` or ``_run_legacy_orchestrator`` from
# any new code path; see ``app/pipeline/pipeline.py`` for the modular home.
# ---------------------------------------------------------------------------

_PY = sys.executable

_LEGACY_PIPELINE_STEPS: list[tuple[str, list[str] | None]] = [
    ("brain",           [_PY, "brain.py"]),
    ("fetch_video",     None),  # prompt injected at runtime
    ("find_scenes",     [_PY, "find_scenes.py"]),
    ("cut_clips",       [_PY, "cut_clips.py"]),
    ("select_clips",    [_PY, "select_clips.py"]),
    ("clean_srt",       [_PY, "clean_srt.py"]),
    ("make_subs",       [_PY, "make_subs.py"]),
    ("build_reel",      [_PY, "build_reel.py"]),
]


def _run_legacy_subprocess_script(
    stage_name: str,
    cmd: list[str],
    cwd: str,
    event_queue: queue.Queue,
    execution_id: str,
) -> int:
    process = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    for raw_line in process.stdout:
        line = raw_line.rstrip("\n")
        event = PipelineEvent(
            event_type=EventType.LOG_LINE,
            execution_id=execution_id,
            stage=stage_name,
            message=line,
            occurred_at=datetime.now(timezone.utc).isoformat(),
        )
        event_queue.put(event.to_dict())

    process.wait()
    return process.returncode


def _run_legacy_orchestrator(
    prompt: str,
    event_queue: queue.Queue,
    execution_id: str,
    run_record: dict[str, Any],
) -> None:
    """DEPRECATED: shell out to the eight legacy root scripts in sequence.

    Retained for backwards compatibility and historical CLI smoke-tests.
    Not invoked by any FastAPI handler in this module.
    """
    _LOG.warning(
        "DEPRECATED: legacy subprocess orchestrator invoked — "
        "use /api/generate which runs the typed modular pipeline"
    )
    cwd = str(REPO_ROOT)
    os.makedirs(os.path.join(cwd, "output"), exist_ok=True)

    # Write lines.json so scripts can discover the query
    with open(os.path.join(cwd, "lines.json"), "w") as f:
        json.dump({"query": prompt, "search": prompt, "topic": prompt}, f)

    overall_ok = True
    completed_stages: list[str] = []
    failed_stages: list[str] = []

    def _emit(event: PipelineEvent) -> None:
        event_queue.put(event.to_dict())

    try:
        for stage_name, base_cmd in _LEGACY_PIPELINE_STEPS:
            _emit(PipelineEvent(
                event_type=EventType.STAGE_STARTED,
                execution_id=execution_id,
                stage=stage_name,
                duration_ms=0,
                occurred_at=datetime.now(timezone.utc).isoformat(),
            ))

            if base_cmd is None:
                cmd = [_PY, "fetch_video.py", prompt]
            else:
                cmd = list(base_cmd)

            t0 = time.perf_counter()
            returncode = _run_legacy_subprocess_script(
                stage_name, cmd, cwd, event_queue, execution_id,
            )
            elapsed_ms = int((time.perf_counter() - t0) * 1000)

            if returncode != 0:
                _LOG.warning("stage.failed stage=%s returncode=%d", stage_name, returncode)
                _emit(PipelineEvent(
                    event_type=EventType.STAGE_FAILED,
                    execution_id=execution_id,
                    stage=stage_name,
                    duration_ms=elapsed_ms,
                    message=f"Script exited with code {returncode}",
                    occurred_at=datetime.now(timezone.utc).isoformat(),
                ))
                overall_ok = False
                failed_stages.append(stage_name)
                break

            completed_stages.append(stage_name)
            _emit(PipelineEvent(
                event_type=EventType.STAGE_COMPLETED,
                execution_id=execution_id,
                stage=stage_name,
                duration_ms=elapsed_ms,
                occurred_at=datetime.now(timezone.utc).isoformat(),
            ))

        final_output = "output/final_reel.mp4"
        output_path = final_output if os.path.exists(os.path.join(cwd, final_output)) else None

        if overall_ok:
            run_record["status"] = "completed"
            run_record["output_path"] = output_path
            _emit(PipelineEvent(
                event_type=EventType.PIPELINE_COMPLETED,
                execution_id=execution_id,
                status="completed",
                duration_ms=0,
                message=json.dumps({
                    "output_path": output_path,
                    "stages_completed": completed_stages,
                    "errors": [],
                }),
                occurred_at=datetime.now(timezone.utc).isoformat(),
            ))
        else:
            run_record["status"] = "failed"
            _emit(PipelineEvent(
                event_type=EventType.PIPELINE_FAILED,
                execution_id=execution_id,
                status="failed",
                duration_ms=0,
                message=json.dumps({
                    "stages_completed": completed_stages,
                    "stages_failed": failed_stages,
                }),
                occurred_at=datetime.now(timezone.utc).isoformat(),
            ))

    except Exception as exc:
        _LOG.exception("pipeline.thread.failed execution_id=%s", execution_id)
        run_record["status"] = "failed"
        run_record["error"] = str(exc)
        _emit(PipelineEvent(
            event_type=EventType.PIPELINE_FAILED,
            execution_id=execution_id,
            status="failed",
            message=str(exc),
            occurred_at=datetime.now(timezone.utc).isoformat(),
        ))


# ---------------------------------------------------------------------------
# Modular orchestrator (single production runtime)
# ---------------------------------------------------------------------------

def _run_modular_orchestrator(
    prompt: str,
    event_queue: queue.Queue,
    execution_id: str,
    run_record: dict[str, Any],
) -> None:
    """Drive the modular :class:`Pipeline` via :class:`PipelineExecutor`.

    This is the **only** function invoked by ``POST /api/generate``. It
    constructs a per-request composition root — fresh ``Pipeline``,
    ``PipelineExecutor``, and ``CompositeEventBus`` — and pushes every
    ``PipelineEvent`` into the supplied ``event_queue`` so the existing
    SSE / WebSocket consumers in this module can stream them to clients
    unchanged.
    """
    workspace = Path(
        os.getenv("YTBOT_WORKSPACE", str(REPO_ROOT / "workspace"))
    ) / execution_id
    workspace.mkdir(parents=True, exist_ok=True)

    pipeline = create_pipeline(
        workspace_dir=str(workspace),
        ffmpeg_path="ffmpeg",
    )

    bus: EventBus = CompositeEventBus([
        LoggingEventBus(),
        QueueBus(event_queue),
    ])

    executor = PipelineExecutor(
        pipeline,
        config=ExecutorConfig(
            workspace_dir=workspace,
            save_checkpoints=True,
        ),
        event_bus=bus,
    )

    try:
        report = executor.execute(prompt)
    except Exception as exc:
        _LOG.exception("pipeline.thread.failed execution_id=%s", execution_id)
        run_record["status"] = "failed"
        run_record["error"] = str(exc)
        event_queue.put(PipelineEvent(
            event_type=EventType.PIPELINE_FAILED,
            execution_id=execution_id,
            status="failed",
            message=str(exc),
            occurred_at=datetime.now(timezone.utc).isoformat(),
        ).to_dict())
        return

    run_record["status"] = report.status
    context = report.context
    if context is not None and context.video_manifest is not None:
        run_record["output_path"] = str(context.video_manifest.output_path)
    else:
        run_record["output_path"] = None


# ---------------------------------------------------------------------------
# FastAPI server
# ---------------------------------------------------------------------------

_runs: dict[str, dict[str, Any]] = {}


def _pipeline_event_from_dict(d: dict[str, Any]) -> PipelineEvent:
    return PipelineEvent(
        event_type=EventType(d["event_type"]),
        execution_id=d["execution_id"],
        stage=d.get("stage"),
        occurred_at=d.get("occurred_at", ""),
        duration_ms=d.get("duration_ms", 0),
        status=d.get("status", ""),
        message=d.get("message", ""),
        metadata=d.get("metadata", {}),
    )


class QueueBus(EventBus):
    def __init__(self, event_queue: queue.Queue) -> None:
        super().__init__()
        self._q = event_queue

    def publish(self, event: PipelineEvent) -> None:
        self._q.put(event.to_dict())


app = FastAPI(title="YTBot API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class GenerateRequest(BaseModel):
    prompt: str


@app.post("/api/generate")
async def generate(req: GenerateRequest) -> dict[str, str]:
    execution_id = f"exec_{uuid.uuid4().hex[:12]}"
    event_queue: queue.Queue = queue.Queue()
    run_record: dict[str, Any] = {
        "queue": event_queue,
        "execution_id": execution_id,
        "status": "running",
        "error": None,
        "output_path": None,
    }
    _runs[execution_id] = run_record

    thread = threading.Thread(
        target=_run_modular_orchestrator,
        args=(req.prompt, event_queue, execution_id, run_record),
        daemon=True,
        name=f"pipeline-{execution_id}",
    )
    thread.start()
    run_record["thread"] = thread

    return {"execution_id": execution_id}


@app.get("/api/pipeline/{execution_id}/stream")
async def stream_events(execution_id: str) -> Response:
    run = _runs.get(execution_id)
    if not run:
        raise HTTPException(status_code=404, detail="Execution not found")

    q: queue.Queue = run["queue"]

    async def event_generator() -> Any:
        while True:
            try:
                raw = q.get(timeout=2)
                pe = _pipeline_event_from_dict(raw)
                ev1 = event_v1_from_pipeline_event(pe)
                yield f"data: {json.dumps(ev1.to_dict(), default=str)}\n\n"
                if pe.event_type in (EventType.PIPELINE_COMPLETED, EventType.PIPELINE_FAILED):
                    break
            except queue.Empty:
                if run.get("status") in ("completed", "failed"):
                    break
                yield ": heartbeat\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.websocket("/ws/pipeline")
async def ws_pipeline(websocket: WebSocket) -> None:
    await websocket.accept()

    try:
        data = await websocket.receive_json()
    except (WebSocketDisconnect, json.JSONDecodeError):
        return

    execution_id = data.get("execution_id")
    if not execution_id:
        await websocket.send_json({"type": "error", "message": "execution_id is required"})
        await websocket.close()
        return

    run = _runs.get(execution_id)
    if not run:
        await websocket.send_json({"type": "error", "message": "Execution not found"})
        await websocket.close()
        return

    q: queue.Queue = run["queue"]
    loop = asyncio.get_event_loop()

    try:
        while True:
            try:
                raw = await loop.run_in_executor(None, q.get, True, 2)
                pe = _pipeline_event_from_dict(raw)
                ev1 = event_v1_from_pipeline_event(pe)
                await websocket.send_json(ev1.to_dict())
                if pe.event_type in (EventType.PIPELINE_COMPLETED, EventType.PIPELINE_FAILED):
                    break
            except queue.Empty:
                if run.get("status") in ("completed", "failed"):
                    break
    except WebSocketDisconnect:
        _LOG.info("WebSocket disconnected for execution_id=%s", execution_id)


@app.get("/api/pipeline/{execution_id}/status")
async def get_status(execution_id: str) -> dict[str, Any]:
    run = _runs.get(execution_id)
    if not run:
        raise HTTPException(status_code=404, detail="Execution not found")
    return {
        "execution_id": execution_id,
        "status": run.get("status", "unknown"),
        "output_path": run.get("output_path"),
        "error": run.get("error"),
    }


@app.get("/api/pipeline/output/{execution_id}/{filename:path}")
async def serve_output(execution_id: str, filename: str) -> Response:
    # 1. Canonical output dir — matches config.py FINAL_REEL layout
    #    (build_reel.py writes output/{filename}, e.g. output/final_reel.mp4)
    output_path = REPO_ROOT / "output" / filename
    if output_path.exists():
        return FileResponse(str(output_path))

    # 2. Per-execution workspace — matches typed pipeline VideoGenerationStage
    #    (writes workspace/{execution_id}/{execution_id}.mp4)
    workspace_path = REPO_ROOT / "workspace" / execution_id / filename
    if workspace_path.exists():
        return FileResponse(str(workspace_path))

    # 3. Flat workspace fallback — handles relative paths like final_reel.mp4
    flat_path = REPO_ROOT / "workspace" / filename
    if flat_path.exists():
        return FileResponse(str(flat_path))

    _LOG.error(
        "serve_output.not_found execution_id=%s filename=%s "
        "searched=[output/%s, workspace/%s/%s, workspace/%s]",
        execution_id, filename,
        filename, execution_id, filename, filename,
    )
    raise HTTPException(status_code=404, detail="File not found")


@app.get("/api/pipeline/output/{filename:path}")
async def serve_output_flat(filename: str) -> Response:
    # 1. Canonical output dir — direct filename lookup under output/
    output_path = REPO_ROOT / "output" / filename
    if output_path.exists():
        return FileResponse(str(output_path))

    # 2. Flat workspace fallback
    workspace_path = REPO_ROOT / "workspace" / filename
    if workspace_path.exists():
        return FileResponse(str(workspace_path))

    _LOG.error(
        "serve_output_flat.not_found filename=%s "
        "searched=[output/%s, workspace/%s]",
        filename, filename, filename,
    )
    raise HTTPException(status_code=404, detail="File not found")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ytbot",
        description="YTBot — Autonomous YouTube video production pipeline",
    )
    parser.add_argument("prompt", nargs="?", default=None, help="Video topic or prompt")
    parser.add_argument("--workspace", "-w", default=None, help="Workspace directory")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="Path to FFmpeg")
    parser.add_argument("--model", default=None, help="AI model for text generation")
    parser.add_argument("--pexels-key", default=None, help="Pexels API key")
    parser.add_argument("--unsplash-key", default=None, help="Unsplash API key")
    parser.add_argument("--download-dir", default=None, help="Asset download directory")
    parser.add_argument("--client-secrets", default=None, help="YouTube OAuth client secrets file")
    parser.add_argument("--credentials", default=None, help="YouTube credentials file")
    parser.add_argument("--tts-voice", default="en-US-JennyNeural", help="TTS voice")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")
    parser.add_argument("--dry-run", action="store_true", help="Validate pipeline without execution")
    parser.add_argument("--serve-identity", action="store_true", help="Start the Identity API server")
    parser.add_argument("--identity-host", default="0.0.0.0", help="Identity API server host")
    parser.add_argument("--identity-port", type=int, default=8768, help="Identity API server port")
    parser.add_argument("--identity-db", default=None, help="Identity API database path")
    parser.add_argument("--host", default="0.0.0.0", help="FastAPI server host")
    parser.add_argument("--port", type=int, default=8769, help="FastAPI server port")

    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    if args.serve_identity:
        asyncio.run(run_identity_server(
            host=args.identity_host,
            port=args.identity_port,
            db_path=args.identity_db,
        ))
        return 0

    if args.dry_run:
        pipeline = create_pipeline(
            workspace_dir=args.workspace,
            ffmpeg_path=args.ffmpeg,
            model=args.model,
            pexels_key=args.pexels_key,
            unsplash_key=args.unsplash_key,
            download_dir=args.download_dir,
            client_secrets=args.client_secrets,
            credentials_path=args.credentials,
            tts_voice=args.tts_voice,
        )
        stages = pipeline.stages
        print(f"[ytbot] DRY RUN — pipeline has {len(stages)} stages:")
        for s in stages:
            print(f"  - {s.name}")
        return 0

    if args.prompt is None:
        parser.print_help()
        return 1

    run_pipeline(
        prompt=args.prompt,
        workspace_dir=args.workspace,
        ffmpeg_path=args.ffmpeg,
        model=args.model,
        pexels_key=args.pexels_key,
        unsplash_key=args.unsplash_key,
        download_dir=args.download_dir,
        client_secrets=args.client_secrets,
        credentials_path=args.credentials,
        tts_voice=args.tts_voice,
    )

    return 0


if __name__ == "__main__":
    import uvicorn

    if "--cli" in sys.argv:
        sys.argv.remove("--cli")
        sys.exit(main())

    try:
        uvicorn.run("app.main:app", host="0.0.0.0", port=8769, reload=True)
    except KeyboardInterrupt:
        pass
