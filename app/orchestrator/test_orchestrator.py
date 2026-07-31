from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import json
import threading

from app.orchestrator.application import Application
from app.orchestrator.cli import create_parser, main
from app.orchestrator.config import OrchestratorConfig
from app.orchestrator.engine import Engine
from app.orchestrator.memory import Memory, RunRecord
from app.orchestrator.registry import ModelInfo, ModelRegistry
from app.orchestrator.router import RequestRouter, Route, RoutedRequest, RouterError
from app.orchestrator.scheduler import Job, Scheduler
from app.orchestrator.telemetry import Telemetry
from app.orchestrator._sqlite_store import SqliteJobStore
from app.orchestrator._file_event_bus import FileEventBus
from app.pipeline.job_manager import (
    InvalidJobStateError,
    Job as PipelineJob,
    JobCancellationError,
    JobExecutionError,
    JobManager,
    JobManagerConfig,
    JobNotFoundError,
    JobPriority,
    JobProgress,
    JobStatus,
    JobEvent,
    JobEventType,
)
from app.pipeline.pipeline import Pipeline, PipelineConfig, PipelineContext
from app.providers.config import GlobalConfig, ProviderConfig
from app.providers.interfaces import ProviderInterface
from app.providers.models import (
    GenerationRequest,
    GenerationResponse,
    Message,
    StreamingChunk,
)


# ---------------------------------------------------------------------------
# Config tests
# ---------------------------------------------------------------------------

class TestOrchestratorConfig(unittest.TestCase):

    def test_default_config(self) -> None:
        config = OrchestratorConfig()
        self.assertEqual(config.version, "0.1.0")
        self.assertFalse(config.debug)
        self.assertEqual(config.log_level, "INFO")

    def test_from_env(self) -> None:
        with patch.dict(os.environ, {
            "ORCHESTRATOR_DEBUG": "true",
            "ORCHESTRATOR_LOG_LEVEL": "DEBUG",
        }, clear=False):
            config = OrchestratorConfig.from_env()
            self.assertTrue(config.debug)
            self.assertEqual(config.log_level, "DEBUG")

    def test_sanitize_masks_api_keys(self) -> None:
        config = OrchestratorConfig(
            providers=GlobalConfig(
                providers={
                    "openai": ProviderConfig(
                        api_key="sk-abcdef1234567890",
                    ),
                },
            ),
        )
        sanitized = config.sanitize()
        openai_p = sanitized.providers.providers["openai"]
        self.assertIsNotNone(openai_p.api_key)
        self.assertNotIn("sk-", openai_p.api_key or "")
        self.assertNotIn("1234567890", openai_p.api_key or "")
        self.assertIn("*", openai_p.api_key or "")

    def test_sanitize_none_api_key(self) -> None:
        config = OrchestratorConfig()
        sanitized = config.sanitize()
        openai_p = sanitized.providers.providers["openai"]
        self.assertIsNone(openai_p.api_key)

    def test_config_immutable(self) -> None:
        config = OrchestratorConfig()
        with self.assertRaises(AttributeError):
            config.version = "2.0.0"  # type: ignore[misc]

    def test_mask_short_value(self) -> None:
        result = OrchestratorConfig._mask("ab", 4)
        self.assertEqual(result, "ab")

    def test_mask_long_value(self) -> None:
        result = OrchestratorConfig._mask("abcdefgh", 4)
        self.assertEqual(result, "abcd****")


# ---------------------------------------------------------------------------
# Registry tests
# ---------------------------------------------------------------------------

class TestModelRegistry(unittest.TestCase):

    def setUp(self) -> None:
        self.registry = ModelRegistry()

    def test_get_known_model(self) -> None:
        info = self.registry.get("gpt-4o-mini")
        self.assertIsNotNone(info)
        self.assertEqual(info.id, "gpt-4o-mini")
        self.assertEqual(info.provider, "openai")

    def test_get_unknown_model(self) -> None:
        self.assertIsNone(self.registry.get("nonexistent"))

    def test_all_returns_known_models(self) -> None:
        models = self.registry.all()
        self.assertEqual(len(models), 6)

    def test_by_provider_openai(self) -> None:
        models = self.registry.by_provider("openai")
        self.assertEqual(len(models), 2)
        for m in models:
            self.assertEqual(m.provider, "openai")

    def test_by_provider_ollama(self) -> None:
        models = self.registry.by_provider("ollama")
        self.assertEqual(len(models), 4)
        for m in models:
            self.assertEqual(m.provider, "ollama")

    def test_providers(self) -> None:
        providers = self.registry.providers()
        self.assertIn("openai", providers)
        self.assertIn("ollama", providers)

    def test_register_new_model(self) -> None:
        new_info = ModelInfo(id="custom-model", provider="openai")
        updated = self.registry.register(new_info)
        self.assertIsNotNone(updated.get("custom-model"))
        self.assertEqual(len(updated.all()), 7)
        self.assertEqual(len(self.registry.all()), 6)

    def test_registry_immutable(self) -> None:
        with self.assertRaises(AttributeError):
            self.registry.models = {}  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Router tests
# ---------------------------------------------------------------------------

class TestRequestRouter(unittest.TestCase):

    def setUp(self) -> None:
        self.router = RequestRouter()

    def test_resolve_basic(self) -> None:
        routed = self.router.resolve("Hello")
        self.assertIsInstance(routed, RoutedRequest)
        self.assertEqual(routed.route.provider, "openai")
        self.assertEqual(routed.route.model, "gpt-4o-mini")
        self.assertEqual(len(routed.request.messages), 1)
        self.assertEqual(routed.request.messages[0].content, "Hello")

    def test_resolve_with_system(self) -> None:
        routed = self.router.resolve(
            "Hello",
            system="You are helpful",
        )
        self.assertEqual(len(routed.request.messages), 2)
        self.assertEqual(routed.request.messages[0].role, "system")
        self.assertEqual(routed.request.messages[0].content, "You are helpful")
        self.assertEqual(routed.request.messages[1].role, "user")

    def test_resolve_custom_provider_model(self) -> None:
        routed = self.router.resolve(
            "Hi",
            provider="ollama",
            model="llama3.2",
        )
        self.assertEqual(routed.route.provider, "ollama")
        self.assertEqual(routed.route.model, "llama3.2")

    def test_resolve_json_mode(self) -> None:
        routed = self.router.resolve("JSON", json_mode=True)
        self.assertTrue(routed.metadata.get("json_mode"))

    def test_resolve_with_stop(self) -> None:
        routed = self.router.resolve("Hi", stop=["\n", "."])
        self.assertEqual(routed.request.stop, ("\n", "."))

    def test_route_str(self) -> None:
        route = Route(provider="openai", model="gpt-4o")
        self.assertEqual(str(route), "openai/gpt-4o")


# ---------------------------------------------------------------------------
# Scheduler tests
# ---------------------------------------------------------------------------

class TestScheduler(unittest.TestCase):

    def test_empty_scheduler(self) -> None:
        s = Scheduler()
        self.assertEqual(len(s.pending()), 0)

    def test_submit_job(self) -> None:
        s = Scheduler()
        job = Job(id="test-1", description="test job")
        s2 = s.submit(job)
        self.assertEqual(len(s.pending()), 0)
        self.assertEqual(len(s2.pending()), 1)
        self.assertEqual(s2.pending()[0].id, "test-1")

    def test_clear(self) -> None:
        s = Scheduler(jobs=(Job(id="1", description="a"),))
        cleared = s.clear()
        self.assertEqual(len(cleared.pending()), 0)
        self.assertEqual(len(s.pending()), 1)

    def test_job_immutable(self) -> None:
        job = Job(id="test", description="test")
        with self.assertRaises(AttributeError):
            job.id = "changed"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Telemetry tests
# ---------------------------------------------------------------------------

class TestTelemetry(unittest.TestCase):

    def test_trace_adds_span(self) -> None:
        t = Telemetry(level="DEBUG")
        t.trace("test.event")
        self.assertEqual(len(t.spans), 1)
        self.assertEqual(t.spans[0].event, "test.event")

    def test_trace_with_attrs(self) -> None:
        t = Telemetry(level="DEBUG")
        t.trace("test", key="value")
        self.assertEqual(t.spans[0].attributes.get("key"), "value")

    def test_flush_no_error(self) -> None:
        t = Telemetry(level="DEBUG")
        t.trace("test")
        t.flush()

    def test_close_no_error(self) -> None:
        t = Telemetry(level="DEBUG")
        t.close()


# ---------------------------------------------------------------------------
# Memory tests
# ---------------------------------------------------------------------------

class TestMemory(unittest.TestCase):

    def test_empty_memory(self) -> None:
        m = Memory()
        self.assertEqual(len(m.records), 0)

    def test_record(self) -> None:
        m = Memory()
        m2 = m.record("hello", "gpt-4o", "openai", "world", 100.0)
        self.assertEqual(len(m.records), 0)
        self.assertEqual(len(m2.records), 1)
        self.assertEqual(m2.records[0].prompt, "hello")
        self.assertEqual(m2.records[0].response, "world")
        self.assertEqual(m2.records[0].duration_ms, 100.0)

    def test_flush_and_load(self) -> None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            path = f.name
        try:
            m = Memory.from_path(path)
            m2 = m.record("hi", "m1", "p1", "bye", 50.0)
            m2.flush()

            loaded = Memory.from_path(path)
            self.assertEqual(len(loaded.records), 1)
            self.assertEqual(loaded.records[0].prompt, "hi")
        finally:
            os.unlink(path)

    def test_from_path_missing_file(self) -> None:
        m = Memory.from_path("/nonexistent/path.json")
        self.assertEqual(len(m.records), 0)

    def test_close_flushes(self) -> None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            path = f.name
        try:
            m = Memory.from_path(path)
            m2 = m.record("a", "b", "c", "d", 1.0)
            m2.close()
            loaded = Memory.from_path(path)
            self.assertEqual(len(loaded.records), 1)
        finally:
            os.unlink(path)

    def test_run_record_immutable(self) -> None:
        r = RunRecord(timestamp="now", prompt="p", model="m", provider="pr", response="r", duration_ms=1.0)
        with self.assertRaises(AttributeError):
            r.prompt = "changed"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Engine tests
