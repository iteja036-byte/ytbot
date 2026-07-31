from __future__ import annotations

import asyncio
import json
import logging
import signal
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Set

import websockets
from websockets.asyncio.server import ServerConnection
from websockets.asyncio.server import Server as WsServer

from app.pipeline.event_bus import EventBus, PipelineEvent
from app.pipeline.character_engine import CharacterOutput

_LOG = logging.getLogger("app.pipeline.ws_server")

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WSServerConfig:
    host: str = "0.0.0.0"
    port: int = 8765
    heartbeat_interval_sec: float = 12.0
    ping_timeout_sec: float = 6.0
    max_unanswered_pings: int = 3
    max_connections: int = 256
    send_chunk_size_bytes: int = 65536


# ---------------------------------------------------------------------------
# JSON payload builders
# ---------------------------------------------------------------------------

_PIPELINE_META_FIELDS = frozenset({
    "stage_name", "percent_complete", "expected_duration_ms",
    "motivational_seed_context", "current_subtask_description",
    "error_message", "retry_attempt_count", "backoff_seconds",
    "terminal_error_code", "user_action_required",
    "execution_time_ms", "asset_output_summary",
})


def _build_pipeline_message(event: PipelineEvent) -> str:
    """Serialize a PipelineEvent into a compact JSON broadcast message."""
    body: dict[str, Any] = {
        "type": event.event_type.value,
        "stage": event.stage,
        "executionId": event.execution_id,
        "durationMs": event.duration_ms,
        "status": event.status,
        "message": event.message,
        "timestamp": event.occurred_at,
    }

    # Flatten typed payload fields from metadata into the top-level body
    # so the frontend receives them without an extra nesting layer.
    if event.metadata:
        meta = dict(event.metadata)
        for key in _PIPELINE_META_FIELDS:
            if key in meta:
                body[key] = meta[key]

    return json.dumps(body, separators=(",", ":"), ensure_ascii=False)


def _build_character_message(output: CharacterOutput) -> str:
    return json.dumps({
        "type": "character.state",
        "mood": output.mood.value,
        "animationToken": output.animation_token,
        "speechText": output.speech_text,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }, separators=(",", ":"), ensure_ascii=False)


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------


