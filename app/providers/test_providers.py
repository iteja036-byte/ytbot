from __future__ import annotations

import unittest
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from app.providers.config import GlobalConfig, ProviderConfig
from app.providers.exceptions import (
    AuthenticationError,
    ConnectionError,
    InvalidRequestError,
    ModelUnavailableError,
    ProviderError,
    RateLimitError,
    TimeoutError,
)
from app.providers._retry import backoff_delay
from app.providers.factory import ProviderFactory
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
from app.providers.openai_provider import OpenAIProvider
from app.providers.ollama_provider import OllamaProvider


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_chat_messages() -> tuple[Message, ...]:
    return (Message(role="user", content="Hello"),)


def _make_gen_request(**kw: object) -> GenerationRequest:
    defaults: dict = dict(messages=_make_chat_messages())
    defaults.update(kw)
    return GenerationRequest(**defaults)


def _mock_async_client(response_data: object, status: int = 200) -> MagicMock:
    client = AsyncMock(spec=httpx.AsyncClient)
    response = MagicMock(spec=httpx.Response)
    response.json = MagicMock(return_value=response_data)
    response.status_code = status
    response.text = ""
    client.request = AsyncMock(return_value=response)
    return client


# ---------------------------------------------------------------------------
# OpenAI Provider tests
# ---------------------------------------------------------------------------

