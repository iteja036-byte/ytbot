"""Step 11: Final integration test — fast mock version verifying SSE contract."""
from __future__ import annotations

import json
from unittest.mock import patch, MagicMock

from fastapi.testclient import TestClient

from app.main import app


class TestSSEPipelineIntegrationFast:
    """Fast integration test using mocks to verify EventV1 schema and scene payload."""

    def test_sse_events_have_schema_version_and_scene_payload(self) -> None:
        """Mocked pipeline: verify SSE events are EventV1 with scene progress payload."""
        client = TestClient(app)

        # Mock the modular orchestrator to avoid LLM calls and video generation
        with patch("app.main._run_modular_orchestrator") as mock_run:
            def _fake_orchestrator(
                prompt: str,
                event_queue: object,
                execution_id: str,
                run_record: dict,
            ) -> None:
                from datetime import datetime, timezone
                from app.pipeline.event_bus import PipelineEvent, EventType

                event_queue.put(PipelineEvent(
                    event_type=EventType.PIPELINE_STARTED,
                    execution_id=execution_id,
                    stage="pipeline",
                    message="Starting pipeline...",
                    occurred_at=datetime.now(timezone.utc).isoformat(),
                ).to_dict())

                # Scene progress events (PENDING -> GENERATING -> COMPLETE)
                event_queue.put(PipelineEvent(
                    event_type=EventType.SCENE_PROGRESS,
                    execution_id=execution_id,
                    stage="video_generation",
                    message="scene=scene-001 phase=planned",
                    occurred_at=datetime.now(timezone.utc).isoformat(),
                    metadata={
                        "scene_id": "scene-001",
                        "status": "PENDING",
                        "phase": "planned",
                        "progress": 0.0,
                        "prompt": "A cinematic sunrise scene.",
                        "visual_prompt": "A cinematic sunrise scene.",
                        "voiceover": "",
                        "sound_design": "",
                        "started_at": "",
                        "completed_at": "",
                        "output_path": "",
                    },
                ).to_dict())

                event_queue.put(PipelineEvent(
                    event_type=EventType.SCENE_PROGRESS,
                    execution_id=execution_id,
                    stage="video_generation",
                    message="scene=scene-001 phase=processing",
                    occurred_at=datetime.now(timezone.utc).isoformat(),
                    metadata={
                        "scene_id": "scene-001",
                        "status": "GENERATING",
                        "phase": "processing",
                        "progress": 0.5,
                        "prompt": "A cinematic sunrise scene.",
                        "visual_prompt": "A cinematic sunrise scene.",
                        "voiceover": "",
                        "sound_design": "",
                        "started_at": "2026-01-01T00:00:00Z",
                        "completed_at": "",
                        "output_path": "",
                    },
                ).to_dict())

                event_queue.put(PipelineEvent(
                    event_type=EventType.SCENE_PROGRESS,
                    execution_id=execution_id,
                    stage="video_generation",
                    message="scene=scene-001 phase=complete",
                    occurred_at=datetime.now(timezone.utc).isoformat(),
                    metadata={
                        "scene_id": "scene-001",
                        "status": "COMPLETE",
                        "phase": "complete",
                        "progress": 1.0,
                        "prompt": "A cinematic sunrise scene.",
                        "visual_prompt": "A cinematic sunrise scene.",
                        "voiceover": "",
                        "sound_design": "",
                        "started_at": "2026-01-01T00:00:00Z",
                        "completed_at": "2026-01-01T00:00:05Z",
                        "output_path": "/tmp/test.mp4",
                    },
                ).to_dict())

                event_queue.put(PipelineEvent(
                    event_type=EventType.PIPELINE_COMPLETED,
                    execution_id=execution_id,
                    stage="pipeline",
                    message="Pipeline completed",
                    occurred_at=datetime.now(timezone.utc).isoformat(),
                    status="completed",
                    metadata={
                        "duration_ms": 0,
                        "status": "completed",
                    },
                ).to_dict())

                run_record["status"] = "completed"
                run_record["output_path"] = "/tmp/test.mp4"

            mock_run.side_effect = _fake_orchestrator

            # 1. Start pipeline
            resp = client.post("/api/generate", json={"prompt": "A cinematic sunrise scene."})
            assert resp.status_code == 200
            execution_id = resp.json()["execution_id"]

            # 2. Stream SSE
            events = []
            with client.stream("GET", f"/api/pipeline/{execution_id}/stream") as stream:
                for line in stream.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    try:
                        event = json.loads(line[5:].strip())
                        events.append(event)
                    except json.JSONDecodeError:
                        continue

                    # Break on terminal event
                    if event.get("event_type") in ("pipeline.completed", "pipeline.failed"):
                        break

            # 3. Assertions
            assert len(events) >= 4, f"expected at least 4 events, got {len(events)}: {events}"

            # Every event has schema_version == "1.0"
            for ev in events:
                assert ev.get("schema_version") == "1.0", f"missing schema_version: {ev}"

            # SCENE_PROGRESS events exist with enriched payload
            scene_events = [e for e in events if e.get("event_type") == "scene.progress"]
            assert len(scene_events) >= 3, f"expected at least 3 scene events, got {len(scene_events)}"

            # Check that we have PENDING, GENERATING, COMPLETE statuses
            statuses = [e["payload"]["status"] for e in scene_events if "payload" in e]
            assert "PENDING" in statuses, f"no PENDING status found in {statuses}"
            assert "GENERATING" in statuses, f"no GENERATING status found in {statuses}"
            assert "COMPLETE" in statuses, f"no COMPLETE status found in {statuses}"

            # Check that scene payload contains expected fields
            for event in scene_events:
                payload = event.get("payload", {})
                assert "scene_id" in payload
                assert "prompt" in payload
                assert "visual_prompt" in payload
                assert "voiceover" in payload
                assert "sound_design" in payload
                assert "started_at" in payload
                assert "completed_at" in payload
                assert "output_path" in payload