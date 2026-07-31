from __future__ import annotations

import argparse
import asyncio
import os
import platform
import sys
import traceback
from collections.abc import AsyncIterator
from typing import Any

from app.main import run_pipeline as _run_pipeline
from app.orchestrator.application import Application
from app.orchestrator.config import OrchestratorConfig
from app.providers.models import StreamingChunk


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="orchestrator",
        description="ytbot orchestrator — AI video creation platform",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        default=False,
        help="enable debug output and stack traces",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    # -- run ---------------------------------------------------------------
    run_p = sub.add_parser("run", help="execute a generation request")
    run_p.add_argument("--prompt", "-p", required=True, help="generation prompt")
    run_p.add_argument("--model", "-m", default=None, help="model identifier")
    run_p.add_argument("--provider", default=None, help="provider name")
    run_p.add_argument("--stream", "-s", action="store_true", help="enable streaming output")
    run_p.add_argument("--temperature", type=float, default=0.7, help="generation temperature")
    run_p.add_argument("--max-tokens", type=int, default=1024, help="maximum tokens")
    run_p.add_argument("--system", default=None, help="system prompt")
    run_p.add_argument("--json", action="store_true", help="request JSON mode")

    # -- health ------------------------------------------------------------
    sub.add_parser("health", help="check system health")

    # -- models ------------------------------------------------------------
    sub.add_parser("models", help="list registered models")

    # -- providers ---------------------------------------------------------
    sub.add_parser("providers", help="list configured providers")

    # -- config ------------------------------------------------------------
    sub.add_parser("config", help="show sanitized configuration")

    # -- version -----------------------------------------------------------
    sub.add_parser("version", help="show version information")

    # -- help --------------------------------------------------------------
    help_p = sub.add_parser("help", help="show this help message")
    help_p.add_argument("topic", nargs="?", default=None, help="command to get help for")

    # -- pipeline ----------------------------------------------------------
    pipe_p = sub.add_parser("pipeline", help="run the full video production pipeline")
    pipe_p.add_argument("prompt", help="video topic or prompt")
    pipe_p.add_argument("--workspace", "-w", default=None, help="workspace directory")
    pipe_p.add_argument("--ffmpeg", default="ffmpeg", help="path to FFmpeg")
    pipe_p.add_argument("--model", default=None, help="AI model for text generation")
    pipe_p.add_argument("--pexels-key", default=None, help="Pexels API key")
    pipe_p.add_argument("--unsplash-key", default=None, help="Unsplash API key")
    pipe_p.add_argument("--tts-voice", default="en-US-JennyNeural", help="TTS voice")
    pipe_p.add_argument("--dry-run", action="store_true", help="validate without execution")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = create_parser()
    args = parser.parse_args(argv)

    if args.command == "help":
        if args.topic:
            sub_parser = _find_subparser(parser, args.topic)
            if sub_parser:
                sub_parser.print_help()
            else:
                print(f"Unknown command: {args.topic}", file=sys.stderr)
                return 1
        else:
            parser.print_help()
        return 0

    try:
        return asyncio.run(_run_command(args, parser))
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except Exception as exc:
        _handle_error(exc, args.debug)
        return 1


def _find_subparser(
    parser: argparse.ArgumentParser, name: str,
) -> argparse.ArgumentParser | None:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices.get(name)  # type: ignore[union-attr]
    return None


async def _run_command(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
) -> int:
    config = OrchestratorConfig.from_env()
    if args.debug:
        config = OrchestratorConfig(
            version=config.version,
            debug=True,
            data_dir=config.data_dir,
            log_level="DEBUG",
            providers=config.providers,
        )

    app = Application(config=config)
    try:
        await app.initialize()

        if args.command == "run":
            return await _cmd_run(app, args)
        elif args.command == "pipeline":
            return _cmd_pipeline(args)
        elif args.command == "health":
            return await _cmd_health(app)
        elif args.command == "models":
            return _cmd_models(app)
        elif args.command == "providers":
            return await _cmd_providers(app)
        elif args.command == "config":
            return _cmd_config(app)
        elif args.command == "version":
            return _cmd_version(app)
        else:
            parser.print_help()
            return 0
    finally:
        await app.shutdown()


def _cmd_pipeline(args: argparse.Namespace) -> int:
    from app.main import run_pipeline
    run_pipeline(
        prompt=args.prompt,
        workspace_dir=args.workspace,
        ffmpeg_path=args.ffmpeg or "ffmpeg",
        model=args.model,
        pexels_key=args.pexels_key,
        unsplash_key=args.unsplash_key,
        tts_voice=args.tts_voice or "en-US-JennyNeural",
    )
    return 0


