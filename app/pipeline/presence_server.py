from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from app.pipeline.event_bus import EventBus, EventType, PipelineEvent
from app.pipeline.presence_engine import PresenceEngine

_LOG = logging.getLogger("app.pipeline.presence_server")

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PresenceServerConfig:
    host: str = "0.0.0.0"
    port: int = 8766
    max_connections: int = 256
    ping_interval_sec: float = 25.0


# ---------------------------------------------------------------------------
# Connection manager
# ---------------------------------------------------------------------------


class ConnectionManager:
    """O(1) add/remove tracking of active WebSocket connections."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    def add(self, ws: WebSocket) -> None:
        self._connections.add(ws)

    def discard(self, ws: WebSocket) -> None:
        self._connections.discard(ws)

    @property
    def active(self) -> set[WebSocket]:
        return self._connections

    @property
    def count(self) -> int:
        return len(self._connections)


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------


class PresenceServer:
    """Async networking layer that exposes PresenceEngine live state.

    Endpoints
    ---------
    ``GET /snapshot/presence``
        Returns the latest ``PresenceEngine`` state packet as JSON.

    ``WS /stream/presence``
        Persistent WebSocket that delivers every state update as a JSON
        message with the envelope::

            {"type": "presence.state", "payload": {...}, "source_event": "..."}

    Architecture
    ------------
    *Subscription*
        Subscribes to the same ``EventBus`` event types as the engine.
        Because handlers run *in-order* on the same thread, the engine
        always finishes its state transition before the server reads it.

    *Fan-out*
        ``asyncio.gather`` broadcasts each message to all connected clients
        concurrently — a single slow client cannot block the others.

    *Lifecycle*
        Connections are registered on accept and discarded on any error.
        Unresponsive clients are eventually pruned by the read-timeout path.
    """

    def __init__(
        self,
        event_bus: EventBus,
        presence_engine: PresenceEngine,
        config: PresenceServerConfig | None = None,
    ) -> None:
        self._engine = presence_engine
        self._config = config or PresenceServerConfig()
        self._connections = ConnectionManager()
        self._event_bus = event_bus
        self._app = self._build_app()

    # -- public ----------------------------------------------------------------

    @property
    def app(self) -> FastAPI:
        return self._app

    async def run(self, *, host: str | None = None, port: int | None = None) -> None:
        """Start uvicorn and block until cancelled."""
        config = uvicorn.Config(
            self._app,
            host=host or self._config.host,
            port=port or self._config.port,
            log_level="info",
            ws_max_size=65536,
        )
        server = uvicorn.Server(config)
        await server.serve()

    # -- FastAPI application ---------------------------------------------------

    def _build_app(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(app: FastAPI):
            loop = asyncio.get_running_loop()
            self._subscribe(loop)
            _LOG.info("presence_server.started host=%s port=%d", self._config.host, self._config.port)
            yield
            _LOG.info("presence_server.stopped")

        app = FastAPI(title="YTBot Presence", version="0.1.0", lifespan=lifespan)

        @app.websocket("/stream/presence")
        async def stream_presence(ws: WebSocket) -> None:
            await self._handle_websocket(ws)

        @app.get("/snapshot/presence")
        async def snapshot_presence() -> dict[str, Any]:
            return self._engine.get_state_packet()

        @app.get("/health")
        async def health() -> dict[str, Any]:
            return {"status": "ok", "connections": self._connections.count, "engine": "running"}

        return app

    # -- EventBus subscription -------------------------------------------------

    def _subscribe(self, loop: asyncio.AbstractEventLoop) -> None:
        """Subscribe to every non-avatar EventType the engine listens to.

        The bridge callback synchronously reads the engine's already-updated
        state packet and hands it off to the event loop for broadcast.
        """
        exclude = {EventType.AVATAR_VISUAL_STATE, EventType.AVATAR_SPEECH}
        for et in EventType:
            if et not in exclude:
                self._event_bus.subscribe(et, handler=self._make_bridge(loop))

    def _make_bridge(self, loop: asyncio.AbstractEventLoop):
        def bridge(event: PipelineEvent) -> None:
            try:
                packet = self._engine.get_state_packet()
                msg = json.dumps(
                    {
                        "type": "presence.state",
                        "payload": packet,
                        "source_event": event.event_type.value,
                    },
                    separators=(",", ":"),
                    ensure_ascii=False,
                )
                asyncio.run_coroutine_threadsafe(self._broadcast(msg), loop)
            except Exception:
                _LOG.exception("presence_server.bridge_failed type=%s", event.event_type.value)
        return bridge

    # -- WebSocket connection lifecycle ----------------------------------------

    async def _handle_websocket(self, ws: WebSocket) -> None:
        if self._connections.count >= self._config.max_connections:
            _LOG.warning("presence_server.connection_rejected limit=%d", self._config.max_connections)
            await ws.close(code=1013)
            return

        await ws.accept()
        self._connections.add(ws)
        remote = ws.client
        _LOG.info("presence_ws.connected remote=%s total=%d", remote, self._connections.count)

        # Send initial snapshot immediately on connect.
        try:
            initial = self._engine.get_state_packet()
            await ws.send_json({
                "type": "presence.state",
                "payload": initial,
                "source_event": "connection.established",
            })
        except Exception:
            pass

        try:
            while True:
                try:
                    raw = await asyncio.wait_for(
                        ws.receive_text(),
                        timeout=self._config.ping_interval_sec * 2,
                    )
                    # Client pong keep-alive.
                    data = json.loads(raw)
                    if data.get("type") == "pong":
                        continue
                except asyncio.TimeoutError:
                    # No message from client — send a protocol ping.
                    try:
                        await ws.send_json({"type": "ping"})
                    except Exception:
                        break
        except WebSocketDisconnect:
            pass
        except Exception:
            _LOG.exception("presence_ws.connection_error remote=%s", remote)
        finally:
            self._connections.discard(ws)
            _LOG.info("presence_ws.disconnected remote=%s total=%d", remote, self._connections.count)

    # -- Broadcast fan-out -----------------------------------------------------

    async def _broadcast(self, msg: str) -> None:
        """Deliver a JSON string to every connected WebSocket concurrently."""
        if not self._connections.active:
            return

        dead: list[WebSocket] = []
        coros = [self._safe_send(ws, msg, dead) for ws in list(self._connections.active)]

        await asyncio.gather(*coros, return_exceptions=True)

        for ws in dead:
            self._connections.discard(ws)

    @staticmethod
    async def _safe_send(ws: WebSocket, msg: str, dead: list[WebSocket]) -> None:
        try:
            if ws.client_state == WebSocketState.CONNECTED:
                await ws.send_text(msg)
        except Exception:
            dead.append(ws)
