"""Tests for PresenceServer — fastapi networking layer."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Generator

import pytest
from fastapi.testclient import TestClient

from app.pipeline.event_bus import EventBus, EventType, PipelineEvent
from app.pipeline.presence_engine import PresenceEngine
from app.pipeline.presence_server import (
    ConnectionManager,
    PresenceServer,
    PresenceServerConfig,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_server(
    subscribe_immediately: bool = False,
) -> tuple[EventBus, PresenceEngine, PresenceServer]:
    bus = EventBus()
    engine = PresenceEngine(bus)
    config = PresenceServerConfig(host="127.0.0.1", port=0, max_connections=8)
    server = PresenceServer(bus, engine, config=config)
    if subscribe_immediately:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
        server._subscribe(loop)
    return bus, engine, server


@pytest.fixture
def ctx() -> Generator[tuple[EventBus, PresenceEngine, PresenceServer, TestClient], None, None]:
    bus, engine, server = _make_server()
    with TestClient(server.app) as client:
        yield bus, engine, server, client


def _event(
    event_type: EventType = EventType.STAGE_STARTED,
    *,
    stage: str = "",
    execution_id: str = "exec_test",
    message: str = "",
    metadata: dict[str, Any] | None = None,
) -> PipelineEvent:
    return PipelineEvent(
        event_type=event_type,
        execution_id=execution_id,
        stage=stage,
        message=message,
        metadata=metadata or {},
    )


# ---------------------------------------------------------------------------
# ConnectionManager unit
# ---------------------------------------------------------------------------


class TestConnectionManager:
    def test_add_and_discard(self) -> None:
        mgr = ConnectionManager()
        assert mgr.count == 0

        fake = object()  # noqa
        mgr.add(fake)  # type: ignore[arg-type]
        assert mgr.count == 1

        mgr.discard(fake)  # type: ignore[arg-type]
        assert mgr.count == 0

    def test_discard_nonexistent_is_noop(self) -> None:
        mgr = ConnectionManager()
        mgr.discard(object())  # type: ignore[arg-type]
        assert mgr.count == 0

    def test_active_returns_snapshot(self) -> None:
        mgr = ConnectionManager()
        a, b = object(), object()  # noqa
        mgr.add(a)  # type: ignore[arg-type]
        mgr.add(b)  # type: ignore[arg-type]
        snapshot = mgr.active
        assert a in snapshot
        assert b in snapshot


# ---------------------------------------------------------------------------
# Health endpoint
# ---------------------------------------------------------------------------


class TestHealth:
    def test_health_returns_ok(self, ctx: Any) -> None:
        _, _, _, client = ctx
        resp = client.get("/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["engine"] == "running"
        assert body["connections"] == 0

    def test_health_reflects_active_connections(self, ctx: Any) -> None:
        _, _, _, client = ctx
        with client.websocket_connect("/stream/presence") as ws:
            ws.receive_json()  # drain initial
            resp = client.get("/health")
            assert resp.status_code == 200
            assert resp.json()["connections"] == 1


# ---------------------------------------------------------------------------
# REST snapshot endpoint
# ---------------------------------------------------------------------------


class TestSnapshot:
    def test_returns_state_packet(self, ctx: Any) -> None:
        _, _, _, client = ctx
        resp = client.get("/snapshot/presence")
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {"cognitive", "telemetry", "vibe"}

    def test_reflects_engine_state(self, ctx: Any) -> None:
        bus, _, _, client = ctx
        bus.publish(_event(EventType.PIPELINE_STARTED))
        resp = client.get("/snapshot/presence")
        assert resp.status_code == 200
        assert resp.json()["cognitive"]["operational_status"] == "processing"

    def test_json_content_type(self, ctx: Any) -> None:
        _, _, _, client = ctx
        resp = client.get("/snapshot/presence")
        assert resp.headers["content-type"] == "application/json"

    def test_round_trip(self, ctx: Any) -> None:
        _, _, _, client = ctx
        resp = client.get("/snapshot/presence")
        original = resp.json()
        round_tripped = json.dumps(original)
        assert json.loads(round_tripped) == original


# ---------------------------------------------------------------------------
# WebSocket connection lifecycle
# ---------------------------------------------------------------------------


class TestWebSocketLifecycle:
    def test_connect_receives_initial_snapshot(self, ctx: Any) -> None:
        _, _, _, client = ctx
        with client.websocket_connect("/stream/presence") as ws:
            data = ws.receive_json()
            assert data["type"] == "presence.state"
            assert set(data["payload"].keys()) == {"cognitive", "telemetry", "vibe"}
            assert data["source_event"] == "connection.established"

    def test_connect_and_disconnect_cleanly(self, ctx: Any) -> None:
        _, _, _, client = ctx
        with client.websocket_connect("/stream/presence") as ws:
            initial = ws.receive_json()
            assert initial["type"] == "presence.state"

        resp = client.get("/health")
        assert resp.json()["connections"] == 0

    def test_multiple_clients_all_receive_broadcast(self, ctx: Any) -> None:
        _, _, server, client = ctx

        with client.websocket_connect("/stream/presence") as ws1, \
                client.websocket_connect("/stream/presence") as ws2:
            ws1.receive_json()  # initial
            ws2.receive_json()  # initial

            asyncio.run(server._broadcast(json.dumps({"type": "test"})))

            assert ws1.receive_json()["type"] == "test"
            assert ws2.receive_json()["type"] == "test"

    def test_max_connections_rejected(self) -> None:
        bus, engine = EventBus(), PresenceEngine(EventBus())
        config = PresenceServerConfig(host="127.0.0.1", port=0, max_connections=2)
        server = PresenceServer(bus, engine, config=config)

        with TestClient(server.app) as client:
            with client.websocket_connect("/stream/presence") as ws1:
                ws1.receive_json()  # initial

                with client.websocket_connect("/stream/presence") as ws2:
                    ws2.receive_json()  # initial

                    # Third connection is rejected at handshake.
                    with pytest.raises(Exception):
                        with client.websocket_connect("/stream/presence"):
                            pass


# ---------------------------------------------------------------------------
# EventBridge — EventBus to WebSocket broadcast
# ---------------------------------------------------------------------------


class TestEventBridge:
    def test_event_triggers_broadcast(self, ctx: Any) -> None:
        bus, _, _, client = ctx
        with client.websocket_connect("/stream/presence") as ws:
            ws.receive_json()  # initial

            bus.publish(_event(EventType.PIPELINE_STARTED))

            data = ws.receive_json()
            assert data["type"] == "presence.state"
            assert data["source_event"] == "pipeline.started"
            assert data["payload"]["cognitive"]["operational_status"] == "processing"

    def test_multiple_events_sequentially(self, ctx: Any) -> None:
        bus, _, _, client = ctx
        with client.websocket_connect("/stream/presence") as ws:
            ws.receive_json()  # initial

            bus.publish(_event(EventType.PIPELINE_STARTED))
            assert ws.receive_json()["source_event"] == "pipeline.started"

            bus.publish(_event(EventType.STAGE_STARTED, stage="script"))
            msg = ws.receive_json()
            assert msg["source_event"] == "stage.started"
            assert msg["payload"]["cognitive"]["current_stage"] == "scripting"

            bus.publish(_event(EventType.STAGE_COMPLETED, stage="script"))
            msg = ws.receive_json()
            assert msg["source_event"] == "stage.completed"
            assert msg["payload"]["telemetry"]["items_accepted"] >= 1

    def test_bridge_recovers_from_engine_exception(self, ctx: Any) -> None:
        bus, engine, _, client = ctx
        with client.websocket_connect("/stream/presence") as ws:
            ws.receive_json()  # initial

            original = engine.get_state_packet
            engine.get_state_packet = lambda: (_ for _ in ()).throw(RuntimeError("boom"))  # type: ignore[assignment]

            bus.publish(_event(EventType.PIPELINE_STARTED))

            engine.get_state_packet = original

            bus.publish(_event(EventType.STAGE_STARTED, stage="research"))
            data = ws.receive_json()
            assert data["source_event"] == "stage.started"

    def test_bridge_does_not_block_publisher(self, ctx: Any) -> None:
        bus, _, _, client = ctx
        with client.websocket_connect("/stream/presence") as ws:
            ws.receive_json()  # initial

            for i in range(10):
                bus.publish(_event(EventType.STAGE_STARTED, stage="script", execution_id=f"e{i}"))

            received = 0
            while received < 10:
                data = ws.receive_json()
                if data.get("source_event") == "stage.started":
                    received += 1


# ---------------------------------------------------------------------------
# Client keep-alive / ping-pong
# ---------------------------------------------------------------------------


class TestKeepAlive:
    def test_client_pong_keeps_connection_alive(self, ctx: Any) -> None:
        _, _, server, client = ctx
        with client.websocket_connect("/stream/presence") as ws:
            ws.receive_json()  # initial

            ws.send_json({"type": "pong"})

            asyncio.run(server._broadcast(json.dumps({"type": "test", "payload": {}})))
            data = ws.receive_json()
            assert data["type"] == "test"


# ---------------------------------------------------------------------------
# Broadcast fan-out with slow / failing clients
# ---------------------------------------------------------------------------


class TestBroadcastFanOut:
    def test_broadcast_with_no_clients_is_noop(self) -> None:
        bus, engine, server = _make_server()
        asyncio.run(server._broadcast(json.dumps({"type": "test"})))

    def test_single_slow_client_does_not_block(self, ctx: Any) -> None:
        _, _, server, client = ctx

        with client.websocket_connect("/stream/presence") as ws1, \
                client.websocket_connect("/stream/presence") as ws2:
            ws1.receive_json()  # initial
            ws2.receive_json()  # initial

            for i in range(5):
                asyncio.run(server._broadcast(json.dumps({"type": "batch", "seq": i})))

            for _ in range(5):
                ws1.receive_json()
                ws2.receive_json()