class TestOpenAIProvider(IsolatedAsyncioTestCase):

    def setUp(self) -> None:
        self.config = ProviderConfig(
            api_key="sk-test",
            default_model="gpt-4o-mini",
            max_retries=0,
        )

    async def _make_provider(self) -> OpenAIProvider:
        p = OpenAIProvider(config=self.config)
        mock_client = _mock_async_client({
            "id": "chatcmpl-test",
            "model": "gpt-4o-mini",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "Hello there!",
                    },
                },
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        })
        p._http = mock_client
        return p

    # -- successful generation --------------------------------------------

    async def test_generate_success(self) -> None:
        provider = await self._make_provider()
        request = _make_gen_request()
        response = await provider.generate(request)
        self.assertIsInstance(response, GenerationResponse)
        self.assertEqual(response.content, "Hello there!")
        self.assertEqual(response.model, "gpt-4o-mini")
        self.assertEqual(response.usage, {"prompt_tokens": 10, "completion_tokens": 5})

    # -- successful streaming ---------------------------------------------

    async def test_stream_success(self) -> None:
        provider = await self._make_provider()
        stream_mock = AsyncMock()
        stream_mock.__aenter__ = AsyncMock()
        stream_mock.__aexit__ = AsyncMock()
        response_mock = AsyncMock(spec=httpx.Response)
        response_mock.status_code = 200

        async def _lines():
            yield 'data: {"choices":[{"delta":{"content":"Hello"}}]}'
            yield 'data: {"choices":[{"delta":{"content":" there"}}]}'
            yield "data: [DONE]"
        response_mock.aiter_lines = _lines
        stream_mock.__aenter__.return_value = response_mock

        provider._http.stream = MagicMock(return_value=stream_mock)

        chunks: list[StreamingChunk] = []
        async for chunk in provider.stream(_make_gen_request()):
            chunks.append(chunk)
        self.assertEqual(len(chunks), 3)
        self.assertEqual(chunks[0].content, "Hello")
        self.assertEqual(chunks[1].content, " there")
        self.assertTrue(chunks[2].done)

    # -- timeout ----------------------------------------------------------

    async def test_generate_timeout(self) -> None:
        provider = OpenAIProvider(config=self.config)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.TimeoutException("timed out"),
        )
        provider._http = mock_client
        with self.assertRaises(TimeoutError):
            await provider.generate(_make_gen_request())

    # -- authentication failure -------------------------------------------

    async def test_generate_authentication_error(self) -> None:
        provider = OpenAIProvider(config=self.config)
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 401
        resp.text = ""
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "401", request=MagicMock(), response=resp,
            ),
        )
        provider._http = mock_client
        with self.assertRaises(AuthenticationError):
            await provider.generate(_make_gen_request())

    # -- rate limit -------------------------------------------------------

    async def test_generate_rate_limit(self) -> None:
        provider = OpenAIProvider(config=self.config)
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 429
        resp.text = ""
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "429", request=MagicMock(), response=resp,
            ),
        )
        provider._http = mock_client
        with self.assertRaises(RateLimitError):
            await provider.generate(_make_gen_request())

    # -- model unavailable ------------------------------------------------

    async def test_generate_model_unavailable(self) -> None:
        provider = OpenAIProvider(config=self.config)
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 404
        resp.text = ""
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "404", request=MagicMock(), response=resp,
            ),
        )
        provider._http = mock_client
        with self.assertRaises(ModelUnavailableError):
            await provider.generate(_make_gen_request())

    # -- invalid request --------------------------------------------------

    async def test_generate_invalid_request(self) -> None:
        provider = OpenAIProvider(config=self.config)
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 400
        resp.text = '{"error": "bad request"}'
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "400", request=MagicMock(), response=resp,
            ),
        )
        provider._http = mock_client
        with self.assertRaises(InvalidRequestError):
            await provider.generate(_make_gen_request())

    # -- connection failure -----------------------------------------------

    async def test_generate_connection_error(self) -> None:
        provider = OpenAIProvider(config=self.config)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.ConnectError("connection refused"),
        )
        provider._http = mock_client
        with self.assertRaises(ConnectionError):
            await provider.generate(_make_gen_request())

    # -- health check -----------------------------------------------------

    async def test_health_check_success(self) -> None:
        provider = await self._make_provider()
        result = await provider.health_check()
        self.assertIsInstance(result, HealthCheckResult)
        self.assertTrue(result.healthy)
        self.assertIsNotNone(result.latency_ms)

    async def test_health_check_failure(self) -> None:
        provider = OpenAIProvider(config=self.config)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 500
        resp.text = ""
        mock_client.request = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "500", request=MagicMock(), response=resp,
            ),
        )
        provider._http = mock_client
        result = await provider.health_check()
        self.assertFalse(result.healthy)
        self.assertIsNotNone(result.latency_ms)
        self.assertIsNotNone(result.error)

    # -- response mapping -------------------------------------------------

    async def test_generate_response_mapping(self) -> None:
        provider = await self._make_provider()
        response = await provider.generate(_make_gen_request())
        self.assertEqual(response.content, "Hello there!")
        self.assertIsInstance(response.usage, dict)

    # -- embeddings -------------------------------------------------------

    async def test_embeddings_success(self) -> None:
        mock_client = _mock_async_client({
            "model": "text-embedding-3-small",
            "data": [
                {"embedding": [0.1, 0.2, 0.3]},
            ],
            "usage": {"prompt_tokens": 3},
        })
        provider = OpenAIProvider(config=self.config)
        provider._http = mock_client
        request = EmbeddingRequest(input="hello")
        response = await provider.embeddings(request)
        self.assertIsInstance(response, EmbeddingResponse)
        self.assertEqual(len(response.embeddings), 1)
        self.assertEqual(response.embeddings[0], (0.1, 0.2, 0.3))
        self.assertEqual(response.model, "text-embedding-3-small")

    # -- missing API key --------------------------------------------------

    async def test_missing_api_key(self) -> None:
        config = ProviderConfig()
        provider = OpenAIProvider(config=config)
        with self.assertRaises(AuthenticationError):
            await provider.generate(_make_gen_request())

    # -- retry backoff ----------------------------------------------------

    async def test_retries_on_timeout(self) -> None:
        config = ProviderConfig(api_key="sk-test", max_retries=2)
        provider = OpenAIProvider(config=config)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.TimeoutException("timed out"),
        )
        provider._http = mock_client
        with patch(
            "app.providers.openai_provider.backoff_delay",
            AsyncMock(),
        ):
            with self.assertRaises(TimeoutError):
                await provider.generate(_make_gen_request())

    async def test_retries_on_rate_limit(self) -> None:
        config = ProviderConfig(api_key="sk-test", max_retries=2)
        provider = OpenAIProvider(config=config)
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 429
        resp.text = ""
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "429", request=MagicMock(), response=resp,
            ),
        )
        provider._http = mock_client
        with patch(
            "app.providers.openai_provider.backoff_delay",
            AsyncMock(),
        ):
            with self.assertRaises(RateLimitError):
                await provider.generate(_make_gen_request())

    async def test_retry_then_succeeds(self) -> None:
        config = ProviderConfig(api_key="sk-test", max_retries=2)
        provider = OpenAIProvider(config=config)
        success_data = {
            "id": "test",
            "model": "gpt-4o-mini",
            "choices": [{"message": {"role": "assistant", "content": "OK"}}],
        }
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        fail_resp = MagicMock(spec=httpx.Response)
        fail_resp.status_code = 429
        fail_resp.text = ""
        fail_exc = httpx.HTTPStatusError(
            "429", request=MagicMock(), response=fail_resp,
        )
        success_resp = MagicMock(spec=httpx.Response)
        success_resp.json = MagicMock(return_value=success_data)
        mock_client.request = AsyncMock(
            side_effect=[fail_exc, fail_exc, success_resp],
        )
        provider._http = mock_client
        with patch(
            "app.providers.openai_provider.backoff_delay",
            AsyncMock(),
        ):
            response = await provider.generate(_make_gen_request())
        self.assertEqual(response.content, "OK")

    async def test_backoff_delay_called(self) -> None:
        config = ProviderConfig(api_key="sk-test", max_retries=2)
        provider = OpenAIProvider(config=config)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.TimeoutException("timed out"),
        )
        provider._http = mock_client
        mock_backoff = AsyncMock()
        with patch(
            "app.providers.openai_provider.backoff_delay",
            mock_backoff,
        ):
            with self.assertRaises(TimeoutError):
                await provider.generate(_make_gen_request())
        self.assertEqual(mock_backoff.await_count, 2)


