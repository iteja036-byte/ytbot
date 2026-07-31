from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.providers._retry import backoff_delay
from app.providers.config import ProviderConfig
from app.providers.exceptions import (
    AuthenticationError,
    ConnectionError,
    InvalidRequestError,
    ModelUnavailableError,
    ProviderError,
    RateLimitError,
    TimeoutError,
)
from app.providers.interfaces import ProviderInterface
from app.providers.models import (
    EmbeddingRequest,
    EmbeddingResponse,
    GenerationRequest,
    GenerationResponse,
    HealthCheckResult,
    StreamingChunk,
)


class OllamaProvider(ProviderInterface):

    def __init__(self, config: ProviderConfig | None = None) -> None:
        self._config = config or ProviderConfig(
            default_model="llama3.2",
        )
        base = self._config.base_url or "http://localhost:11434"
        self._base_url = base.rstrip("/")
        self._http = httpx.AsyncClient(timeout=self._config.timeout)

    async def close(self) -> None:
        await self._http.aclose()

    # -- generation -------------------------------------------------------

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        payload = self._build_chat_payload(request)
        data = await self._request("POST", "/api/chat", json=payload)
        return self._parse_generation(data)

    async def stream(
        self, request: GenerationRequest,
    ) -> AsyncIterator[StreamingChunk]:
        payload = self._build_chat_payload(request)
        payload["stream"] = True
        url = f"{self._base_url}/api/chat"
        try:
            async with self._http.stream(
                "POST", url, json=payload,
            ) as response:
                await self._raise_for_status(response)
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line:
                        continue
                    chunk = self._parse_stream_chunk(line)
                    if chunk is not None:
                        yield chunk
                        if chunk.done:
                            return
        except httpx.TimeoutException as exc:
            raise TimeoutError(
                f"Ollama stream timed out after {self._config.timeout}s",
            ) from exc

    # -- embeddings -------------------------------------------------------

    async def embeddings(
        self, request: EmbeddingRequest,
    ) -> EmbeddingResponse:
        payload: dict[str, Any] = {
            "model": request.model or self._config.default_model,
            "input": request.input if isinstance(request.input, str) else list(request.input),
        }
        data = await self._request("POST", "/api/embed", json=payload)
        return self._parse_embeddings(data)

    # -- health -----------------------------------------------------------

    async def health_check(self) -> HealthCheckResult:
        start = time.perf_counter()
        try:
            await self._request("GET", "/api/tags")
        except ProviderError as exc:
            return HealthCheckResult(
                healthy=False,
                latency_ms=(time.perf_counter() - start) * 1000,
                error=str(exc),
            )
        return HealthCheckResult(
            healthy=True,
            latency_ms=(time.perf_counter() - start) * 1000,
        )

    # -- internal helpers -------------------------------------------------

    def _build_chat_payload(self, request: GenerationRequest) -> dict[str, Any]:
        messages: list[dict[str, str]] = [
            {"role": m.role, "content": m.content}
            for m in request.messages
        ]
        payload: dict[str, Any] = {
            "model": request.model or self._config.default_model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": request.temperature,
                "top_p": request.top_p,
                "num_predict": request.max_tokens,
            },
        }
        if request.stop:
            payload["options"]["stop"] = list(request.stop)
        return payload

    async def _request(
        self,
        method: str,
        path: str,
        **kwargs: Any,
    ) -> Any:
        url = f"{self._base_url}{path}"
        attempt = 0
        last_error: Exception | None = None
        while attempt <= self._config.max_retries:
            attempt += 1
            try:
                response = await self._http.request(method, url, **kwargs)
                response.raise_for_status()
                return response.json()
            except httpx.TimeoutException as exc:
                last_error = TimeoutError(
                    f"Ollama request timed out after "
                    f"{self._config.timeout}s",
                )
                if attempt > self._config.max_retries:
                    raise last_error from exc
            except httpx.HTTPStatusError as exc:
                mapped = self._map_error(exc)
                if isinstance(mapped, (RateLimitError,)):
                    if attempt > self._config.max_retries:
                        raise mapped from exc
                else:
                    raise mapped from exc
            except httpx.ConnectError as exc:
                last_error = ConnectionError(
                    f"Failed to connect to Ollama at {self._base_url}: {exc}",
                )
                if attempt > self._config.max_retries:
                    raise last_error from exc
            except httpx.RequestError as exc:
                last_error = ProviderError(
                    f"Ollama request failed: {exc}",
                )
                if attempt > self._config.max_retries:
                    raise last_error from exc
            await backoff_delay(attempt - 1)

    @staticmethod
    def _map_error(exc: httpx.HTTPStatusError) -> ProviderError:
        status = exc.response.status_code
        body = ""
        try:
            body = exc.response.text
        except Exception:
            pass
        if status == 404:
            return ModelUnavailableError(
                f"Ollama model not found (HTTP {status})",
            )
        if status in (400, 422):
            return InvalidRequestError(
                f"Ollama invalid request (HTTP {status}): {body[:256]}",
            )
        if status == 429:
            return RateLimitError(
                f"Ollama rate limit (HTTP {status})",
            )
        return ProviderError(
            f"Ollama returned HTTP {status}: {body[:256]}",
        )

    @staticmethod
    def _parse_generation(data: dict[str, Any]) -> GenerationResponse:
        message = data.get("message")
        if not isinstance(message, dict):
            raise ProviderError(
                "Ollama response missing 'message'",
            )
        content = message.get("content")
        if not isinstance(content, str):
            raise ProviderError(
                "Ollama response missing message content",
            )
        return GenerationResponse(
            content=content,
            model=data.get("model", ""),
            usage=None,
        )

    @staticmethod
    def _parse_stream_chunk(raw: str) -> StreamingChunk | None:
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return None
        if data.get("done"):
            return StreamingChunk(content="", done=True)
        content = data.get("message", {}).get("content")
        if not isinstance(content, str):
            return None
        return StreamingChunk(content=content)

    @staticmethod
    def _parse_embeddings(data: dict[str, Any]) -> EmbeddingResponse:
        model = data.get("model", "")
        raw = data.get("embeddings")
        if isinstance(raw, list):
            vectors: list[tuple[float, ...]] = []
            for entry in raw:
                if not isinstance(entry, list):
                    continue
                vectors.append(tuple(float(v) for v in entry))
            return EmbeddingResponse(
                embeddings=tuple(vectors),
                model=model if isinstance(model, str) else "",
            )
        single = data.get("embedding")
        if isinstance(single, list):
            return EmbeddingResponse(
                embeddings=(tuple(float(v) for v in single),),
                model=model if isinstance(model, str) else "",
            )
        raise ProviderError(
            "Ollama embeddings response missing 'embeddings' or 'embedding'",
        )

    @staticmethod
    async def _raise_for_status(response: httpx.Response) -> None:
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise OllamaProvider._map_error(exc) from exc