async def _cmd_run(app: Application, args: argparse.Namespace) -> int:
    result = await app.run(
        prompt=args.prompt,
        model=args.model,
        provider=args.provider,
        system=args.system,
        temperature=args.temperature,
        max_tokens=args.max_tokens,
        stream=args.stream,
        json_mode=args.json,
    )

    if isinstance(result, AsyncIterator):
        async for chunk in result:
            if chunk.done:
                break
            print(chunk.content, end="", flush=True)
        print()
    else:
        content = result.content
        if args.json:
            try:
                import json as _json
                parsed = _json.loads(content)
                print(_json.dumps(parsed, indent=2))
            except Exception:
                print(content)
        else:
            print(content)

    return 0


async def _cmd_health(app: Application) -> int:
    results = await app.health()
    all_healthy = results.get("healthy", False)
    print(f"Health: {'PASS' if all_healthy else 'FAIL'}")
    print()

    print("Configuration:")
    print(f"  status: {results.get('config', {}).get('status', 'unknown')}")
    print()

    print("Registry:")
    print(f"  models: {results.get('registry', {}).get('model_count', 0)}")
    print()

    print("Providers:")
    for pname, pdata in results.get("providers", {}).items():
        status = "ok" if pdata.get("healthy") else "FAIL"
        latency = pdata.get("latency_ms")
        latency_str = f"{latency:.0f}ms" if latency is not None else "N/A"
        print(f"  {pname}: {status} ({latency_str})")

    print()
    print(f"Memory: {results.get('memory', {}).get('status', 'unknown')}")
    print(f"Telemetry: {results.get('telemetry', {}).get('status', 'unknown')}")
    return 0 if all_healthy else 1


def _cmd_models(app: Application) -> int:
    models = app.registry.all()
    if not models:
        print("No models registered.")
        return 0
    print(f"{'Model':<24} {'Provider':<12} {'Ctx':<8} {'Src':<4} {'Capabilities':<30} {'Cost (in/out)':<22}")
    print("-" * 100)
    for m in sorted(models, key=lambda x: (x.provider, x.id)):
        caps = ", ".join(m.capabilities)
        cost = f"${m.cost_per_1k_input:.5f} / ${m.cost_per_1k_output:.5f}"
        src = "R" if m.remote else "L"
        ctx = f"{m.context:,}"
        print(f"{m.id:<24} {m.provider:<12} {ctx:<8} {src:<4} {caps:<30} {cost:<22}")
    return 0


async def _cmd_providers(app: Application) -> int:
    providers = app.registry.providers()
    if not providers:
        print("No providers configured.")
        return 0
    print(f"{'Provider':<16} {'Status':<12} {'Latency':<12}")
    print("-" * 40)
    for pname in providers:
        try:
            provider = app.factory.create(pname)
            hc = await provider.health_check()
            status = "ok" if hc.healthy else "FAIL"
            latency = f"{hc.latency_ms:.0f}ms" if hc.latency_ms is not None else "N/A"
        except Exception as exc:
            status = "FAIL"
            latency = "N/A"
        print(f"{pname:<16} {status:<12} {latency:<12}")
    return 0


def _cmd_config(app: Application) -> int:
    sanitized = app.config.sanitize()
    print(f"Version: {sanitized.version}")
    print(f"Debug: {sanitized.debug}")
    print(f"Data dir: {sanitized.data_dir}")
    print(f"Log level: {sanitized.log_level}")
    print(f"Default provider: {sanitized.providers.default_provider}")
    print()
    print("Providers:")
    for name, pconf in sanitized.providers.providers.items():
        print(f"  {name}:")
        print(f"    api_key: {pconf.api_key or 'not set'}")
        print(f"    base_url: {pconf.base_url or 'default'}")
        print(f"    default_model: {pconf.default_model}")
        print(f"    timeout: {pconf.timeout}s")
        print(f"    max_retries: {pconf.max_retries}")
    return 0


def _cmd_version(app: Application) -> int:
    print(f"Application: {app.config.version}")
    print(f"Python: {platform.python_version()}")
    print(f"Platform: {platform.platform()}")
    print(f"Providers: {', '.join(app.registry.providers())}")
    models = app.registry.all()
    print(f"Models: {len(models)} registered")
    return 0


def _handle_error(exc: Exception, debug: bool) -> None:
    if debug:
        traceback.print_exc()
    else:
        msg = str(exc) or exc.__class__.__name__
        print(f"Error: {msg}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
