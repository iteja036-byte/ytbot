from __future__ import annotations

import asyncio
import json

import pytest
import websockets

from app.pipeline.ws_server import (
    CharacterWSServer,
    WSServerConfig,
    _build_pipeline_message,
    _build_character_message,
)
from app.pipeline.event_bus import EventBus, EventType, PipelineEvent
from app.pipeline.character_engine import CharacterMood, CharacterOutput


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def free_port(unused_tcp_port_factory):
    return unused_tcp_port_factory()


async def _recv_json(ws, timeout: float = 3.0) -> dict:
    raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
    return json.loads(raw)


# ---------------------------------------------------------------------------
# Serialization unit tests
# ---------------------------------------------------------------------------


class TestSerializePipelineEvent:
    def test_minimal_event(self) -> None:
        event = PipelineEvent(
            event_type=EventType.STAGE_STARTED,
            execution_id="exec_001",
            stage="planner",
            occurred_at="2026-07-11T12:00:00+00:00",
            duration_ms=0,
            status="started",
        )
        msg = _build_pipeline_message(event)
        data = json.loads(msg)
        assert data["type"] == "stage.started"
        assert data["stage"] == "planner"
        assert data["executionId"] == "exec_001"
        assert data["durationMs"] == 0
        assert data["status"] == "started"

    def test_with_metadata_fields(self) -> None:
        event = PipelineEvent(
            event_type=EventType.STAGE_COMPLETED,
            execution_id="exec_002",
            stage="script",
            occurred_at="2026-07-11T12:01:00+00:00",
            duration_ms=3200,
            status="completed",
            metadata={
                "execution_time_ms": 3200,
                "asset_output_summary": "scenes=8, words=1450",
                "ignored_field": "should_not_appear",
            },
        )
        msg = _build_pipeline_message(event)
        data = json.loads(msg)
        # Typed fields should be flattened
        assert data["execution_time_ms"] == 3200
        assert data["asset_output_summary"] == "scenes=8, words=1450"
        # Non-typed fields should NOT appear
        assert "ignored_field" not in data

    def test_compact_json(self) -> None:
        event = PipelineEvent(
            event_type=EventType.STAGE_STARTED,
            execution_id="exec_003",
            stage="research",
        )
        msg = _build_pipeline_message(event)
        # separators=(",", ":") — no spaces
        assert ": " not in msg
        assert ', "' not in msg

    def test_empty_event(self) -> None:
        event = PipelineEvent(
            event_type=EventType.PIPELINE_STARTED,
            execution_id="exec_000",
        )
        msg = _build_pipeline_message(event)
        data = json.loads(msg)
        assert data["type"] == "pipeline.started"
        assert data["stage"] is None


class TestSerializeCharacterOutput:
    def test_minimal_output(self) -> None:
        output = CharacterOutput(
            mood=CharacterMood.FOCUS_CHARGING,
            animation_token="focus_intensify",
            speech_text="Processing the timeline.",
        )
        msg = _build_character_message(output)
        data = json.loads(msg)
        assert data["type"] == "character.state"
        assert data["mood"] == "focus_charging"
        assert data["animationToken"] == "focus_intensify"
        assert data["speechText"] == "Processing the timeline."

    def test_triumph_output(self) -> None:
        output = CharacterOutput(
            mood=CharacterMood.CELEBRATING,
            animation_token="celebrate_burst",
            speech_text="Flawless execution.",
        )
        msg = _build_character_message(output)
        data = json.loads(msg)
        assert data["mood"] == "celebrating"
        assert data["animationToken"] == "celebrate_burst"


# ---------------------------------------------------------------------------
# Integration tests
# ---------------------------------------------------------------------------