# ---------------------------------------------------------------------------

class TestEngine(unittest.IsolatedAsyncioTestCase):

    async def test_execute(self) -> None:
        factory = AsyncMock()
        provider = AsyncMock()
        provider.generate = AsyncMock(return_value=GenerationResponse(
            content="Hello!", model="gpt-4o",
        ))
        factory.create = MagicMock(return_value=provider)
        telemetry = Telemetry(level="DEBUG")
        engine = Engine(factory, telemetry)

        routed = RoutedRequest(
            route=Route(provider="openai", model="gpt-4o"),
            request=GenerationRequest(messages=(Message(role="user", content="Hi"),)),
        )
        response = await engine.execute(routed)
        self.assertEqual(response.content, "Hello!")
        self.assertEqual(response.model, "gpt-4o")

    async def test_execute_stream(self) -> None:
        factory = AsyncMock()
        provider = AsyncMock()

        async def _stream(_r):
            yield StreamingChunk(content="Hel")
            yield StreamingChunk(content="lo")
            yield StreamingChunk(content="", done=True)

        provider.stream = _stream
        factory.create = MagicMock(return_value=provider)
        telemetry = Telemetry(level="DEBUG")
        engine = Engine(factory, telemetry)

        routed = RoutedRequest(
            route=Route(provider="openai", model="gpt-4o"),
            request=GenerationRequest(messages=(Message(role="user", content="Hi"),)),
        )
        chunks = []
        async for chunk in engine.execute_stream(routed):
            chunks.append(chunk)
        self.assertEqual(len(chunks), 3)
        self.assertEqual(chunks[0].content, "Hel")
        self.assertEqual(chunks[1].content, "lo")
        self.assertTrue(chunks[2].done)


# ---------------------------------------------------------------------------
# Application tests
# ---------------------------------------------------------------------------

class TestApplication(unittest.IsolatedAsyncioTestCase):

    async def test_initialize_and_shutdown(self) -> None:
        app = Application()
        await app.initialize()
        self.assertTrue(app._initialized)
        await app.shutdown()
        self.assertFalse(app._initialized)

    async def test_initialize_idempotent(self) -> None:
        app = Application()
        await app.initialize()
        await app.initialize()
        self.assertTrue(app._initialized)
        await app.shutdown()

    async def test_shutdown_safe_when_not_initialized(self) -> None:
        app = Application()
        await app.shutdown()
        self.assertFalse(app._initialized)

    async def test_shutdown_safe_after_partial_init(self) -> None:
        app = Application()
        await app.initialize()
        await app.shutdown()
        self.assertFalse(app._initialized)

    async def test_run_generate(self) -> None:
        mock_factory = MagicMock()
        mock_provider = AsyncMock()
        mock_provider.generate = AsyncMock(return_value=GenerationResponse(
            content="Hello world!",
            model="gpt-4o-mini",
            usage={"prompt_tokens": 5, "completion_tokens": 3},
        ))
        mock_factory.create = MagicMock(return_value=mock_provider)

        app = Application(factory=mock_factory, memory=Memory())
        await app.initialize()
        try:
            response = await app.run("Test prompt")
            self.assertEqual(response.content, "Hello world!")
            self.assertEqual(len(app.memory.records), 1)
        finally:
            await app.shutdown()

    async def test_run_in_memory(self) -> None:
        mock_factory = MagicMock()
        mock_provider = AsyncMock()
        mock_provider.generate = AsyncMock(return_value=GenerationResponse(
            content="OK", model="test-model",
        ))
        mock_factory.create = MagicMock(return_value=mock_provider)

        app = Application(factory=mock_factory, memory=Memory())
        await app.initialize()
        try:
            await app.run("Test")
            self.assertEqual(len(app.memory.records), 1)
            record = app.memory.records[0]
            self.assertEqual(record.prompt, "Test")
            self.assertEqual(record.response, "OK")
        finally:
            await app.shutdown()

    async def test_health_returns_dict(self) -> None:
        app = Application()
        await app.initialize()
        try:
            result = await app.health()
            self.assertIn("config", result)
            self.assertIn("registry", result)
            self.assertIn("providers", result)
            self.assertIn("memory", result)
            self.assertIn("telemetry", result)
            self.assertIn("healthy", result)
        finally:
            await app.shutdown()

    async def test_concurrent_run_no_data_loss(self) -> None:
        mock_factory = MagicMock()
        mock_provider = AsyncMock()

        async def delayed_generate(request):
            await asyncio.sleep(0.05)
            return GenerationResponse(content="OK", model="test")

        mock_provider.generate = delayed_generate
        mock_factory.create = MagicMock(return_value=mock_provider)

        app = Application(factory=mock_factory, memory=Memory())
        await app.initialize()
        try:
            results = await asyncio.gather(
                app.run("First"),
                app.run("Second"),
                app.run("Third"),
            )
            self.assertEqual(len(app.memory.records), 3)
            prompts = {r.prompt for r in app.memory.records}
            self.assertEqual(prompts, {"First", "Second", "Third"})
        finally:
            await app.shutdown()

    async def test_shutdown_rejects_new_requests(self) -> None:
        mock_factory = MagicMock()
        mock_provider = AsyncMock()

        async def slow_generate(request):
            await asyncio.sleep(0.1)
            return GenerationResponse(content="OK", model="test")

        mock_provider.generate = slow_generate
        mock_factory.create = MagicMock(return_value=mock_provider)

        app = Application(factory=mock_factory, memory=Memory())
        await app.initialize()
        try:
            run_task = asyncio.create_task(app.run("Slow"))
            await asyncio.sleep(0.01)
            await app.shutdown()
            with self.assertRaises(RuntimeError):
                await app.run("After shutdown")
            await run_task
        finally:
            if app._initialized:
                await app.shutdown()

    async def test_shutdown_drains_active_stream(self) -> None:
        mock_factory = MagicMock()
        mock_provider = AsyncMock()

        async def _stream(_r):
            yield StreamingChunk(content="A")
            await asyncio.sleep(0.05)
            yield StreamingChunk(content="B")
            yield StreamingChunk(content="", done=True)

        mock_provider.stream = _stream
        mock_factory.create = MagicMock(return_value=mock_provider)

        app = Application(factory=mock_factory, memory=Memory())
        await app.initialize()
        try:
            stream_gen = await app.run("Stream", stream=True)
            chunks = []
            async for chunk in stream_gen:
                chunks.append(chunk)
            await app.shutdown()
            self.assertEqual(len(chunks), 3)
            self.assertEqual(len(app.memory.records), 1)
        finally:
            if app._initialized:
                await app.shutdown()


# ---------------------------------------------------------------------------
# CLI tests
# ---------------------------------------------------------------------------

class TestCLIParsing(unittest.TestCase):

    def test_create_parser(self) -> None:
        parser = create_parser()
        self.assertIsNotNone(parser)

    def test_parse_run(self) -> None:
        parser = create_parser()
        args = parser.parse_args(["run", "--prompt", "hello"])
        self.assertEqual(args.command, "run")
        self.assertEqual(args.prompt, "hello")
        self.assertFalse(args.stream)
        self.assertEqual(args.temperature, 0.7)

    def test_parse_run_all_options(self) -> None:
        parser = create_parser()
        args = parser.parse_args([
            "run", "--prompt", "hi", "--model", "gpt-4o",
            "--provider", "openai", "--stream",
            "--temperature", "0.5", "--max-tokens", "2048",
            "--system", "be brief", "--json",
        ])
        self.assertEqual(args.prompt, "hi")
        self.assertEqual(args.model, "gpt-4o")
        self.assertEqual(args.provider, "openai")
        self.assertTrue(args.stream)
        self.assertEqual(args.temperature, 0.5)
        self.assertEqual(args.max_tokens, 2048)
        self.assertEqual(args.system, "be brief")
        self.assertTrue(args.json)

    def test_parse_health(self) -> None:
        parser = create_parser()
        args = parser.parse_args(["health"])
        self.assertEqual(args.command, "health")

    def test_parse_models(self) -> None:
        parser = create_parser()
        args = parser.parse_args(["models"])
        self.assertEqual(args.command, "models")

    def test_parse_providers(self) -> None:
        parser = create_parser()
        args = parser.parse_args(["providers"])
        self.assertEqual(args.command, "providers")

    def test_parse_config(self) -> None:
        parser = create_parser()
        args = parser.parse_args(["config"])
        self.assertEqual(args.command, "config")

    def test_parse_version(self) -> None:
        parser = create_parser()
        args = parser.parse_args(["version"])
        self.assertEqual(args.command, "version")

    def test_parse_help(self) -> None:
        parser = create_parser()
        args = parser.parse_args(["help"])
        self.assertEqual(args.command, "help")

    def test_parse_debug(self) -> None:
        parser = create_parser()
        args = parser.parse_args(["--debug", "version"])
        self.assertTrue(args.debug)

    def test_parse_missing_command_raises(self) -> None:
        parser = create_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args([])

    def test_parse_unknown_command(self) -> None:
        parser = create_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["unknown"])


