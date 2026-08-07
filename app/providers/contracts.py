"""Provider contracts — the stable interfaces every media provider must
implement.

This module defines *only* contracts: ``Protocol`` definitions, result
dataclasses, and error types. It imports **zero** implementation files,
so adding a new provider (RunwayML, RunPod, Vast.ai, Modal, ...) never
touches calling code — implement the Protocol, register it in a factory,
and the pipeline works unchanged.

Companion rules (see ``ARCHITECTURE_MIGRATION_PLAN.md`` §5):
- Every ``Protocol`` lives here and imports no concrete implementation.
- ``ProviderFactory`` instantiates providers from configuration only.
- Errors are typed per provider family so callers can distinguish
  retryable infrastructure failures from validation mistakes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from app.providers.exceptions import (
    AuthenticationError,
    ConnectionError,
    InvalidRequestError,
    ProviderError,
    RateLimitError,
    TimeoutError,
)

__all__ = [
    # Results
    "ProviderHealth",
    "VideoResult",
    "AudioResult",
    "SubtitleResult",
    "StorageResult",
    "StorageItem",
    "AuthToken",
    # Protocols
    "VideoProvider",
    "AudioProvider",
    "MusicProvider",
    "SubtitleProvider",
    "StorageProvider",
    "AuthProvider",
    # Re-exported shared errors
    "AuthenticationError",
    "TimeoutError",
    "RateLimitError",
    "ConnectionError",
    "InvalidRequestError",
    # Video errors
    "VideoGenerationError",
    "ResolutionNotSupportedError",
    "DurationExceededError",
    # Audio / music errors
    "SynthesisError",
    "VoiceNotFoundError",
    "TextTooLongError",
    "CompositionError",
    "MoodNotSupportedError",
    # Subtitle errors
    "SubtitleGenerationError",
    "UnsupportedFormatError",
    # Storage errors
    "StorageConnectionError",
    "StorageAuthError",
    "StorageNotFoundError",
    "QuotaExceededError",
    # Auth errors
    "AuthFailedError",
    "TokenExpiredError",
    "PlatformNotSupportedError",
]


# ---------------------------------------------------------------------------
# Result contracts
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ProviderHealth:
    """Readiness probe result from a media provider."""

    healthy: bool
    latency_ms: int | None = None
    message: str = ""


@dataclass(frozen=True, slots=True)
class VideoResult:
    """Output of a single text-to-video generation request."""

    output_path: str
    format: str = "mp4"
    duration_seconds: float | None = None
    file_size_bytes: int | None = None
    width: int | None = None
    height: int | None = None
    fps: int | None = None


@dataclass(frozen=True, slots=True)
class AudioResult:
    """Output of a TTS (or music) synthesis request."""

    output_path: str
    format: str = "mp3"
    duration_seconds: float | None = None
    file_size_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class SubtitleResult:
    """Generated subtitle track."""

    content: str
    format: str = "srt"
    language: str = "en"
    line_count: int = 0
    word_count: int = 0


@dataclass(frozen=True, slots=True)
class StorageResult:
    """Metadata for an uploaded object."""

    url: str
    remote_key: str
    size_bytes: int = 0


@dataclass(frozen=True, slots=True)
class StorageItem:
    """A single object discovered by ``StorageProvider.list``."""

    key: str
    size: int = 0
    modified_at: str | None = None


@dataclass(frozen=True, slots=True)
class AuthToken:
    """Opaque credential for a publishing platform."""

    token: str
    refresh_token: str = ""
    expires_at: str | None = None
    scopes: tuple[str, ...] = field(default_factory=tuple)


# ---------------------------------------------------------------------------
# Provider protocols
# ---------------------------------------------------------------------------


@runtime_checkable
class VideoProvider(Protocol):
    """Text-to-video generation backend.

    Input:  ``prompt`` plus optional duration / resolution / fps.
    Output: ``VideoResult`` pointing at a downloaded MP4.
    Errors: ``VideoGenerationError``, ``ResolutionNotSupportedError``,
            ``DurationExceededError`` (retryable infra errors surface as
            ``ProviderInfrastructureError`` from ``app.providers.exceptions``).
    """

    async def generate(
        self,
        prompt: str,
        *,
        duration_seconds: int,
        resolution: tuple[int, int] = (1080, 1920),
        fps: int = 30,
    ) -> VideoResult:
        """Generate one video clip for ``prompt``."""
        ...

    async def health(self) -> ProviderHealth:
        """Probe backend availability."""
        ...


@runtime_checkable
class AudioProvider(Protocol):
    """Text-to-speech synthesis backend."""

    async def synthesize(
        self,
        text: str,
        *,
        voice: str = "default",
        speed: float = 1.0,
        format: str = "mp3",
    ) -> AudioResult:
        """Synthesize speech for ``text`` into an audio file."""
        ...


@runtime_checkable
class MusicProvider(Protocol):
    """Background-music composition backend."""

    async def compose(
        self,
        mood: str,
        *,
        duration_seconds: int,
        genre: str | None = None,
        bpm: int | None = None,
    ) -> AudioResult:
        """Compose a background track matching ``mood``."""
        ...


@runtime_checkable
class SubtitleProvider(Protocol):
    """Transcript → subtitle-track backend."""

    async def generate(
        self,
        transcript: str,
        *,
        format: str = "srt",
        max_line_length: int = 42,
        language: str = "en",
    ) -> SubtitleResult:
        """Generate a subtitle track from ``transcript``."""
        ...


@runtime_checkable
class StorageProvider(Protocol):
    """Object-storage backend (S3, GCS, local FS, ...)."""

    async def upload(
        self,
        local_path: str,
        *,
        remote_key: str | None = None,
        content_type: str | None = None,
    ) -> StorageResult:
        """Upload a local file; return its remote metadata."""
        ...

    async def download(self, remote_key: str, local_path: str) -> Path:
        """Download ``remote_key`` to ``local_path``."""
        ...

    async def delete(self, remote_key: str) -> None:
        """Remove ``remote_key``."""
        ...

    async def list(self, prefix: str) -> list[StorageItem]:
        """List objects under ``prefix``."""
        ...


@runtime_checkable
class AuthProvider(Protocol):
    """OAuth-style authorization backend for publishing platforms."""

    async def authorize(self, platform: str) -> AuthToken:
        """Obtain a credential for ``platform``."""
        ...

    async def refresh(self, token: AuthToken) -> AuthToken:
        """Refresh an expiring credential."""
        ...

    async def revoke(self, token: AuthToken) -> None:
        """Revoke a credential."""
        ...

    async def validate(self, token: AuthToken) -> bool:
        """Return whether ``token`` is still valid."""
        ...


# ---------------------------------------------------------------------------
# Typed errors (per provider family)
# ---------------------------------------------------------------------------


class VideoGenerationError(ProviderError):
    """Unrecoverable video generation failure."""


class ResolutionNotSupportedError(VideoGenerationError):
    """The requested resolution is outside the provider's support matrix."""


