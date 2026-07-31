from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from app.orchestrator.router import RoutedRequest
from app.orchestrator.telemetry import Telemetry
from app.providers.factory import ProviderFactory
from app.providers.interfaces import ProviderInterface
from app.providers.models import GenerationResponse, StreamingChunk


class Engine:

    def __init__(
        self,
        factory: ProviderFactory,
        telemetry: Telemetry,
    ) -> None:
        self._factory = factory
        self._telemetry = telemetry

    async def execute(
        self,
        routed: RoutedRequest,
    ) -> GenerationResponse:
        provider = self._factory.create(routed.route.provider)
        self._telemetry.trace(
            "engine.execute",
            provider=routed.route.provider,
            model=routed.route.model,
        )
        response = await provider.generate(routed.request)
        self._telemetry.trace(
            "engine.execute.complete",
            content_length=len(response.content),
        )
        return response

    async def execute_stream(
        self,
        routed: RoutedRequest,
    ) -> AsyncIterator[StreamingChunk]:
        provider = self._factory.create(routed.route.provider)
        self._telemetry.trace(
            "engine.execute_stream",
            provider=routed.route.provider,
            model=routed.route.model,
        )
        async for chunk in provider.stream(routed.request):
            yield chunk
            if chunk.done:
                self._telemetry.trace("engine.execute_stream.complete")
                return