# ---------------------------------------------------------------------------
# Ollama Provider tests
# ---------------------------------------------------------------------------

class TestOllamaProvider(IsolatedAsyncioTestCase):

    def setUp(self) -> None:
        self.config = ProviderConfig(
            base_url="http://localhost:11434",
            default_model="llama3.2",
            max_retries=0,
        )

    async def _make_provider(self) -> OllamaProvider:
        p = OllamaProvider(config=self.config)
        mock_client = _mock_async_client({
            "model": "llama3.2",
            "message": {"role": "assistant", "content": "Hi there!"},
            "done": True,
        })
        p._http = mock_client
        return p

    # -- successful generation --------------------------------------------

    async def test_generate_success(self) -> None:
        provider = await self._make_provider()
        request = _make_gen_request()
        response = await provider.generate(request)
        self.assertIsInstance(response, GenerationResponse)
        self.assertEqual(response.content, "Hi there!")
        self.assertEqual(response.model, "llama3.2")

    # -- successful streaming ---------------------------------------------

    async def test_stream_success(self) -> None:
        provider = await self._make_provider()
        stream_mock = AsyncMock()
        stream_mock.__aenter__ = AsyncMock()
        stream_mock.__aexit__ = AsyncMock()
        response_mock = AsyncMock(spec=httpx.Response)
        response_mock.status_code = 200

        async def _lines():
            yield '{"message":{"content":"Hi"},"done":false}'
            yield '{"message":{"content":" there"},"done":false}'
            yield '{"message":{"content":""},"done":true}'
        response_mock.aiter_lines = _lines
        stream_mock.__aenter__.return_value = response_mock

        provider._http.stream = MagicMock(return_value=stream_mock)

        chunks: list[StreamingChunk] = []
        async for chunk in provider.stream(_make_gen_request()):
            chunks.append(chunk)
        self.assertEqual(len(chunks), 3)
        self.assertEqual(chunks[0].content, "Hi")
        self.assertEqual(chunks[1].content, " there")
        self.assertTrue(chunks[2].done)

    # -- timeout ----------------------------------------------------------

    async def test_generate_timeout(self) -> None:
        provider = OllamaProvider(config=self.config)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.TimeoutException("timed out"),
        )
        provider._http = mock_client
        with self.assertRaises(TimeoutError):
            await provider.generate(_make_gen_request())

    # -- connection failure -----------------------------------------------

    async def test_generate_connection_error(self) -> None:
        provider = OllamaProvider(config=self.config)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.ConnectError("connection refused"),
        )
        provider._http = mock_client
        with self.assertRaises(ConnectionError):
            await provider.generate(_make_gen_request())

    # -- model unavailable ------------------------------------------------

    async def test_generate_model_unavailable(self) -> None:
        provider = OllamaProvider(config=self.config)
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 404
        resp.text = ""
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "404", request=MagicMock(), response=resp,
            ),
        )
        provider._http = mock_client
        with self.assertRaises(ModelUnavailableError):
            await provider.generate(_make_gen_request())

    # -- health check -----------------------------------------------------

    async def test_health_check_success(self) -> None:
        provider = await self._make_provider()
        result = await provider.health_check()
        self.assertTrue(result.healthy)
        self.assertIsNotNone(result.latency_ms)

    async def test_health_check_failure(self) -> None:
        provider = OllamaProvider(config=self.config)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 500
        resp.text = ""
        mock_client.request = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "500", request=MagicMock(), response=resp,
            ),
        )
        provider._http = mock_client
        result = await provider.health_check()
        self.assertFalse(result.healthy)
        self.assertIsNotNone(result.latency_ms)
        self.assertIsNotNone(result.error)

    # -- embeddings -------------------------------------------------------

    async def test_embeddings_success(self) -> None:
        mock_client = _mock_async_client({
            "model": "llama3.2",
            "embeddings": [[0.4, 0.5, 0.6]],
        })
        provider = OllamaProvider(config=self.config)
        provider._http = mock_client
        request = EmbeddingRequest(input="hello")
        response = await provider.embeddings(request)
        self.assertIsInstance(response, EmbeddingResponse)
        self.assertEqual(len(response.embeddings), 1)
        self.assertEqual(response.embeddings[0], (0.4, 0.5, 0.6))

    async def test_embeddings_single_field(self) -> None:
        mock_client = _mock_async_client({
            "model": "llama3.2",
            "embedding": [0.7, 0.8, 0.9],
        })
        provider = OllamaProvider(config=self.config)
        provider._http = mock_client
        request = EmbeddingRequest(input="hello")
        response = await provider.embeddings(request)
        self.assertEqual(len(response.embeddings), 1)
        self.assertEqual(response.embeddings[0], (0.7, 0.8, 0.9))

    # -- retry backoff ----------------------------------------------------

    async def test_retries_on_timeout(self) -> None:
        config = ProviderConfig(max_retries=2)
        provider = OllamaProvider(config=config)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.request = AsyncMock(
            side_effect=httpx.TimeoutException("timed out"),
        )
        provider._http = mock_client
        with patch(
            "app.providers.ollama_provider.backoff_delay",
            AsyncMock(),
        ):
            with self.assertRaises(TimeoutError):
                await provider.generate(_make_gen_request())

    async def test_retry_then_succeeds(self) -> None:
        config = ProviderConfig(max_retries=2)
        provider = OllamaProvider(config=config)
        success_data = {
            "model": "llama3.2",
            "message": {"role": "assistant", "content": "OK"},
        }
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        fail_resp = MagicMock(spec=httpx.Response)
        fail_resp.status_code = 429
        fail_resp.text = ""
        fail_exc = httpx.HTTPStatusError(
            "429", request=MagicMock(), response=fail_resp,
        )
        success_resp = MagicMock(spec=httpx.Response)
        success_resp.json = MagicMock(return_value=success_data)
        mock_client.request = AsyncMock(
            side_effect=[fail_exc, fail_exc, success_resp],
        )
        provider._http = mock_client
        with patch(
            "app.providers.ollama_provider.backoff_delay",
            AsyncMock(),
        ):
            response = await provider.generate(_make_gen_request())
        self.assertEqual(response.content, "OK")