class CharacterWSServer:
    """Async WebSocket server that bridges pipeline events to UI clients.

    Architecture
    ------------
    *accept*  → per-connection coroutine (infinite read loop)
    *queue*   → single ``asyncio.Queue`` decouples producers from fan-out
    *fan-out* → single broadcaster coroutine drains the queue and sends
                to every connected client concurrently
    *ping*    → ``websockets`` protocol-level ping with configurable timeout
    *bridge*  → sync-to-async bridge via ``run_coroutine_threadsafe`` for
                the synchronous ``EventBus.subscribe`` callback
    """

    def __init__(
        self,
        *,
        event_bus: EventBus | None = None,
        config: WSServerConfig | None = None,
    ) -> None:
        self._config = config or WSServerConfig()
        self._event_bus = event_bus
        self._shutdown = asyncio.Event()
        self._queue: asyncio.Queue[str] = asyncio.Queue(maxsize=1024)
        self._server: WsServer | None = None
        self._connections: Set[ServerConnection] = set()

    # -- public lifecycle ----------------------------------------------------

    async def start(self) -> None:
        """Start the WebSocket server and background tasks.

        Blocks until :meth:`stop` is called or the process receives SIGINT.
        """
        self._server = await websockets.asyncio.server.serve(
            self._on_connect,
            self._config.host,
            self._config.port,
            max_size=self._config.send_chunk_size_bytes,
            ping_interval=None,          # we manage heartbeat ourselves
            ping_timeout=None,
        )

        _LOG.info(
            "ws_server.started host=%s port=%d max_connections=%d",
            self._config.host,
            self._config.port,
            self._config.max_connections,
        )

        # Register signal handlers for graceful shutdown.
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, self._signal_stop)
            except NotImplementedError:
                pass  # Windows or non-UNIX

        # Subscribe to the EventBus (synchronous callback → async bridge).
        if self._event_bus is not None:
            self._event_bus.subscribe(handler=self._make_event_bridge(loop))

        # Fan-out + heartbeat run as long-lived background tasks.
        async with asyncio.TaskGroup() as tg:
            tg.create_task(self._broadcast_loop())
            tg.create_task(self._heartbeat_loop())
            await self._shutdown.wait()

    async def stop(self) -> None:
        """Gracefully shut down — close all connections and the listener."""
        if self._shutdown.is_set():
            return
        _LOG.info("ws_server.shutting_down connections=%d", len(self._connections))

        self._shutdown.set()

        # Close every client socket.
        for conn in list(self._connections):
            try:
                await conn.close(code=1001, reason="Server shutting down")
            except Exception:
                pass
        self._connections.clear()

        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    # -- external broadcast helpers ------------------------------------------

    async def broadcast_character(self, output: CharacterOutput) -> None:
        """Queue a character-state update for all connected clients."""
        msg = _build_character_message(output)
        await self._put_or_drop(msg)

    async def broadcast_json(self, body: dict[str, Any]) -> None:
        """Queue an arbitrary JSON message."""
        msg = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
        await self._put_or_drop(msg)

    # -- internal ------------------------------------------------------------

    async def _put_or_drop(self, msg: str) -> None:
        """Enqueue a message; silently drop if the queue is full."""
        try:
            self._queue.put_nowait(msg)
        except asyncio.QueueFull:
            _LOG.warning("ws_server.queue_full dropping_message len=%d", len(msg))

    def _signal_stop(self) -> None:
        """Called by the signal handler — schedules shutdown on the event loop."""
        asyncio.create_task(self.stop())

    def _make_event_bridge(self, loop: asyncio.AbstractEventLoop):
        """Return a synchronous callback that bridges into the async queue."""
        def bridge(event: PipelineEvent) -> None:
            msg = _build_pipeline_message(event)
            asyncio.run_coroutine_threadsafe(
                self._put_or_drop(msg), loop,
            )
        return bridge

    # -- per-connection handler ----------------------------------------------

    async def _on_connect(self, conn: ServerConnection) -> None:
        """Handle a newly opened WebSocket connection."""
        if len(self._connections) >= self._config.max_connections:
            _LOG.warning("ws_server.connection_rejected limit=%d", self._config.max_connections)
            await conn.close(code=1013, reason="Too many connections")
            return

        self._connections.add(conn)
        remote = conn.remote_address
        _LOG.info("ws_client.connected remote=%s total=%d", remote, len(self._connections))

        # Send a handshake confirmation.
        await conn.send(json.dumps({
            "type": "connection.established",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }))

        try:
            # The client may send pong responses or other commands.
            # We read in a loop so the connection stays open until the
            # client disconnects.
            async for raw in conn:
                try:
                    data = json.loads(raw)
                    if data.get("type") == "pong":
                        pass  # tracked implicitly via websocket ping/pong
                except json.JSONDecodeError:
                    pass
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self._connections.discard(conn)
            _LOG.info("ws_client.disconnected remote=%s total=%d", remote, len(self._connections))

    # -- heartbeat -----------------------------------------------------------

    async def _heartbeat_loop(self) -> None:
        """Periodically ping every connection; evict stale ones.

        Uses the WebSocket protocol-level ping frame (opcode 0x9) which is
        more reliable than application-level JSON messages because the
        TCP stack handles timeouts natively.
        """
        unanswered: dict[ServerConnection, int] = {}

        while not self._shutdown.is_set():
            await asyncio.sleep(self._config.heartbeat_interval_sec)

            stale: list[ServerConnection] = []
            for conn in list(self._connections):
                try:
                    await asyncio.wait_for(
                        conn.ping(),
                        timeout=self._config.ping_timeout_sec,
                    )
                    unanswered[conn] = 0
                except Exception:
                    count = unanswered.get(conn, 0) + 1
                    unanswered[conn] = count
                    if count >= self._config.max_unanswered_pings:
                        stale.append(conn)
                        _LOG.warning(
                            "ws_client.heartbeat_evict remote=%s failures=%d",
                            conn.remote_address, count,
                        )

            for conn in stale:
                self._connections.discard(conn)
                unanswered.pop(conn, None)
                try:
                    await conn.close(code=1008, reason="Heartbeat timeout")
                except Exception:
                    pass

    # -- fan-out broadcast ---------------------------------------------------

    async def _broadcast_loop(self) -> None:
        """Drain the queue and deliver each message to every connection.

        Uses ``asyncio.gather`` so a single slow client does not block
        the others.
        """
        while not self._shutdown.is_set():
            try:
                msg = await asyncio.wait_for(self._queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue

            if not self._connections:
                continue

            dead: list[ServerConnection] = []
            coros = []
            for conn in list(self._connections):
                coros.append(self._safe_send(conn, msg, dead))

            await asyncio.gather(*coros, return_exceptions=True)

            for conn in dead:
                self._connections.discard(conn)

    @staticmethod
    async def _safe_send(
        conn: ServerConnection,
        msg: str,
        dead: list[ServerConnection],
    ) -> None:
        """Send a single message; collect the connection on failure."""
        try:
            await conn.send(msg)
        except Exception:
            dead.append(conn)


# ---------------------------------------------------------------------------
# Convenience runner
# ---------------------------------------------------------------------------


async def run_server(
    *,
    event_bus: EventBus | None = None,
    host: str = "0.0.0.0",
    port: int = 8765,
) -> None:
    """Start the WebSocket server and block until cancelled."""
    config = WSServerConfig(host=host, port=port)
    server = CharacterWSServer(event_bus=event_bus, config=config)
    await server.start()
