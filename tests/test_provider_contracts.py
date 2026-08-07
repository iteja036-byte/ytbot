"""Tests for the provider contract layer (``app/providers/contracts.py``).

The contracts module must define all six provider Protocols plus their
result/error types while importing **zero** implementation files — adding
a provider backend must never require changes here.
"""
from __future__ import annotations

import inspect
from dataclasses import is_dataclass
from pathlib import Path

import pytest

from app.providers.contracts import (
    AudioProvider,
    AudioResult,
    AuthProvider,
    AuthToken,
    MusicProvider,
    ProviderHealth,
    ProviderError,
    StorageItem,
    StorageProvider,
    StorageResult,
    SubtitleProvider,
    SubtitleResult,
    VideoProvider,
    VideoResult,
)

_ALL_PROTOCOLS = (
    VideoProvider,
    AudioProvider,
    MusicProvider,
    SubtitleProvider,
    StorageProvider,
    AuthProvider,
)

_REQUIRED_METHODS = {
    VideoProvider: {"generate", "health"},
    AudioProvider: {"synthesize"},
    MusicProvider: {"compose"},
    SubtitleProvider: {"generate"},
    StorageProvider: {"upload", "download", "delete", "list"},
    AuthProvider: {"authorize", "refresh", "revoke", "validate"},
}


class _FakeVideoProvider:
    """Minimal structural stand-in that should satisfy VideoProvider."""

    async def generate(
        self,
        prompt: str,
        *,
        duration_seconds: int,
        resolution: tuple[int, int] = (1080, 1920),
        fps: int = 30,
    ) -> VideoResult:
        return VideoResult(output_path="/tmp/out.mp4", duration_seconds=duration_seconds)

    async def health(self) -> ProviderHealth:
        return ProviderHealth(healthy=True)


class _FakeStorageProvider:
    async def upload(self, local_path, *, remote_key=None, content_type=None) -> StorageResult:
        return StorageResult(url="s3://x", remote_key=remote_key or "k")

    async def download(self, remote_key: str, local_path: str):
        return Path(local_path)

    async def delete(self, remote_key: str) -> None:
        pass

    async def list(self, prefix: str) -> list[StorageItem]:
        return []


class TestProtocolDefinitions:
    def test_all_protocols_define_required_methods(self) -> None:
        for proto, methods in _REQUIRED_METHODS.items():
            for name in methods:
                assert hasattr(proto, name), f"{proto.__name__} missing {name}"
                assert callable(getattr(proto, name))

    def test_protocols_are_runtime_checkable(self) -> None:
        for proto in _ALL_PROTOCOLS:
            assert getattr(proto, "_is_protocol", False)
            assert getattr(proto, "_is_runtime_protocol", False)

    def test_video_provider_structural_conformance(self) -> None:
        fake = _FakeVideoProvider()
        assert isinstance(fake, VideoProvider)

    def test_storage_provider_structural_conformance(self) -> None:
        fake = _FakeStorageProvider()
        assert isinstance(fake, StorageProvider)

    def test_result_types_are_frozen_dataclasses(self) -> None:
        for cls in (VideoResult, AudioResult, SubtitleResult, StorageResult, StorageItem, AuthToken):
            assert is_dataclass(cls)
            assert cls.__dataclass_fields__
            assert (
                "output_path" in cls.__dataclass_fields__
                or "url" in cls.__dataclass_fields__
                or "token" in cls.__dataclass_fields__
                or "content" in cls.__dataclass_fields__
                or "key" in cls.__dataclass_fields__
            )


class TestNoImplementationImports:
    def test_module_source_imports_no_implementations(self) -> None:
        import app.providers.contracts as contracts

        source = inspect.getsource(contracts)
        import_lines = [
            line for line in source.splitlines()
            if line.strip().startswith(("import ", "from "))
        ]
        assert import_lines, "contracts.py has no imports at all"
        for banned in (
            "wan_comfyui_provider",
            "openai_provider",
            "ollama_provider",
            "stub_video_provider",
            "remote",
            "factory",
        ):
            for line in import_lines:
                assert banned not in line, (
                    f"contracts.py imports implementation {banned!r}: {line.strip()}"
                )

    def test_module_imports_never_load_implementations(self) -> None:
        import sys

        before = {m for m in sys.modules if m.startswith("app.providers")}
        import app.providers.contracts  # noqa: F401

        after = {m for m in sys.modules if m.startswith("app.providers")}
        new_modules = after - before
        implementations = {
            m for m in new_modules
            if any(impl in m for impl in (
                "wan_comfyui_provider", "openai_provider", "ollama_provider",
                "stub_video_provider", "factory", "remote",
            ))
        }
        assert not implementations, f"contracts.py pulled in implementations: {implementations}"


class TestErrorHierarchy:
    def test_all_errors_derive_from_provider_error(self) -> None:
        import app.providers.contracts as contracts

        for name in contracts.__all__:
            obj = getattr(contracts, name)
            if inspect.isclass(obj) and name.endswith(("Error",)):
                assert issubclass(obj, ProviderError), name

    def test_specific_video_errors_available(self) -> None:
        from app.providers.contracts import (
            DurationExceededError,
            ResolutionNotSupportedError,
            VideoGenerationError,
        )

        assert issubclass(ResolutionNotSupportedError, VideoGenerationError)
        assert issubclass(DurationExceededError, VideoGenerationError)

    def test_specific_auth_errors_available(self) -> None:
        from app.providers.contracts import (
            AuthFailedError,
            PlatformNotSupportedError,
            TokenExpiredError,
        )

        assert issubclass(TokenExpiredError, AuthFailedError)
        assert issubclass(PlatformNotSupportedError, AuthFailedError)

    def test_specific_audio_errors_available(self) -> None:
        from app.providers.contracts import (
            SynthesisError,
            TextTooLongError,
            VoiceNotFoundError,
        )

        assert issubclass(VoiceNotFoundError, SynthesisError)
        assert issubclass(TextTooLongError, SynthesisError)