class TestCharacterWSServer:
    """End-to-end tests using a real in-process server + client connections."""

    @pytest.mark.asyncio
    async def test_server_start_stop(self, free_port) -> None:
        server = CharacterWSServer(config=WSServerConfig(port=free_port, heartbeat_interval_sec=60))
        task = asyncio.create_task(server.start())
        await asyncio.sleep(0.2)  # let the server bind

        # Connect a client
        uri = f"ws://127.0.0.1:{free_port}"
        async with websockets.connect(uri) as ws:
            handshake = await _recv_json(ws)
            assert handshake["type"] == "connection.established"

        await server.stop()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    @pytest.mark.asyncio
    async def test_multiple_clients_receive_broadcast(self, free_port) -> None:
        server = CharacterWSServer(config=WSServerConfig(port=free_port, heartbeat_interval_sec=60))
        task = asyncio.create_task(server.start())
        await asyncio.sleep(0.2)

        uri = f"ws://127.0.0.1:{free_port}"
        async with (
            websockets.connect(uri) as ws1,
            websockets.connect(uri) as ws2,
        ):
            await _recv_json(ws1)  # handshake
            await _recv_json(ws2)

            # Broadcast a character output
            output = CharacterOutput(
                mood=CharacterMood.FOCUS_CHARGING,
                animation_token="focus_scan",
                speech_text="Scanning data streams.",
            )
            await server.broadcast_character(output)

            msg1 = await _recv_json(ws1)
            msg2 = await _recv_json(ws2)
            assert msg1["speechText"] == "Scanning data streams."
            assert msg1 == msg2

        await server.stop()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    @pytest.mark.asyncio
    async def test_event_bus_integration(self, free_port) -> None:
        """Pipeline events published to the EventBus arrive at connected clients."""
        event_bus = EventBus()
        server = CharacterWSServer(
            event_bus=event_bus,
            config=WSServerConfig(port=free_port, heartbeat_interval_sec=60),
        )
        task = asyncio.create_task(server.start())
        await asyncio.sleep(0.3)

        uri = f"ws://127.0.0.1:{free_port}"
        async with websockets.connect(uri) as ws:
            await _recv_json(ws)  # handshake

            # Publish an event via the bus
            event_bus.publish(PipelineEvent(
                event_type=EventType.STAGE_STARTED,
                execution_id="exec_int",
                stage="planner",
                metadata={
                    "stage_name": "planner",
                    "expected_duration_ms": 2000,
                    "motivational_seed_context": "Analyzing intent",
                },
            ))

            msg = await _recv_json(ws)
            assert msg["type"] == "stage.started"
            assert msg["stage"] == "planner"
            assert msg["expected_duration_ms"] == 2000
            assert msg["motivational_seed_context"] == "Analyzing intent"

        await server.stop()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    @pytest.mark.asyncio
    async def test_connection_limit(self, free_port) -> None:
        server = CharacterWSServer(
            config=WSServerConfig(port=free_port, max_connections=1, heartbeat_interval_sec=60),
        )
        task = asyncio.create_task(server.start())
        await asyncio.sleep(0.2)

        uri = f"ws://127.0.0.1:{free_port}"

        # First connection succeeds
        async with websockets.connect(uri) as ws1:
            await _recv_json(ws1)

            # Second connection should be rejected
            with pytest.raises(websockets.exceptions.ConnectionClosed):
                async with websockets.connect(uri) as ws2:
                    await _recv_json(ws2)

        await server.stop()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    @pytest.mark.asyncio
    async def test_client_disconnect_does_not_break_server(self, free_port) -> None:
        """Server continues running after a client drops."""
        server = CharacterWSServer(config=WSServerConfig(port=free_port, heartbeat_interval_sec=60))
        task = asyncio.create_task(server.start())
        await asyncio.sleep(0.2)

        uri = f"ws://127.0.0.1:{free_port}"

        # Connect and disconnect several clients
        for _ in range(5):
            async with websockets.connect(uri) as ws:
                await _recv_json(ws)

        # Server should still be alive
        async with websockets.connect(uri) as ws:
            handshake = await _recv_json(ws)
            assert handshake["type"] == "connection.established"

        await server.stop()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    @pytest.mark.asyncio
    async def test_broadcast_json_utility(self, free_port) -> None:
        server = CharacterWSServer(config=WSServerConfig(port=free_port, heartbeat_interval_sec=60))
        task = asyncio.create_task(server.start())
        await asyncio.sleep(0.2)

        uri = f"ws://127.0.0.1:{free_port}"
        async with websockets.connect(uri) as ws:
            await _recv_json(ws)

            await server.broadcast_json({
                "type": "custom.event",
                "value": 42,
            })

            msg = await _recv_json(ws)
            assert msg["type"] == "custom.event"
            assert msg["value"] == 42

        await server.stop()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    @pytest.mark.asyncio
    async def test_broadcast_to_no_clients_does_not_error(self, free_port) -> None:
        """Sending a broadcast with zero connected clients is a no-op."""
        server = CharacterWSServer(config=WSServerConfig(port=free_port, heartbeat_interval_sec=60))
        task = asyncio.create_task(server.start())
        await asyncio.sleep(0.2)

        output = CharacterOutput(
            mood=CharacterMood.IDLE,
            animation_token="idle_breathe",
            speech_text="Awaiting command.",
        )
        # Should not raise
        await server.broadcast_character(output)

        await server.stop()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    @pytest.mark.asyncio
    async def test_shutdown_with_active_clients(self, free_port) -> None:
        """Server stops cleanly even with active connections."""
        server = CharacterWSServer(config=WSServerConfig(port=free_port, heartbeat_interval_sec=60))
        task = asyncio.create_task(server.start())
        await asyncio.sleep(0.2)

        uri = f"ws://127.0.0.1:{free_port}"
        async with websockets.connect(uri) as ws:
            await _recv_json(ws)
            await server.stop()  # should not hang
            # Connection should be closed
            with pytest.raises(websockets.exceptions.ConnectionClosed):
                await ws.recv()

        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    @pytest.mark.asyncio
    async def test_event_bus_disconnect_reconnect(self, free_port) -> None:
        """Events still flow after a client reconnects."""
        event_bus = EventBus()
        server = CharacterWSServer(
            event_bus=event_bus,
            config=WSServerConfig(port=free_port, heartbeat_interval_sec=60),
        )
        task = asyncio.create_task(server.start())
        await asyncio.sleep(0.3)

        uri = f"ws://127.0.0.1:{free_port}"

        # First client
        async with websockets.connect(uri) as ws1:
            await _recv_json(ws1)
            event_bus.publish(PipelineEvent(
                event_type=EventType.STAGE_STARTED,
                execution_id="exec_1",
                stage="planner",
            ))
            msg1 = await _recv_json(ws1)
            assert msg1["stage"] == "planner"

        # Second client after disconnect
        async with websockets.connect(uri) as ws2:
            await _recv_json(ws2)
            event_bus.publish(PipelineEvent(
                event_type=EventType.STAGE_COMPLETED,
                execution_id="exec_2",
                stage="planner",
                duration_ms=2100,
            ))
            msg2 = await _recv_json(ws2)
            assert msg2["type"] == "stage.completed"
            assert msg2["stage"] == "planner"

        await server.stop()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
