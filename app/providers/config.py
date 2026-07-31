from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    api_key: str | None = None
    base_url: str | None = None
    default_model: str = "gpt-4o-mini"
    timeout: float = 60.0
    max_retries: int = 3


@dataclass(frozen=True, slots=True)
class VideoProviderConfig:
    api_key: str | None = None
    base_url: str | None = None
    timeout_seconds: float = 300.0
    poll_interval_seconds: float = 5.0
    max_retries: int = 3
    default_model: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class GlobalConfig:
    default_provider: str = "openai"
    providers: dict[str, ProviderConfig] = field(default_factory=dict)
    video_default_provider: str = "wan"
    video_providers: dict[str, VideoProviderConfig] = field(default_factory=dict)
