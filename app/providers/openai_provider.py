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
    Message,
    StreamingChunk,
)


class OpenAIProvider(ProviderInterface):

    def __init__(self, config: ProviderConfig | None = None) -> None:
        self._config = config or ProviderConfig()
        base = self._config.base_url or "https://api.openai.com/v1"
        self._base_url = base.rstrip("/")
        self._http = httpx.AsyncClient(timeout=self._config.timeout)

    async def close(self) -> None:
        await self._http.aclose()

    # -- generation -------------------------------------------------------

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        payload = self._build_chat_payload(request)
        data = await self._request("POST", "/chat/completions", json=payload)
        return self._parse_generation(data)

    async def stream(
        self, request: GenerationRequest,
    ) -> AsyncIterator[StreamingChunk]:
        payload = self._build_chat_payload(request)
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": False}
        headers = self._headers()
        url = f"{self._base_url}/chat/completions"
        try:
            async with self._http.stream(
                "POST", url, json=payload, headers=headers,
            ) as response:
                await self._raise_for_status(response)
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line or line == "data: [DONE]":
                        yield StreamingChunk(content="", done=True)
                        return
                    if line.startswith("data: "):
                        chunk = self._parse_stream_chunk(line[6:])
                        if chunk is not None:
                            yield chunk
        except httpx.TimeoutException as exc:
            raise TimeoutError(
                f"OpenAI stream timed out after {self._config.timeout}s",
            ) from exc

    # -- embeddings -------------------------------------------------------

    async def embeddings(
        self, request: EmbeddingRequest,
    ) -> EmbeddingResponse:
        payload: dict[str, Any] = {
            "model": request.model or self._config.default_model,
            "input": request.input,
        }
        data = await self._request("POST", "/embeddings", json=payload)
        return self._parse_embeddings(data)

    # -- health -----------------------------------------------------------

    async def health_check(self) -> HealthCheckResult:
        start = time.perf_counter()
        try:
            await self._request("GET", "/models")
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

    def _headers(self) -> dict[str, str]:
        key = self._config.api_key
        if not key:
            raise AuthenticationError(
                "OpenAI API key is not configured",
            )
        return {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }

    def _build_chat_payload(self, request: GenerationRequest) -> dict[str, Any]:
        messages: list[dict[str, str]] = [
            {"role": m.role, "content": m.content}
            for m in request.messages
        ]
        payload: dict[str, Any] = {
            "model": request.model or self._config.default_model,
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "top_p": request.top_p,
        }
        if request.stop:
            payload["stop"] = list(request.stop)
        return payload

    async def _request(
        self,
        method: str,
        path: str,
        **kwargs: Any,
    ) -> Any:
        url = f"{self._base_url}{path}"
        headers = self._headers()
        if "headers" in kwargs:
            headers.update(kwargs.pop("headers"))
        attempt = 0
        last_error: Exception | None = None
        while attempt <= self._config.max_retries:
            attempt += 1
            try:
                response = await self._http.request(
                    method, url, headers=headers, **kwargs
                )
                response.raise_for_status()
                return response.json()
            except httpx.TimeoutException as exc:
                last_error = TimeoutError(
                    f"OpenAI request timed out after "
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
                    f"Failed to connect to OpenAI: {exc}",
                )
                if attempt > self._config.max_retries:
                    raise last_error from exc
            except httpx.RequestError as exc:
                last_error = ProviderError(
                    f"OpenAI request failed: {exc}",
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
        if status in (401, 403):
            return AuthenticationError(
                f"OpenAI authentication failed (HTTP {status})",
            )
        if status == 429:
            return RateLimitError(
                f"OpenAI rate limit exceeded (HTTP {status})",
            )
        if status == 404:
            return ModelUnavailableError(
                f"OpenAI model not found (HTTP {status})",
            )
        if status in (400, 422):
            return InvalidRequestError(
                f"OpenAI invalid request (HTTP {status}): {body[:256]}",
            )
        return ProviderError(
            f"OpenAI returned HTTP {status}: {body[:256]}",
        )

    @staticmethod
    def _parse_generation(data: dict[str, Any]) -> GenerationResponse:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderError(
                "OpenAI response missing 'choices'",
            )
        message = choices[0].get("message") or {}
        content = message.get("content")
        if not isinstance(content, str):
            raise ProviderError(
                "OpenAI response missing message content",
            )
        usage = data.get("usage")
        return GenerationResponse(
            content=content,
            model=data.get("model", ""),
            usage=usage if isinstance(usage, dict) else None,
        )

    @staticmethod
    def _parse_stream_chunk(raw: str) -> StreamingChunk | None:
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return None
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return None
        delta = choices[0].get("delta") or {}
        content = delta.get("content")
        if not isinstance(content, str):
            return None
        return StreamingChunk(content=content)

    @staticmethod
    async def _raise_for_status(response: httpx.Response) -> None:
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise OpenAIProvider._map_error(exc) from exc

    @staticmethod
    def _parse_embeddings(data: dict[str, Any]) -> EmbeddingResponse:
        model = data.get("model", "")
        usage = data.get("usage")
        raw = data.get("data")
        if not isinstance(raw, list):
            raise ProviderError(
                "OpenAI embeddings response missing 'data'",
            )
        vectors: list[tuple[float, ...]] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            vec = entry.get("embedding")
            if not isinstance(vec, list):
                raise ProviderError(
                    "OpenAI embedding entry missing 'embedding'",
                )
            vectors.append(tuple(float(v) for v in vec))
        return EmbeddingResponse(
            embeddings=tuple(vectors),
            model=model if isinstance(model, str) else "",
            usage=usage if isinstance(usage, dict) else None,
        )