class TestCLIMain(unittest.IsolatedAsyncioTestCase):

    @patch("app.orchestrator.cli.asyncio.run")
    def test_version_exit_code(self, mock_run: AsyncMock) -> None:
        mock_run.return_value = 0
        rc = main(["version"])
        self.assertEqual(rc, 0)

    @patch("app.orchestrator.cli.asyncio.run")
    def test_help_exit_code(self, mock_run: Any) -> None:
        mock_run.return_value = 0
        rc = main(["help"])
        self.assertEqual(rc, 0)

    def test_debug_enables_stack_traces(self) -> None:
        with patch("app.orchestrator.cli.Application") as mock_app_cls:
            mock_app = AsyncMock()
            mock_app_cls.return_value = mock_app
            mock_app.run = AsyncMock(side_effect=ValueError("test error"))

            rc = main(["--debug", "run", "--prompt", "hello"])
            self.assertEqual(rc, 1)

    def test_error_without_debug(self) -> None:
        with patch("app.orchestrator.cli.Application") as mock_app_cls:
            mock_app = AsyncMock()
            mock_app_cls.return_value = mock_app
            mock_app.run = AsyncMock(side_effect=ValueError("test error"))

            rc = main(["run", "--prompt", "hello"])
            self.assertEqual(rc, 1)

    def test_run_command_execution(self) -> None:
        with patch("app.orchestrator.cli.Application") as mock_app_cls:
            mock_app = AsyncMock()
            mock_app_cls.return_value = mock_app
            mock_app.run = AsyncMock(return_value=GenerationResponse(
                content="ok", model="test",
            ))

            rc = main(["run", "--prompt", "hello"])
            self.assertEqual(rc, 0)
            mock_app.initialize.assert_awaited_once()
            mock_app.shutdown.assert_awaited_once()

    def test_health_command(self) -> None:
        with patch("app.orchestrator.cli.Application") as mock_app_cls:
            mock_app = AsyncMock()
            mock_app_cls.return_value = mock_app
            mock_app.health = AsyncMock(return_value={
                "healthy": True,
                "config": {"status": "ok"},
                "registry": {"model_count": 4},
                "providers": {"openai": {"healthy": True, "latency_ms": 10.0}},
                "memory": {"status": "ok"},
                "telemetry": {"status": "ok"},
            })

            rc = main(["health"])
            self.assertEqual(rc, 0)

    def test_health_command_unhealthy(self) -> None:
        with patch("app.orchestrator.cli.Application") as mock_app_cls:
            mock_app = AsyncMock()
            mock_app_cls.return_value = mock_app
            mock_app.health = AsyncMock(return_value={
                "healthy": False,
                "config": {"status": "ok"},
                "registry": {"model_count": 4},
                "providers": {"openai": {"healthy": False, "latency_ms": None, "error": "fail"}},
                "memory": {"status": "ok"},
                "telemetry": {"status": "ok"},
            })

            rc = main(["health"])
            self.assertEqual(rc, 1)

    def test_config_command(self) -> None:
        with patch("app.orchestrator.cli.Application") as mock_app_cls:
            mock_app = AsyncMock()
            mock_app_cls.return_value = mock_app
            mock_app.config = OrchestratorConfig()

            rc = main(["config"])
            self.assertEqual(rc, 0)

    def test_streaming_mode(self) -> None:
        with patch("app.orchestrator.cli.Application") as mock_app_cls:
            mock_app = AsyncMock()
            mock_app_cls.return_value = mock_app

            async def _stream(*a, **kw):
                yield StreamingChunk(content="Hel")
                yield StreamingChunk(content="lo")
                yield StreamingChunk(content="", done=True)
            mock_app.run = AsyncMock(return_value=_stream())

            rc = main(["run", "--prompt", "hello", "--stream"])
            self.assertEqual(rc, 0)

    def test_unknown_command(self) -> None:
        rc = main(["help", "nonexistent"])
        self.assertEqual(rc, 1)

    def test_keyboard_interrupt(self) -> None:
        with patch("app.orchestrator.cli.asyncio.run", side_effect=KeyboardInterrupt):
            rc = main(["version"])
            self.assertEqual(rc, 130)


# ---------------------------------------------------------------------------
# Integration: application with engine
# ---------------------------------------------------------------------------

class TestApplicationEngineIntegration(unittest.IsolatedAsyncioTestCase):

    async def test_application_with_mock_engine(self) -> None:
        mock_factory = MagicMock()
        mock_provider = AsyncMock()
        mock_provider.generate = AsyncMock(return_value=GenerationResponse(
            content="Integration test!", model="gpt-4o",
        ))
        mock_factory.create = MagicMock(return_value=mock_provider)

        app = Application(factory=mock_factory)
        await app.initialize()
        try:
            self.assertTrue(app._initialized)
            response = await app.run("Integration")
            self.assertEqual(response.content, "Integration test!")
        finally:
            await app.shutdown()
            self.assertFalse(app._initialized)

    async def test_streaming_integration(self) -> None:
        mock_factory = MagicMock()
        mock_provider = AsyncMock()

        async def _stream(_r):
            yield StreamingChunk(content="Hello ")
            yield StreamingChunk(content="World")
            yield StreamingChunk(content="", done=True)

        mock_provider.stream = _stream
        mock_factory.create = MagicMock(return_value=mock_provider)

        app = Application(factory=mock_factory)
        await app.initialize()
        try:
            result = await app.run("Hi", stream=True)
            chunks = []
            async for chunk in result:
                chunks.append(chunk)
            self.assertEqual(len(chunks), 3)
            self.assertEqual(chunks[0].content, "Hello ")
            self.assertEqual(chunks[1].content, "World")
            self.assertTrue(chunks[2].done)
        finally:
            await app.shutdown()


# ---------------------------------------------------------------------------
# ModelInfo tests
# ---------------------------------------------------------------------------

class TestModelInfo(unittest.TestCase):

    def test_model_info_immutable(self) -> None:
        info = ModelInfo(id="test", provider="openai")
        with self.assertRaises(AttributeError):
            info.id = "changed"  # type: ignore[misc]

    def test_model_info_defaults(self) -> None:
        info = ModelInfo(id="test", provider="openai")
        self.assertEqual(info.context, 4096)
        self.assertEqual(info.capabilities, ("text",))
        self.assertEqual(info.cost_per_1k_input, 0.0)
        self.assertEqual(info.cost_per_1k_output, 0.0)
        self.assertFalse(info.remote)


# ---------------------------------------------------------------------------
# Route tests
# ---------------------------------------------------------------------------

class TestRoute(unittest.TestCase):

    def test_route_immutable(self) -> None:
        r = Route(provider="openai", model="gpt-4o")
        with self.assertRaises(AttributeError):
            r.provider = "ollama"  # type: ignore[misc]

    def test_route_str(self) -> None:
        self.assertEqual(str(Route("a", "b")), "a/b")


# ---------------------------------------------------------------------------
# RoutedRequest tests
# ---------------------------------------------------------------------------

class TestRoutedRequest(unittest.TestCase):

    def test_routed_request_immutable(self) -> None:
        route = Route("openai", "gpt-4o")
        req = GenerationRequest(messages=(Message(role="user", content="hi"),))
        rr = RoutedRequest(route=route, request=req)
        with self.assertRaises(AttributeError):
            rr.route = Route("ollama", "x")  # type: ignore[misc]


# ---------------------------------------------------------------------------
# RouterError tests
# ---------------------------------------------------------------------------

class TestRouterError(unittest.TestCase):

    def test_router_error_message(self) -> None:
        err = RouterError("something went wrong")
        self.assertEqual(str(err), "something went wrong")

    def test_router_error_with_route(self) -> None:
        route = Route("openai", "gpt-4o")
        err = RouterError("fail", route=route)
        self.assertIs(err.route, route)


# ---------------------------------------------------------------------------
# OrchestratorConfig masking
# ---------------------------------------------------------------------------

class TestMasking(unittest.TestCase):

    def test_mask_empty(self) -> None:
        self.assertEqual(OrchestratorConfig._mask("", 4), "")

    def test_mask_short(self) -> None:
        self.assertEqual(OrchestratorConfig._mask("abc", 4), "abc")

    def test_mask_exact(self) -> None:
        self.assertEqual(OrchestratorConfig._mask("abcd", 4), "abcd")


# ---------------------------------------------------------------------------
# RouterError import check
# ---------------------------------------------------------------------------

class TestRouterErrorImport(unittest.TestCase):

    def test_router_error_is_importable(self) -> None:
        from app.orchestrator.router import RouterError as RE
        self.assertIsNotNone(RE)


# ---------------------------------------------------------------------------
# Router (config-aware) regression tests
# ---------------------------------------------------------------------------


def _stub_global_config(
    default_provider: str = "openai",
    providers: dict[str, ProviderConfig] | None = None,
) -> GlobalConfig:
    """Build a minimal :class:`GlobalConfig` for router tests."""
    if providers is None:
        providers = {
            "openai": ProviderConfig(
                api_key=None,
                default_model="gpt-4o-mini",
            ),
            "ollama": ProviderConfig(
                base_url="http://localhost:11434",
                default_model="minimax-m3:cloud",
            ),
        }
    return GlobalConfig(
        default_provider=default_provider,
        providers=providers,
    )


