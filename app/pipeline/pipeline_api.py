"""DEPRECATED: alternate FastAPI surface for the modular pipeline.

This module exposes ``POST /api/pipeline/start`` and friends on port
8769. It duplicates the production HTTP surface already provided by
``app/main.py`` (``POST /api/generate`` + ``/api/pipeline/{id}/stream``).

Do **not** start this server alongside ``app.main:app`` — only one
runtime handles production requests. Use ``uvicorn app.main:app`` for
all real traffic. This module is retained solely so historical scripts
that imported ``from app.pipeline.pipeline_api import ...`` continue to
resolve, and so a future port-instead-of-duplicate cleanup can reuse the
QueueBus + threading glue without re-discovering it.

See ``app/main.py`` for the canonical composition root.
"""

from __future__ import annotations

import argparse
import json
import logging
import queue
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

load_dotenv()

from app.main import create_pipeline
from app.pipeline.event_bus import EventBus, PipelineEvent
from app.pipeline.pipeline import PipelineConfig, PipelineContext, StageStatus

_LOG = logging.getLogger("app.pipeline.pipeline_api")

_runs: dict[str, dict[str, Any]] = {}


class QueueBus(EventBus):
    """Pushes serialised event dicts onto a thread-safe queue."""

    def __init__(self, event_queue: queue.Queue) -> None:
        super().__init__()
        self._q = event_queue

    def publish(self, event: PipelineEvent) -> None:
        self._q.put(
            {
                "type": event.event_type.value,
                "stage": event.stage,
                "execution_id": event.execution_id,
                "duration_ms": event.duration_ms,
                "status": event.status,
                "message": event.message,
                "timestamp": event.occurred_at,
            }
        )


app = FastAPI(title="YTBot Pipeline API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class StartRequest(BaseModel):
    prompt: str


@app.post("/api/pipeline/start")
async def start_pipeline(req: StartRequest) -> dict[str, str]:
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

    def _run() -> None:
        try:
            pipeline = create_pipeline(
                workspace_dir=f"workspace/{execution_id}",
                download_dir=f"workspace/{execution_id}/assets",
            )
            context = PipelineContext.bootstrap(
                req.prompt,
                config=PipelineConfig(workspace_dir=Path(f"workspace/{execution_id}")),
            )

            for stage in pipeline.stages:
                stage_name = stage.name
                context = context.with_stage_started(stage_name)

                event_queue.put(
                    {
                        "type": "stage.started",
                        "stage": stage_name,
                        "execution_id": execution_id,
                        "duration_ms": 0,
                        "timestamp": time.time(),
                    }
                )

                t0 = time.perf_counter()
                try:
                    context = stage.execute(context)
                except Exception as exc:
                    _LOG.exception("stage.failed stage=%s", stage_name)
                    context = context.with_stage_failed(stage_name, str(exc))
                    event_queue.put(
                        {
                            "type": "stage.failed",
                            "stage": stage_name,
                            "execution_id": execution_id,
                            "duration_ms": int((time.perf_counter() - t0) * 1000),
                            "message": str(exc),
                            "timestamp": time.time(),
                        }
                    )
                    break

                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                context = context.with_stage_completed(stage_name, duration_ms=elapsed_ms)
                event_queue.put(
                    {
                        "type": "stage.completed",
                        "stage": stage_name,
                        "execution_id": execution_id,
                        "duration_ms": elapsed_ms,
                        "timestamp": time.time(),
                    }
                )

            output_path: str | None = None
            if context.video_manifest:
                output_path = context.video_manifest.output_path
            has_errors = len(context.errors) > 0 or any(
                s == StageStatus.FAILED for s in context.stage_status.values()
            )
            final_status = "failed" if has_errors else "completed"

            run_record["status"] = final_status
            run_record["output_path"] = output_path

            event_queue.put(
                {
                    "type": f"pipeline.{final_status}",
                    "execution_id": execution_id,
                    "status": final_status,
                    "output_path": output_path,
                    "stages_completed": list(context.completed_stages),
                    "stages_failed": [
                        s for s, st in context.stage_status.items()
                        if st == StageStatus.FAILED
                    ],
                    "errors": list(context.errors),
                    "timestamp": time.time(),
                }
            )
        except Exception as exc:
            _LOG.exception("pipeline.thread.failed execution_id=%s", execution_id)
            run_record["status"] = "failed"
            run_record["error"] = str(exc)
            event_queue.put(
                {
                    "type": "pipeline.failed",
                    "execution_id": execution_id,
                    "error": str(exc),
                    "timestamp": time.time(),
                }
            )

    thread = threading.Thread(target=_run, daemon=True, name=f"pipeline-{execution_id}")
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
                event = q.get(timeout=2)
                yield f"data: {json.dumps(event, default=str)}\n\n"
                if event.get("type") in ("pipeline.completed", "pipeline.failed"):
                    break
            except queue.Empty:
                if run.get("status") in ("completed", "failed"):
                    break
                yield ": heartbeat\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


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
    workspace = Path(f"workspace/{execution_id}")
    file_path = workspace / filename
    if not file_path.exists():
        file_path = Path("workspace") / filename
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(str(file_path))


@app.get("/api/pipeline/output/{filename:path}")
async def serve_output_flat(filename: str) -> Response:
    file_path = Path("workspace") / filename
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(str(file_path))


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def run_server(host: str = "0.0.0.0", port: int = 8769) -> None:
    import uvicorn
    uvicorn.run(app, host=host, port=port, log_level="info")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="YTBot Pipeline API server")
    parser.add_argument("--host", default="0.0.0.0", help="Host to bind")
    parser.add_argument("--port", type=int, default=8769, help="Port to bind")
    args = parser.parse_args(argv)
    run_server(host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