# ---------------------------------------------------------------------------
# Provider Factory tests
# ---------------------------------------------------------------------------

class TestProviderFactory(unittest.TestCase):

    def test_create_openai(self) -> None:
        config = GlobalConfig(
            default_provider="openai",
            providers={
                "openai": ProviderConfig(api_key="sk-test"),
            },
        )
        factory = ProviderFactory(config)
        provider = factory.create()
        self.assertIsInstance(provider, OpenAIProvider)

    def test_create_ollama(self) -> None:
        config = GlobalConfig(
            default_provider="ollama",
            providers={
                "ollama": ProviderConfig(),
            },
        )
        factory = ProviderFactory(config)
        provider = factory.create()
        self.assertIsInstance(provider, OllamaProvider)

    def test_create_by_name(self) -> None:
        config = GlobalConfig(
            default_provider="openai",
            providers={
                "openai": ProviderConfig(api_key="sk-test"),
                "ollama": ProviderConfig(),
            },
        )
        factory = ProviderFactory(config)
        openai_p = factory.create("openai")
        ollama_p = factory.create("ollama")
        self.assertIsInstance(openai_p, OpenAIProvider)
        self.assertIsInstance(ollama_p, OllamaProvider)

    def test_cache_returns_same_instance(self) -> None:
        config = GlobalConfig(
            default_provider="openai",
            providers={"openai": ProviderConfig(api_key="sk-test")},
        )
        factory = ProviderFactory(config)
        p1 = factory.create()
        p2 = factory.create()
        self.assertIs(p1, p2)

    def test_clear_cache(self) -> None:
        config = GlobalConfig(
            default_provider="openai",
            providers={"openai": ProviderConfig(api_key="sk-test")},
        )
        factory = ProviderFactory(config)
        p1 = factory.create()
        factory.clear_cache()
        p2 = factory.create()
        self.assertIsNot(p1, p2)

    def test_unknown_provider_raises(self) -> None:
        config = GlobalConfig(default_provider="unknown")
        factory = ProviderFactory(config)
        with self.assertRaises(ValueError):
            factory.create()

    def test_unknown_provider_by_name_raises(self) -> None:
        config = GlobalConfig(
            default_provider="openai",
            providers={"openai": ProviderConfig(api_key="sk-test")},
        )
        factory = ProviderFactory(config)
        with self.assertRaises(ValueError):
            factory.create("nonexistent")

    def test_missing_provider_config_uses_defaults(self) -> None:
        config = GlobalConfig(
            default_provider="openai",
        )
        factory = ProviderFactory(config)
        provider = factory.create()
        self.assertIsInstance(provider, OpenAIProvider)

    def test_register_custom_provider(self) -> None:
        config = GlobalConfig(
            providers={"custom": ProviderConfig()},
        )
        factory = ProviderFactory(config)
        fake_cls = MagicMock(spec=ProviderInterface)
        factory.register("custom", fake_cls)
        factory.create("custom")
        fake_cls.assert_called_once()

    def test_register_overwrites_existing(self) -> None:
        config = GlobalConfig(
            providers={"openai": ProviderConfig(api_key="sk-test")},
        )
        factory = ProviderFactory(config)
        fake_cls = MagicMock(spec=ProviderInterface)
        factory.register("openai", fake_cls)
        factory.create("openai")
        fake_cls.assert_called_once()

    def test_registry_and_cache_independent(self) -> None:
        config = GlobalConfig(providers={"openai": ProviderConfig(api_key="sk-test")})
        factory = ProviderFactory(config)
        p1 = factory.create("openai")
        self.assertIsInstance(p1, OpenAIProvider)
        fake_cls = MagicMock(spec=ProviderInterface)
        factory.register("openai", fake_cls)
        p2 = factory.create("openai")
        self.assertIs(p1, p2)  # still cached

    def test_immutable_config(self) -> None:
        config = GlobalConfig(
            default_provider="openai",
        )
        with self.assertRaises(AttributeError):
            config.default_provider = "ollama"  # type: ignore[misc]

    def test_immutable_provider_config(self) -> None:
        pconf = ProviderConfig(api_key="test")
        with self.assertRaises(AttributeError):
            pconf.api_key = "changed"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Model immutability tests
