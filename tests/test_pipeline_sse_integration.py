"""Step 11: Final integration test — SSE endpoint emits EventV1 with
enriched scene payload (single scene, stub provider, no GPU)."""
from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import _run_modular_orchestrator, app


class TestSSEPipelineIntegration:
    """End-to-end: POST /api/generate -> SSE stream -> EventV1 with scene progress."""

    def test_sse_events_have_schema_version_and_scene_payload(self, tmp_path: Path) -> None:
        """Single scene, stub provider → all SSE events are EventV1 with
        schema_version=="1.0" and SCENE_PROGRESS carries scene_id/status/phase."""
        client = TestClient(app)

        # 1. Start pipeline
        resp = client.post("/api/generate", json={"prompt": "A single cinematic sunrise scene."})
        assert resp.status_code == 200
        execution_id = resp.json()["execution_id"]

        # 2. Stream SSE
        events: list[dict] = []
        with client.stream("GET", f"/api/pipeline/{execution_id}/stream") as stream:
            for line in stream.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:].strip())
                    events.append(event)
                except json.JSONDecodeError:
                    continue

                # Terminal condition
                if event.get("event_type") in ("pipeline.completed", "pipeline.failed"):
                    break

        # 3. Assertions
        assert events, "no SSE events received"

        # Every event has schema_version == "1.0"
        for ev in events:
            assert ev.get("schema_version") == "1.0", f"missing schema_version: {ev}"

        # SCENE_PROGRESS events exist with enriched payload
        scene_events = [e for e in events if e.get("event_type") == "scene.progress"]
        assert scene_events, "no SCENE_PROGRESS events"

        # At least one scene event has scene_id, status, phase
        enriched = [
            e for e in scene_events
            if "scene_id" in e.get("payload", {})
            and "status" in e.get("payload", {})
            and "phase" in e.get("payload", {})
        ]
        assert enriched, "SCENE_PROGRESS missing scene_id/status/phase in payload"

        # Status values are valid
        for ev in enriched:
            assert ev["payload"]["status"] in ("PENDING", "GENERATING", "COMPLETE", "FAILED")
            assert ev["payload"]["phase"] in (
                "planned", "workflow_creation", "upload", "queued",
                "processing", "downloading", "complete", "failed"
            )

        # Pipeline completed successfully (stub provider)
        assert any(e.get("event_type") == "pipeline.completed" for e in events)