class TestRequestRouterWithConfig(unittest.TestCase):
    """Regression tests for the config-aware router fix."""

    def setUp(self) -> None:
        self.config = _stub_global_config()
        self.router = RequestRouter(config=self.config)

    def test_provider_only_uses_provider_default_model(self) -> None:
        """When the caller supplies a provider but no model, the router
        MUST use that provider's configured default_model — not the
        global fallback.
        """
        routed = self.router.resolve("hi", provider="ollama")
        self.assertEqual(routed.route.provider, "ollama")
        self.assertEqual(routed.route.model, "minimax-m3:cloud")

    def test_provider_only_openai_uses_openai_default_model(self) -> None:
        routed = self.router.resolve("hi", provider="openai")
        self.assertEqual(routed.route.provider, "openai")
        self.assertEqual(routed.route.model, "gpt-4o-mini")

    def test_explicit_model_wins_over_provider_default(self) -> None:
        routed = self.router.resolve(
            "hi",
            provider="ollama",
            model="custom-ollama-model",
        )
        self.assertEqual(routed.route.provider, "ollama")
        self.assertEqual(routed.route.model, "custom-ollama-model")

    def test_no_provider_no_model_uses_global_default(self) -> None:
        routed = self.router.resolve("hi")
        self.assertEqual(routed.route.provider, "openai")
        self.assertEqual(routed.route.model, "gpt-4o-mini")

    def test_no_provider_no_model_honours_global_default_provider(self) -> None:
        config = _stub_global_config(default_provider="ollama")
        router = RequestRouter(config=config)
        routed = router.resolve("hi")
        self.assertEqual(routed.route.provider, "ollama")
        self.assertEqual(routed.route.model, "minimax-m3:cloud")

    def test_unknown_provider_falls_back_to_legacy_model(self) -> None:
        """If the caller names a provider that the config does not
        know about, the provider hint is preserved and a sensible
        legacy default model is used so the request is not silently
        dropped.
        """
        routed = self.router.resolve("hi", provider="nonexistent")
        self.assertEqual(routed.route.provider, "nonexistent")
        # Legacy fallback applied — not a hard error.
        self.assertEqual(routed.route.model, "gpt-4o-mini")

    def test_request_shape_preserved(self) -> None:
        """The fix must not regress the GenerationRequest construction."""
        routed = self.router.resolve(
            "hi",
            provider="ollama",
            system="be terse",
            temperature=0.2,
            max_tokens=64,
            top_p=0.9,
            stop=["\n"],
            json_mode=True,
        )
        self.assertEqual(routed.route.model, "minimax-m3:cloud")
        self.assertEqual(len(routed.request.messages), 2)
        self.assertEqual(routed.request.messages[0].role, "system")
        self.assertEqual(routed.request.messages[1].content, "hi")
        self.assertEqual(routed.request.temperature, 0.2)
        self.assertEqual(routed.request.max_tokens, 64)
        self.assertEqual(routed.request.top_p, 0.9)
        self.assertEqual(routed.request.stop, ("\n",))
        self.assertTrue(routed.metadata["json_mode"])


class TestRequestRouterLegacy(unittest.TestCase):
    """Backward-compatibility tests for the zero-arg router."""

    def test_zero_arg_resolves_legacy_defaults(self) -> None:
        """``RequestRouter()`` (no config) must still resolve to the
        legacy ``openai`` / ``gpt-4o-mini`` fallback so old callers and
        tests do not break.
        """
        router = RequestRouter()
        routed = router.resolve("hi")
        self.assertEqual(routed.route.provider, "openai")
        self.assertEqual(routed.route.model, "gpt-4o-mini")

    def test_zero_arg_explicit_model_still_works(self) -> None:
        router = RequestRouter()
        routed = router.resolve("hi", model="custom-model")
        self.assertEqual(routed.route.model, "custom-model")
        self.assertEqual(routed.route.provider, "openai")


# ---------------------------------------------------------------------------
# ModelInfo.remote tests
# ---------------------------------------------------------------------------


class TestModelInfoRemoteField(unittest.TestCase):

    def test_default_remote_is_false(self) -> None:
        info = ModelInfo(id="x", provider="openai")
        self.assertFalse(info.remote)

    def test_explicit_remote_true(self) -> None:
        info = ModelInfo(id="x", provider="ollama", remote=True)
        self.assertTrue(info.remote)

    def test_remote_field_preserved_in_registry(self) -> None:
        info = ModelInfo(id="x", provider="ollama", remote=True)
        reg = ModelRegistry().register(info)
        self.assertTrue(reg.get("x").remote)

    def test_minimax_m3_cloud_is_remote(self) -> None:
        reg = ModelRegistry()
        info = reg.get("minimax-m3:cloud")
        self.assertIsNotNone(info)
        self.assertTrue(info.remote)

    def test_nemotron_cloud_is_remote(self) -> None:
        reg = ModelRegistry()
        info = reg.get("nemotron-3-super:cloud")
        self.assertIsNotNone(info)
        self.assertTrue(info.remote)

    def test_local_models_are_not_remote(self) -> None:
        reg = ModelRegistry()
        for mid in ("gpt-4o-mini", "gpt-4o", "llama3.2", "llama3.1"):
            info = reg.get(mid)
            self.assertIsNotNone(info)
            self.assertFalse(
                info.remote,
                f"{mid} should be local (remote=False)",
            )

    def test_remotes_helper(self) -> None:
        reg = ModelRegistry()
        remote_ids = {m.id for m in reg.remotes()}
        self.assertIn("minimax-m3:cloud", remote_ids)
        self.assertIn("nemotron-3-super:cloud", remote_ids)
        self.assertNotIn("llama3.2", remote_ids)
        self.assertNotIn("gpt-4o-mini", remote_ids)

    def test_locals_helper(self) -> None:
        reg = ModelRegistry()
        local_ids = {m.id for m in reg.locals()}
        self.assertIn("llama3.2", local_ids)
        self.assertIn("gpt-4o-mini", local_ids)
        self.assertNotIn("minimax-m3:cloud", local_ids)


# ---------------------------------------------------------------------------
# Environment override regression tests
# ---------------------------------------------------------------------------


class TestEnvOverrides(unittest.TestCase):
    """Verify :class:`OrchestratorConfig` honours env vars and does not
    leak state between tests.
    """

    # Vars under test. Every one of these is unset in setUp and
    # restored in tearDown so tests are order-independent.
    _VARS_UNDER_TEST = (
        "OLLAMA_DEFAULT_MODEL",
        "OLLAMA_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_DEFAULT_MODEL",
        "ORCHESTRATOR_DEBUG",
        "ORCHESTRATOR_LOG_LEVEL",
    )

    def setUp(self) -> None:
        self._saved = {v: os.environ.get(v) for v in self._VARS_UNDER_TEST}
        for v in self._VARS_UNDER_TEST:
            os.environ.pop(v, None)

    def tearDown(self) -> None:
        for v, original in self._saved.items():
            if original is None:
                os.environ.pop(v, None)
            else:
                os.environ[v] = original

    # ---- default behaviour ----------------------------------------------

    def test_ollama_default_model_default(self) -> None:
        """No env var → ``minimax-m3:cloud``."""
        cfg = OrchestratorConfig()
        self.assertEqual(
            cfg.providers.providers["ollama"].default_model,
            "minimax-m3:cloud",
        )

    def test_ollama_default_model_default_via_from_env(self) -> None:
        cfg = OrchestratorConfig.from_env()
        self.assertEqual(
            cfg.providers.providers["ollama"].default_model,
            "minimax-m3:cloud",
        )

    def test_ollama_base_url_default(self) -> None:
        cfg = OrchestratorConfig()
        self.assertEqual(
            cfg.providers.providers["ollama"].base_url,
            "http://localhost:11434",
        )

    def test_openai_api_key_unset_by_default(self) -> None:
        cfg = OrchestratorConfig()
        self.assertIsNone(cfg.providers.providers["openai"].api_key)

    # ---- override behaviour ---------------------------------------------

    def test_ollama_default_model_override_via_constructor(self) -> None:
        os.environ["OLLAMA_DEFAULT_MODEL"] = "llama3.1"
        cfg = OrchestratorConfig()
        self.assertEqual(
            cfg.providers.providers["ollama"].default_model,
            "llama3.1",
        )

    def test_ollama_default_model_override_via_from_env(self) -> None:
        os.environ["OLLAMA_DEFAULT_MODEL"] = "qwen2.5-coder:3b"
        cfg = OrchestratorConfig.from_env()
        self.assertEqual(
            cfg.providers.providers["ollama"].default_model,
            "qwen2.5-coder:3b",
        )

    def test_ollama_default_model_override_via_from_env_explicit_mapping(
        self,
    ) -> None:
        """``from_env`` must accept an explicit mapping and not touch
        the real process environment.
        """
        cfg = OrchestratorConfig.from_env(
            env={"OLLAMA_DEFAULT_MODEL": "custom-model:7b"},
        )
        self.assertEqual(
            cfg.providers.providers["ollama"].default_model,
            "custom-model:7b",
        )
        # Real env must be untouched.
        self.assertNotIn("OLLAMA_DEFAULT_MODEL", os.environ)

    def test_ollama_base_url_override(self) -> None:
        os.environ["OLLAMA_BASE_URL"] = "http://other-host:9999"
        cfg = OrchestratorConfig()
        self.assertEqual(
            cfg.providers.providers["ollama"].base_url,
            "http://other-host:9999",
        )

    def test_openai_api_key_override(self) -> None:
        os.environ["OPENAI_API_KEY"] = "sk-test-1234"
        cfg = OrchestratorConfig()
        self.assertEqual(
            cfg.providers.providers["openai"].api_key,
            "sk-test-1234",
        )

    def test_openai_default_model_override(self) -> None:
        os.environ["OPENAI_DEFAULT_MODEL"] = "gpt-4o"
        cfg = OrchestratorConfig()
        self.assertEqual(
            cfg.providers.providers["openai"].default_model,
            "gpt-4o",
        )

    def test_orchestrator_debug_override(self) -> None:
        os.environ["ORCHESTRATOR_DEBUG"] = "true"
        cfg = OrchestratorConfig.from_env()
        self.assertTrue(cfg.debug)

    def test_orchestrator_log_level_override(self) -> None:
        os.environ["ORCHESTRATOR_LOG_LEVEL"] = "DEBUG"
        cfg = OrchestratorConfig.from_env()
        self.assertEqual(cfg.log_level, "DEBUG")

    # ---- invalid / edge handling ----------------------------------------

    def test_empty_ollama_default_model_is_recorded_verbatim(self) -> None:
        """An explicitly empty env var is recorded faithfully rather
        than being silently substituted by the default. This favours
        debuggability over magic.
        """
        os.environ["OLLAMA_DEFAULT_MODEL"] = ""
        cfg = OrchestratorConfig()
        self.assertEqual(
            cfg.providers.providers["ollama"].default_model,
            "",
        )

    def test_from_env_does_not_mutate_real_environ(self) -> None:
        """``from_env(env=...)`` with an explicit mapping must not
        leak into ``os.environ``.
        """
        OrchestratorConfig.from_env(env={"OLLAMA_DEFAULT_MODEL": "x"})
        self.assertNotIn("OLLAMA_DEFAULT_MODEL", os.environ)