# ---------------------------------------------------------------------------

class TestModelImmutability(unittest.TestCase):

    def test_message_immutable(self) -> None:
        m = Message(role="user", content="hi")
        with self.assertRaises(AttributeError):
            m.role = "assistant"  # type: ignore[misc]

    def test_generation_request_immutable(self) -> None:
        r = _make_gen_request()
        with self.assertRaises(AttributeError):
            r.temperature = 0.5  # type: ignore[misc]

    def test_embedding_response_immutable(self) -> None:
        r = EmbeddingResponse(
            embeddings=((0.1, 0.2),),
            model="test",
        )
        with self.assertRaises(AttributeError):
            r.model = "other"  # type: ignore[misc]

    def test_health_check_result_immutable(self) -> None:
        r = HealthCheckResult(healthy=True)
        with self.assertRaises(AttributeError):
            r.healthy = False  # type: ignore[misc]

    def test_generation_response_immutable(self) -> None:
        r = GenerationResponse(content="hi", model="test")
        with self.assertRaises(AttributeError):
            r.content = "bye"  # type: ignore[misc]

    def test_streaming_chunk_immutable(self) -> None:
        c = StreamingChunk(content="hello")
        with self.assertRaises(AttributeError):
            c.content = "world"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Exception hierarchy tests
# ---------------------------------------------------------------------------

class TestExceptionHierarchy(unittest.TestCase):

    def test_all_are_provider_errors(self) -> None:
        self.assertIsInstance(AuthenticationError("x"), ProviderError)
        self.assertIsInstance(TimeoutError("x"), ProviderError)
        self.assertIsInstance(RateLimitError("x"), ProviderError)
        self.assertIsInstance(ConnectionError("x"), ProviderError)
        self.assertIsInstance(InvalidRequestError("x"), ProviderError)
        self.assertIsInstance(ModelUnavailableError("x"), ProviderError)

    def test_exception_message(self) -> None:
        exc = AuthenticationError("bad key")
        self.assertEqual(str(exc), "bad key")


if __name__ == "__main__":
    unittest.main()