class DurationExceededError(VideoGenerationError):
    """The requested clip duration exceeds the provider's maximum."""


class SynthesisError(ProviderError):
    """Unrecoverable audio synthesis failure."""


class VoiceNotFoundError(SynthesisError):
    """The requested voice is unknown to the provider."""


class TextTooLongError(SynthesisError):
    """The input text exceeds the provider's character limit."""


class CompositionError(ProviderError):
    """Unrecoverable music composition failure."""


class MoodNotSupportedError(CompositionError):
    """The requested mood is outside the provider's palette."""


class SubtitleGenerationError(ProviderError):
    """Unrecoverable subtitle generation failure."""


class UnsupportedFormatError(SubtitleGenerationError):
    """The requested output format is not supported."""


class StorageConnectionError(ProviderError):
    """The storage backend is unreachable."""


class StorageAuthError(StorageConnectionError):
    """The storage backend rejected the configured credentials."""


class StorageNotFoundError(StorageConnectionError):
    """The requested object does not exist (plan spec: FileNotFoundError)."""


class QuotaExceededError(StorageConnectionError):
    """The storage bucket is full or over quota."""


class AuthFailedError(ProviderError):
    """The platform rejected the authorization attempt."""


class TokenExpiredError(AuthFailedError):
    """The credential has expired and cannot be refreshed."""


class PlatformNotSupportedError(AuthFailedError):
    """The requested publishing platform is not supported."""