# ---------------------------------------------------------------------------
# SqliteJobStore tests
# ---------------------------------------------------------------------------


def _make_stored_job(
    job_id: str = "test-job-1",
    status: JobStatus = JobStatus.CREATED,
    prompt: str = "test prompt",
    priority: JobPriority = JobPriority.NORMAL,
    **kwargs: Any,
) -> PipelineJob:
    """Utility: return a :class:`PipelineJob` suitable for store tests."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    return PipelineJob(
        id=job_id,
        prompt=prompt,
        priority=priority,
        status=status,
        created_at=now,
        updated_at=now,
        **kwargs,
    )


def _make_full_job(job_id: str = "full-job") -> PipelineJob:
    """Utility: return a :class:`PipelineJob` with every field populated."""
    from datetime import datetime, timezone
    from pathlib import Path
    from app.pipeline.pipeline import PipelineContext
    now = datetime.now(timezone.utc).isoformat()
    ctx = PipelineContext(
        execution_id="exec-test",
        workspace_dir=Path("/tmp"),
        started_at=now,
        original_prompt="full test prompt",
    )
    return PipelineJob(
        id=job_id,
        prompt="full test prompt",
        priority=JobPriority.HIGH,
        status=JobStatus.RUNNING,
        created_at=now,
        updated_at=now,
        queued_at=now,
        started_at=now,
        current_stage="planner",
        retry_count=1,
        max_retries=3,
        last_error=None,
        errors=["warning: something odd"],
        warnings=["note: minor issue"],
        progress=JobProgress(
            current_stage="planner",
            completed_stages=("research", "script"),
            total_stages=8,
        ),
        pipeline_context=ctx,
        metadata={"source": "test", "version": 2},
    )


class TestSqliteJobStore(unittest.TestCase):
    """Unit tests for :class:`SqliteJobStore`."""

    def setUp(self) -> None:
        self.store = SqliteJobStore(":memory:")

    def tearDown(self) -> None:
        self.store.close()

    # -- CRUD --------------------------------------------------------------

    def test_save_and_get(self) -> None:
        job = _make_stored_job("crud-1")
        self.store.save(job)
        loaded = self.store.get("crud-1")
        self.assertEqual(loaded.id, job.id)
        self.assertEqual(loaded.prompt, job.prompt)
        self.assertEqual(loaded.status, job.status)
        self.assertEqual(loaded.priority, job.priority)

    def test_get_nonexistent_raises(self) -> None:
        with self.assertRaises(JobNotFoundError):
            self.store.get("does-not-exist")

    def test_try_get_returns_none_for_missing(self) -> None:
        self.assertIsNone(self.store.try_get("does-not-exist"))

    def test_try_get_returns_job_for_existing(self) -> None:
        job = _make_stored_job("try-get-ok")
        self.store.save(job)
        loaded = self.store.try_get("try-get-ok")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.id, job.id)  # type: ignore[union-attr]

    def test_save_overwrites_existing(self) -> None:
        job1 = _make_stored_job("overwrite", prompt="original")
        job2 = _make_stored_job("overwrite", prompt="replacement")
        self.store.save(job1)
        self.store.save(job2)
        loaded = self.store.get("overwrite")
        self.assertEqual(loaded.prompt, "replacement")

    def test_delete_removes_job(self) -> None:
        job = _make_stored_job("del-me")
        self.store.save(job)
        self.store.delete("del-me")
        with self.assertRaises(JobNotFoundError):
            self.store.get("del-me")

    def test_delete_nonexistent_is_noop(self) -> None:
        self.store.delete("does-not-exist")

    # -- List --------------------------------------------------------------

    def test_list_empty(self) -> None:
        self.assertEqual(self.store.list(), [])

    def test_list_all_returns_all_jobs(self) -> None:
        jobs = [_make_stored_job(f"list-all-{i}") for i in range(3)]
        for j in jobs:
            self.store.save(j)
        result = self.store.list()
        self.assertEqual(len(result), 3)

    def test_list_by_status(self) -> None:
        running = _make_stored_job("running-1", status=JobStatus.RUNNING)
        failed = _make_stored_job("failed-1", status=JobStatus.FAILED)
        self.store.save(running)
        self.store.save(failed)

        running_list = self.store.list(status=JobStatus.RUNNING)
        self.assertEqual(len(running_list), 1)
        self.assertEqual(running_list[0].id, "running-1")

        failed_list = self.store.list(status=JobStatus.FAILED)
        self.assertEqual(len(failed_list), 1)
        self.assertEqual(failed_list[0].id, "failed-1")

    def test_list_with_limit(self) -> None:
        for i in range(5):
            self.store.save(_make_stored_job(f"limit-{i}"))
        self.assertEqual(len(self.store.list(limit=2)), 2)
        self.assertEqual(len(self.store.list(limit=0)), 0)

    def test_list_by_status_with_limit(self) -> None:
        for i in range(5):
            self.store.save(
                _make_stored_job(f"ls-{i}", status=JobStatus.CREATED),
            )
        for i in range(3):
            self.store.save(
                _make_stored_job(f"running-ls-{i}", status=JobStatus.RUNNING),
            )
        created = self.store.list(status=JobStatus.CREATED, limit=2)
        self.assertEqual(len(created), 2)
        running = self.store.list(status=JobStatus.RUNNING, limit=10)
        self.assertEqual(len(running), 3)

    def test_list_negative_limit_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.store.list(limit=-1)

    # -- Round-trip fidelity -----------------------------------------------

    def test_round_trip_all_fields(self) -> None:
        job = _make_full_job("rt-all")
        self.store.save(job)
        loaded = self.store.get("rt-all")
        self.assertEqual(loaded.id, job.id)
        self.assertEqual(loaded.prompt, job.prompt)
        self.assertEqual(loaded.priority, job.priority)
        self.assertEqual(loaded.status, job.status)
        self.assertEqual(loaded.created_at, job.created_at)
        self.assertEqual(loaded.updated_at, job.updated_at)
        self.assertEqual(loaded.queued_at, job.queued_at)
        self.assertEqual(loaded.started_at, job.started_at)
        self.assertEqual(loaded.current_stage, job.current_stage)
        self.assertEqual(loaded.retry_count, job.retry_count)
        self.assertEqual(loaded.max_retries, job.max_retries)
        self.assertEqual(loaded.last_error, job.last_error)
        self.assertEqual(loaded.errors, job.errors)
        self.assertEqual(loaded.warnings, job.warnings)
        self.assertEqual(loaded.metadata, job.metadata)

    def test_round_trip_progress(self) -> None:
        job = _make_full_job("rt-progress")
        self.store.save(job)
        loaded = self.store.get("rt-progress")
        self.assertEqual(loaded.progress.current_stage, job.progress.current_stage)
        self.assertEqual(
            loaded.progress.completed_stages,
            job.progress.completed_stages,
        )
        self.assertEqual(loaded.progress.total_stages, job.progress.total_stages)

    def test_round_trip_pipeline_context(self) -> None:
        job = _make_full_job("rt-ctx")
        self.store.save(job)
        loaded = self.store.get("rt-ctx")
        self.assertIsNotNone(loaded.pipeline_context)
        ctx = loaded.pipeline_context
        self.assertEqual(ctx["execution_id"], "exec-test")  # type: ignore[index]
        self.assertEqual(ctx["original_prompt"], "full test prompt")  # type: ignore[index]

    def test_round_trip_terminal_statuses(self) -> None:
        for status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED):
            job = _make_stored_job(f"status-{status.value}", status=status)
            self.store.save(job)
            loaded = self.store.get(f"status-{status.value}")
            self.assertEqual(loaded.status, status)

    def test_round_trip_metadata(self) -> None:
        job = _make_stored_job("rt-meta", metadata={"key": "value", "num": 42})
        self.store.save(job)
        loaded = self.store.get("rt-meta")
        self.assertEqual(loaded.metadata, {"key": "value", "num": 42})

    def test_round_trip_errors_and_warnings(self) -> None:
        job = _make_stored_job(
            "rt-err",
            errors=["err1", "err2"],
            warnings=["warn1"],
        )
        self.store.save(job)
        loaded = self.store.get("rt-err")
        self.assertEqual(loaded.errors, ["err1", "err2"])
        self.assertEqual(loaded.warnings, ["warn1"])

    def test_empty_fields_round_trip(self) -> None:
        job = _make_stored_job("empty-fields")
        self.store.save(job)
        loaded = self.store.get("empty-fields")
        self.assertIsNone(loaded.queued_at)
        self.assertIsNone(loaded.started_at)
        self.assertIsNone(loaded.paused_at)
        self.assertIsNone(loaded.finished_at)
        self.assertIsNone(loaded.pipeline_context)
        self.assertEqual(loaded.errors, [])
        self.assertEqual(loaded.warnings, [])
        self.assertEqual(loaded.metadata, {})

    # -- Persistence -------------------------------------------------------

    def test_persistence_across_instances(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        try:
            store1 = SqliteJobStore(db_path)
            job = _make_stored_job("persist-1")
            store1.save(job)
            store1.close()

            store2 = SqliteJobStore(db_path)
            loaded = store2.get("persist-1")
            self.assertEqual(loaded.id, "persist-1")
            self.assertEqual(loaded.prompt, "test prompt")
            self.assertEqual(loaded.status, JobStatus.CREATED)
            store2.close()
        finally:
            os.unlink(db_path)

    # -- Constructor edge cases --------------------------------------------

    def test_empty_path_raises(self) -> None:
        with self.assertRaises(ValueError):
            SqliteJobStore("")

    def test_in_memory_mode(self) -> None:
        store = SqliteJobStore(":memory:")
        job = _make_stored_job("mem-test")
        store.save(job)
        loaded = store.get("mem-test")
        self.assertEqual(loaded.id, "mem-test")
        store.close()


class TestSqliteJobStoreConcurrency(unittest.TestCase):
    """Concurrent access tests for :class:`SqliteJobStore`."""

    def setUp(self) -> None:
        self.store = SqliteJobStore(":memory:")

    def tearDown(self) -> None:
        self.store.close()

    def test_concurrent_save_and_get(self) -> None:
        n_jobs = 20
        saved_jobs: list[PipelineJob] = [
            _make_stored_job(f"con-{i}") for i in range(n_jobs)
        ]

        def writer(j: PipelineJob) -> None:
            self.store.save(j)

        threads = [
            threading.Thread(target=writer, args=(j,))
            for j in saved_jobs
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        for j in saved_jobs:
            loaded = self.store.get(j.id)
            self.assertEqual(loaded.id, j.id)

    def test_concurrent_read_write(self) -> None:
        self.store.save(_make_stored_job("rw-target"))
        results: list[str] = []

        def reader() -> None:
            for _ in range(10):
                try:
                    j = self.store.get("rw-target")
                    if j is not None:
                        results.append("ok")
                except JobNotFoundError:
                    results.append("miss")

        def writer() -> None:
            for i in range(10):
                self.store.save(
                    _make_stored_job("rw-target", prompt=f"write-{i}"),
                )

        r = threading.Thread(target=reader)
        w = threading.Thread(target=writer)
        r.start()
        w.start()
        r.join()
        w.join()

        self.assertGreater(len(results), 0)
        final = self.store.get("rw-target")
        self.assertIn(final.prompt, [f"write-{i}" for i in range(10)])

    def test_concurrent_list_and_write(self) -> None:
        for i in range(5):
            self.store.save(_make_stored_job(f"clw-{i}"))

        def lister() -> None:
            for _ in range(10):
                self.store.list()

        def writer() -> None:
            for i in range(5, 15):
                self.store.save(_make_stored_job(f"clw-{i}"))

        r = threading.Thread(target=lister)
        w = threading.Thread(target=writer)
        r.start()
        w.start()
        r.join()
        w.join()

        all_jobs = self.store.list()
        self.assertGreaterEqual(len(all_jobs), 10)


# ---------------------------------------------------------------------------
# FileEventBus tests
# ---------------------------------------------------------------------------


class TestFileEventBus(unittest.TestCase):
    """Unit tests for :class:`FileEventBus`."""

    def setUp(self) -> None:
        self.tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".log", delete=False)
        self.log_path = self.tmp.name
        self.tmp.close()

    def tearDown(self) -> None:
        if os.path.exists(self.log_path):
            os.unlink(self.log_path)

    def _make_event(
        self,
        event_type: JobEventType = JobEventType.JOB_CREATED,
        job_id: str = "test-job",
    ) -> JobEvent:
        return JobEvent(
            event_type=event_type,
            job_id=job_id,
            occurred_at="2026-07-11T00:00:00Z",
            data={"key": "value"},
        )

    def test_publish_creates_file(self) -> None:
        bus = FileEventBus(self.log_path)
        os.unlink(self.log_path)
        bus.publish(self._make_event())
        self.assertTrue(os.path.exists(self.log_path))

    def test_publish_writes_event(self) -> None:
        bus = FileEventBus(self.log_path)
        bus.publish(self._make_event())
        with open(self.log_path) as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 1)
        parsed = json.loads(lines[0])
        self.assertEqual(parsed["event_type"], "job_created")
        self.assertEqual(parsed["job_id"], "test-job")

    def test_publish_multiple_events(self) -> None:
        bus = FileEventBus(self.log_path)
        for i in range(5):
            bus.publish(self._make_event(job_id=f"multi-{i}"))
        with open(self.log_path) as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 5)
        for i, line in enumerate(lines):
            parsed = json.loads(line)
            self.assertEqual(parsed["job_id"], f"multi-{i}")

    def test_publish_all_event_types(self) -> None:
        bus = FileEventBus(self.log_path)
        for event_type in JobEventType:
            bus.publish(self._make_event(event_type=event_type))
        with open(self.log_path) as f:
            lines = f.readlines()
        self.assertEqual(len(lines), len(JobEventType))
        for line in lines:
            parsed = json.loads(line)
            self.assertIn(parsed["event_type"], {e.value for e in JobEventType})

    def test_publish_appends(self) -> None:
        bus = FileEventBus(self.log_path)
        bus.publish(self._make_event(job_id="first"))
        bus.publish(self._make_event(job_id="second"))
        with open(self.log_path) as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("first", lines[0])
        self.assertIn("second", lines[1])

    def test_publish_concurrent(self) -> None:
        bus = FileEventBus(self.log_path)
        n_events = 20

        def publisher(idx: int) -> None:
            bus.publish(self._make_event(job_id=f"concurrent-{idx}"))

        threads = [
            threading.Thread(target=publisher, args=(i,))
            for i in range(n_events)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        with open(self.log_path) as f:
            lines = f.readlines()
        self.assertEqual(len(lines), n_events)
        seen_ids = {json.loads(line)["job_id"] for line in lines}
        expected_ids = {f"concurrent-{i}" for i in range(n_events)}
        self.assertEqual(seen_ids, expected_ids)

    def test_publish_round_trip(self) -> None:
        bus = FileEventBus(self.log_path)
        original = self._make_event(
            event_type=JobEventType.JOB_COMPLETED,
            job_id="roundtrip",
        )
        bus.publish(original)
        with open(self.log_path) as f:
            data = json.loads(f.readline())
        self.assertEqual(data["event_type"], "job_completed")
        self.assertEqual(data["job_id"], "roundtrip")
        self.assertEqual(data["occurred_at"], "2026-07-11T00:00:00Z")
        self.assertEqual(data["data"], {"key": "value"})

    def test_empty_path_raises(self) -> None:
        with self.assertRaises(ValueError):
            FileEventBus("")

    def test_repr(self) -> None:
        bus = FileEventBus(self.log_path)
        self.assertIn(self.log_path, repr(bus))


# ---------------------------------------------------------------------------
# Config wiring tests
# ---------------------------------------------------------------------------


class TestOrchestratorConfigStoragePaths(unittest.TestCase):
    """Verify ``db_path`` and ``event_log_path`` defaults and overrides."""

    def test_default_db_path(self) -> None:
        config = OrchestratorConfig()
        self.assertEqual(config.db_path, "jobs.db")

    def test_default_event_log_path(self) -> None:
        config = OrchestratorConfig()
        self.assertEqual(config.event_log_path, "events.log")

    def test_custom_db_path(self) -> None:
        config = OrchestratorConfig(db_path="/custom/path/jobs.db")
        self.assertEqual(config.db_path, "/custom/path/jobs.db")

    def test_custom_event_log_path(self) -> None:
        config = OrchestratorConfig(event_log_path="/custom/path/events.log")
        self.assertEqual(config.event_log_path, "/custom/path/events.log")

    def test_from_env_preserves_defaults(self) -> None:
        config = OrchestratorConfig.from_env()
        self.assertEqual(config.db_path, "jobs.db")
        self.assertEqual(config.event_log_path, "events.log")

    def test_default_worker_concurrency(self) -> None:
        config = OrchestratorConfig()
        self.assertEqual(config.worker_concurrency, 1)

    def test_custom_worker_concurrency(self) -> None:
        config = OrchestratorConfig(worker_concurrency=4)
        self.assertEqual(config.worker_concurrency, 4)


# ---------------------------------------------------------------------------
# Application worker tests
# ---------------------------------------------------------------------------


class TestApplicationWorker(unittest.IsolatedAsyncioTestCase):
    """Tests for async job worker integration with mocked JobManager."""

    def setUp(self) -> None:
        self.mock_jm = MagicMock(spec_set=[
            "create_job", "enqueue_job", "get_job", "list_jobs",
            "start_job", "cancel_job", "queue", "store",
        ])
        self.mock_jm.queue = MagicMock()
        self.mock_jm.queue.size.return_value = 0
        self.mock_jm.store = MagicMock()
        self.app = Application(job_manager=self.mock_jm)

    async def asyncSetUp(self) -> None:
        await self.app.initialize()

    async def asyncTearDown(self) -> None:
        await self.app.shutdown()

    def _no_recovery(self) -> None:
        """Configure mocks to skip recovery."""
        self.mock_jm.list_jobs.side_effect = (
            lambda *, status=None, limit=None: []
        )

    # -- submit_job --------------------------------------------------------

    async def test_submit_job_creates_and_enqueues(self) -> None:
        mock_job = MagicMock()
        mock_job.id = "new-job-1"
        self.mock_jm.create_job.return_value = mock_job

        result = self.app.submit_job("test prompt")

        self.mock_jm.create_job.assert_called_once_with(
            prompt="test prompt",
            priority=JobPriority.NORMAL,
            max_retries=None,
            metadata=None,
        )
        self.mock_jm.enqueue_job.assert_called_once_with("new-job-1")
        self.assertEqual(result, mock_job)

    async def test_submit_job_with_custom_priority(self) -> None:
        mock_job = MagicMock()
        mock_job.id = "high-job"
        self.mock_jm.create_job.return_value = mock_job

        self.app.submit_job("hi", priority=JobPriority.HIGH)

        self.mock_jm.create_job.assert_called_once_with(
            prompt="hi",
            priority=JobPriority.HIGH,
            max_retries=None,
            metadata=None,
        )

    async def test_submit_job_with_metadata(self) -> None:
        mock_job = MagicMock()
        mock_job.id = "meta-job"
        self.mock_jm.create_job.return_value = mock_job

        self.app.submit_job("hi", metadata={"source": "test"})

        self.mock_jm.create_job.assert_called_once_with(
            prompt="hi",
            priority=JobPriority.NORMAL,
            max_retries=None,
            metadata={"source": "test"},
        )

    # -- get_job / list_jobs -----------------------------------------------

    async def test_get_job_delegates(self) -> None:
        mock_job = MagicMock()
        self.mock_jm.get_job.return_value = mock_job

        result = self.app.get_job("job-42")

        self.mock_jm.get_job.assert_called_once_with("job-42")
        self.assertEqual(result, mock_job)

    async def test_get_job_raises_for_missing(self) -> None:
        self.mock_jm.get_job.side_effect = JobNotFoundError("missing")

        with self.assertRaises(JobNotFoundError):
            self.app.get_job("missing")

    async def test_list_jobs_delegates(self) -> None:
        mock_jobs = [MagicMock(), MagicMock()]
        self.mock_jm.list_jobs.return_value = mock_jobs

        result = self.app.list_jobs()

        self.mock_jm.list_jobs.assert_called_once_with(status=None, limit=None)
        self.assertEqual(result, mock_jobs)

    async def test_list_jobs_with_filters(self) -> None:
        self.app.list_jobs(status=JobStatus.RUNNING, limit=5)

        self.mock_jm.list_jobs.assert_called_once_with(
            status=JobStatus.RUNNING, limit=5,
        )

    # -- cancel_job --------------------------------------------------------

    async def test_cancel_job_delegates(self) -> None:
        mock_job = MagicMock()
        mock_job.id = "job-77"
        self.mock_jm.cancel_job.return_value = mock_job

        result = self.app.cancel_job("job-77")

        self.mock_jm.cancel_job.assert_called_once_with("job-77")
        self.assertEqual(result, mock_job)

    # -- enqueue_job -------------------------------------------------------

    async def test_enqueue_job_delegates(self) -> None:
        mock_job = MagicMock()
        self.mock_jm.enqueue_job.return_value = mock_job

        result = self.app.enqueue_job("job-99")

        self.mock_jm.enqueue_job.assert_called_once_with("job-99")
        self.assertEqual(result, mock_job)

    # -- worker lifecycle --------------------------------------------------

    async def test_worker_not_started_by_default(self) -> None:
        self.assertFalse(self.app._worker_started)
        self.assertEqual(len(self.app._worker_tasks), 0)

    async def test_start_worker_recovers_queued_jobs(self) -> None:
        queued = MagicMock()
        queued.id = "orphan"
        queued.status = JobStatus.QUEUED

        def _list_side(*, status=None, limit=None):
            return [] if status == JobStatus.RUNNING else [queued]

        self.mock_jm.list_jobs.side_effect = _list_side

        await self.app.start_worker()
        await self.app.stop_worker()

        self.mock_jm.list_jobs.assert_any_call(status=JobStatus.RUNNING)
        self.mock_jm.list_jobs.assert_any_call(status=JobStatus.QUEUED)
        self.mock_jm.queue.enqueue.assert_called_with(queued)

    async def test_start_worker_reconciles_running_jobs(self) -> None:
        running = MagicMock()
        running.id = "running-job"
        running.status = JobStatus.RUNNING

        def _list_side(*, status=None, limit=None):
            return [running] if status == JobStatus.RUNNING else []

        self.mock_jm.list_jobs.side_effect = _list_side

        await self.app.start_worker()
        await self.app.stop_worker()

        self.mock_jm.cancel_job.assert_called_with("running-job")

    async def test_start_worker_idempotent(self) -> None:
        self.mock_jm.list_jobs.side_effect = (
            lambda *, status=None, limit=None: []
        )
        await self.app.start_worker()
        self.assertTrue(self.app._worker_started)

        tasks_before = set(self.app._worker_tasks)
        await self.app.start_worker()
        self.assertTrue(self.app._worker_started)

        self.assertEqual(
            set(self.app._worker_tasks), tasks_before,
        )
        await self.app.stop_worker()

    async def test_stop_worker_cancels_task(self) -> None:
        self._no_recovery()
        await self.app.start_worker()
        self.assertEqual(len(self.app._worker_tasks), 1)

        await self.app.stop_worker()

        self.assertEqual(len(self.app._worker_tasks), 0)

    async def test_shutdown_closes_store(self) -> None:
        self._no_recovery()
        await self.app.start_worker()
        await self.app.shutdown()

        self.mock_jm.store.close.assert_called_once()

    async def test_worker_processes_dequeued_job(self) -> None:
        job = MagicMock()
        job.id = "worker-job"
        self._no_recovery()
        self.mock_jm.queue.dequeue.side_effect = [job, None]

        await self.app.start_worker()
        await asyncio.sleep(0.3)
        await self.app.stop_worker()

        self.mock_jm.start_job.assert_called_once_with("worker-job")

    async def test_worker_handles_start_job_error(self) -> None:
        job = MagicMock()
        job.id = "failing-job"
        self._no_recovery()
        self.mock_jm.queue.dequeue.side_effect = [job, None]
        self.mock_jm.start_job.side_effect = RuntimeError("pipeline failed")

        await self.app.start_worker()
        await asyncio.sleep(0.3)
        await self.app.stop_worker()

        self.mock_jm.start_job.assert_called_once_with("failing-job")

    async def test_worker_polls_when_queue_empty(self) -> None:
        self._no_recovery()
        self.mock_jm.queue.dequeue.side_effect = [None, None, None]

        await self.app.start_worker()
        await asyncio.sleep(0.35)
        await self.app.stop_worker()

        self.assertGreaterEqual(self.mock_jm.queue.dequeue.call_count, 2)

    async def test_shutdown_stops_worker(self) -> None:
        self._no_recovery()
        await self.app.start_worker()
        self.assertTrue(self.app._worker_started)

        await self.app.shutdown()

        self.assertFalse(self.app._worker_started)
        self.assertEqual(len(self.app._worker_tasks), 0)

    # -- default_job_manager property --------------------------------------

    def test_job_manager_default_construction(self) -> None:
        app = Application()
        jm = app.job_manager
        self.assertIsNotNone(jm)
        self.assertIs(jm, app.job_manager)

    def test_job_manager_injected(self) -> None:
        jm = MagicMock()
        app = Application(job_manager=jm)
        self.assertIs(app.job_manager, jm)


# ---------------------------------------------------------------------------
# Integration tests
# ---------------------------------------------------------------------------


class TestApplicationWorkerIntegration(unittest.IsolatedAsyncioTestCase):
    """End-to-end tests with real SqliteJobStore and mock pipeline."""

    def setUp(self) -> None:
        self.store = SqliteJobStore(":memory:")

    def _make_pipeline(
        self,
        ctx: PipelineContext | None = None,
        exc: BaseException | None = None,
    ) -> MagicMock:
        p = MagicMock(spec=Pipeline)
        p.stages = ()
        p.config = PipelineConfig()
        if exc is not None:
            p.run.side_effect = exc
        else:
            p.run.return_value = ctx or PipelineContext.bootstrap(
                "default", config=PipelineConfig(),
            )
        return p

    def _make_jm(
        self,
        pipeline: MagicMock | None = None,
    ) -> JobManager:
        return JobManager(
            pipeline=pipeline or self._make_pipeline(),
            config=JobManagerConfig(),
            store=self.store,
        )

    async def _run_job(
        self,
        prompt: str = "test",
        *,
        pipeline: MagicMock | None = None,
    ) -> tuple[Application, list[PipelineJob]]:
        jm = self._make_jm(pipeline=pipeline)
        app = Application(job_manager=jm)
        await app.start_worker()
        app.submit_job(prompt)
        await asyncio.sleep(0.5)
        await app.stop_worker()
        jobs = app.list_jobs()
        await app.shutdown()
        return app, jobs

    # -- successful execution ----------------------------------------------

    async def test_successful_execution(self) -> None:
        ctx = PipelineContext.bootstrap("hi", config=PipelineConfig())
        pipeline = self._make_pipeline(ctx=ctx)
        app, jobs = await self._run_job("hi", pipeline=pipeline)

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].status, JobStatus.COMPLETED)
        pipeline.run.assert_called_once()

    async def test_successful_sets_finished_at(self) -> None:
        ctx = PipelineContext.bootstrap("hi", config=PipelineConfig())
        pipeline = self._make_pipeline(ctx=ctx)
        app, jobs = await self._run_job("hi", pipeline=pipeline)

        j = jobs[0]
        self.assertIsNotNone(j.finished_at)
        self.assertIsNotNone(j.started_at)
        self.assertIsNotNone(j.queued_at)

    # -- execution failure ------------------------------------------------

    async def test_execution_failure(self) -> None:
        pipeline = self._make_pipeline(
            exc=RuntimeError("stage crashed"),
        )
        app, jobs = await self._run_job("fail", pipeline=pipeline)

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].status, JobStatus.FAILED)
        self.assertIsNotNone(jobs[0].last_error)

    async def test_execution_failure_sets_finished_at(self) -> None:
        pipeline = self._make_pipeline(exc=ValueError("bad"))
        app, jobs = await self._run_job("fail", pipeline=pipeline)

        self.assertIsNotNone(jobs[0].finished_at)

    # -- cancellation ------------------------------------------------------

    async def test_cancellation(self) -> None:
        jm = self._make_jm()
        app = Application(job_manager=jm)
        await app.start_worker()

        job = app.submit_job("cancel me")
        app.cancel_job(job.id)

        await asyncio.sleep(0.3)
        await app.stop_worker()

        jobs = app.list_jobs()
        self.assertEqual(jobs[0].status, JobStatus.CANCELLED)
        await app.shutdown()

    async def test_cancellation_before_worker(self) -> None:
        jm = self._make_jm()
        app = Application(job_manager=jm)

        job = app.submit_job("cancel me")
        app.cancel_job(job.id)

        await app.start_worker()
        await asyncio.sleep(0.3)
        await app.stop_worker()

        jobs = app.list_jobs()
        self.assertEqual(jobs[0].status, JobStatus.CANCELLED)
        await app.shutdown()

    async def test_cancel_terminal_job_raises(self) -> None:
        jm = self._make_jm(pipeline=self._make_pipeline())
        app = Application(job_manager=jm)

        app.submit_job("quick")
        await app.start_worker()
        await asyncio.sleep(0.5)
        await app.stop_worker()

        jobs = app.list_jobs()
        with self.assertRaises(JobCancellationError):
            app.cancel_job(jobs[0].id)
        await app.shutdown()

    # -- concurrency -------------------------------------------------------

    async def test_worker_concurrency_respected(self) -> None:
        pipeline = self._make_pipeline()
        jm = self._make_jm(pipeline=pipeline)

        config = OrchestratorConfig(worker_concurrency=3)
        app = Application(config=config, job_manager=jm)
        await app.start_worker()

        self.assertEqual(len(app._worker_tasks), 3)
        await app.stop_worker()
        await app.shutdown()

    async def test_concurrent_job_processing(self) -> None:
        pipeline = self._make_pipeline()
        jm = self._make_jm(pipeline=pipeline)

        config = OrchestratorConfig(worker_concurrency=3)
        app = Application(config=config, job_manager=jm)
        await app.start_worker()

        for i in range(5):
            app.submit_job(f"job-{i}")

        await asyncio.sleep(1.0)
        await app.stop_worker()

        jobs = app.list_jobs()
        self.assertEqual(len(jobs), 5)
        for j in jobs:
            self.assertEqual(j.status, JobStatus.COMPLETED)
        await app.shutdown()

    # -- duplicate job protection ------------------------------------------

    async def test_duplicate_start_raises(self) -> None:
        store = SqliteJobStore(":memory:")
        pipeline = self._make_pipeline()
        jm = JobManager(
            pipeline=pipeline,
            config=JobManagerConfig(),
            store=store,
        )
        job = jm.create_job("dup me")
        jm.enqueue_job(job.id)

        # Claim and execute once
        first = jm.start_job(job.id)

        # Second start on same job should raise
        with self.assertRaises(InvalidJobStateError):
            jm.start_job(job.id)

        self.assertEqual(first.status, JobStatus.COMPLETED)
        store.close()

    async def test_worker_ignores_duplicate(self) -> None:
        store = SqliteJobStore(":memory:")
        pipeline = self._make_pipeline()
        jm = JobManager(
            pipeline=pipeline,
            config=JobManagerConfig(),
            store=store,
        )

        # Manually submit + enqueue the job twice
        job = jm.create_job("twice")
        jm.enqueue_job(job.id)
        jm.queue.enqueue(jm.get_job(job.id))  # second copy in queue

        app = Application(job_manager=jm)
        await app.start_worker()
        await asyncio.sleep(0.5)
        await app.stop_worker()

        final = app.get_job(job.id)
        self.assertEqual(final.status, JobStatus.COMPLETED)
        await app.shutdown()

    # -- restart recovery --------------------------------------------------

    async def test_restart_recovers_queued_jobs(self) -> None:
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        try:
            # Phase 1: create a QUEUED job, then "crash"
            store1 = SqliteJobStore(db_path)
            pipeline1 = self._make_pipeline()
            jm1 = JobManager(
                pipeline=pipeline1,
                config=JobManagerConfig(),
                store=store1,
            )
            job = jm1.create_job("recover me")
            jm1.enqueue_job(job.id)
            self.assertEqual(job.status, JobStatus.CREATED)  # pre-enqueue
            queued = jm1.get_job(job.id)
            self.assertEqual(queued.status, JobStatus.QUEUED)
            store1.close()

            # Phase 2: restart with fresh pipeline + manager
            store2 = SqliteJobStore(db_path)
            pipeline2 = self._make_pipeline()
            jm2 = JobManager(
                pipeline=pipeline2,
                config=JobManagerConfig(),
                store=store2,
            )
            app = Application(job_manager=jm2)
            await app.start_worker()
            await asyncio.sleep(0.5)
            await app.stop_worker()

            recovered = app.get_job(job.id)
            self.assertEqual(
                recovered.status, JobStatus.COMPLETED,
                f"Expected COMPLETED, got {recovered.status.value}",
            )
            await app.shutdown()
        finally:
            try:
                os.unlink(db_path)
            except OSError:
                pass

    async def test_restart_reconciles_running_jobs(self) -> None:
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        try:
            # Phase 1: create a job and manually set to RUNNING
            store1 = SqliteJobStore(db_path)
            pipeline1 = self._make_pipeline()
            jm1 = JobManager(
                pipeline=pipeline1,
                config=JobManagerConfig(),
                store=store1,
            )
            job = jm1.create_job("running crash")
            jm1.enqueue_job(job.id)
            # Manually force to RUNNING (simulates crash mid-execution)
            running = jm1.get_job(job.id)
            from dataclasses import replace
            running = replace(running, status=JobStatus.RUNNING)
            store1.save(running)
            store1.close()

            # Phase 2: restart, should reconcile RUNNING -> CANCELLED
            store2 = SqliteJobStore(db_path)
            pipeline2 = self._make_pipeline()
            jm2 = JobManager(
                pipeline=pipeline2,
                config=JobManagerConfig(),
                store=store2,
            )
            app = Application(job_manager=jm2)
            await app.start_worker()
            await asyncio.sleep(0.3)
            await app.stop_worker()

            recovered = app.get_job(job.id)
            self.assertEqual(
                recovered.status, JobStatus.CANCELLED,
                f"Expected CANCELLED, got {recovered.status.value}",
            )
            await app.shutdown()
        finally:
            try:
                os.unlink(db_path)
            except OSError:
                pass

    # -- EventBus notifications -------------------------------------------

    async def test_eventbus_events_on_success(self) -> None:
        event_bus = MagicMock()
        pipeline = self._make_pipeline()
        jm = JobManager(
            pipeline=pipeline,
            config=JobManagerConfig(),
            store=self.store,
            event_bus=event_bus,
        )
        app = Application(job_manager=jm)
        await app.start_worker()
        app.submit_job("event test")
        await asyncio.sleep(0.5)
        await app.stop_worker()

        published_types = [
            call[0][0].event_type.value
            for call in event_bus.publish.call_args_list
        ]
        await app.shutdown()
        self.assertIn(JobEventType.JOB_CREATED.value, published_types)
        self.assertIn(JobEventType.JOB_QUEUED.value, published_types)
        self.assertIn(JobEventType.JOB_STARTED.value, published_types)
        self.assertIn(JobEventType.JOB_COMPLETED.value, published_types)

    async def test_eventbus_events_on_failure(self) -> None:
        event_bus = MagicMock()
        pipeline = self._make_pipeline(exc=RuntimeError("boom"))
        jm = JobManager(
            pipeline=pipeline,
            config=JobManagerConfig(),
            store=self.store,
            event_bus=event_bus,
        )
        app = Application(job_manager=jm)
        await app.start_worker()
        app.submit_job("fail event")
        await asyncio.sleep(0.5)
        await app.stop_worker()

        published_types = {
            call[0][0].event_type.value
            for call in event_bus.publish.call_args_list
        }
        await app.shutdown()
        self.assertIn(JobEventType.JOB_FAILED.value, published_types)

    # -- SQLite persistence ------------------------------------------------

    async def test_sqlite_persists_job_data(self) -> None:
        pipeline = self._make_pipeline()
        jm = self._make_jm(pipeline=pipeline)
        app = Application(job_manager=jm)
        await app.start_worker()
        app.submit_job("persist me", metadata={"source": "sqlite-test"})
        await asyncio.sleep(0.5)
        await app.stop_worker()

        jobs = app.list_jobs()
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual(j.prompt, "persist me")
        self.assertEqual(j.status, JobStatus.COMPLETED)
        self.assertEqual(j.metadata.get("source"), "sqlite-test")
        self.assertIsNotNone(j.created_at)
        self.assertIsNotNone(j.updated_at)
        self.assertIsNotNone(j.started_at)
        self.assertIsNotNone(j.finished_at)
        self.assertIsNotNone(j.queued_at)
        await app.shutdown()

    async def test_sqlite_round_trip_via_store(self) -> None:
        pipeline = self._make_pipeline()
        jm = self._make_jm(pipeline=pipeline)
        app = Application(job_manager=jm)
        await app.start_worker()
        app.submit_job("round trip")
        await asyncio.sleep(0.5)
        await app.stop_worker()

        # Read directly from store to verify persistence
        all_jobs = self.store.list()
        self.assertEqual(len(all_jobs), 1)
        self.assertEqual(all_jobs[0].prompt, "round trip")
        await app.shutdown()


if __name__ == "__main__":
    unittest.main()
