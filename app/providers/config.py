from __future__ import annotations

import os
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
    video_default_provider: str = field(
        default_factory=lambda: os.getenv(
            "VIDEO_PROVIDER", os.getenv("YTBOT_VIDEO_PROVIDER", "wan")
        )
    )
    video_providers: dict[str, VideoProviderConfig] = field(default_factory=dict)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def build_global_config(
    *,
    read_env: bool = True,
) -> GlobalConfig:
    """Build a :class:`GlobalConfig` from environment variables.

    Supports the remote-execution surface:

    ======================  ==================================================
    Variable                Meaning
    ======================  ==================================================
    ``VIDEO_PROVIDER``      Active video provider name (``wan``, ``stub``,
                            ``remote``).  ``YTBOT_VIDEO_PROVIDER`` is the
                            legacy alias.
    ``REMOTE_PROVIDER``     Backend behind ``remote``: ``comfyui``,
                            ``runpod``, ``vast``, ``modal``, ``generic``.
    ``REMOTE_BASE_URL``     Backend HTTP base URL.
    ``REMOTE_API_KEY``      Auth credential (e.g. RunPod API key).
    ``REMOTE_AUTH_HEADER``  HTTP header carrying the key (default
                            ``Authorization``).
    ``REMOTE_AUTH_SCHEME``  Scheme prefix, default ``Bearer``.
    ``MODEL``               Default model / checkpoint name.
    ``WORKFLOW``            Path to a JSON workflow template.
    ``TIMEOUT``             Per-request timeout in seconds (default 300).
    ``MAX_RETRIES``         Submission retry count (default 3).
    ======================  ==================================================

    ``REMOTE_*`` variants of ``MODEL``/``WORKFLOW``/``TIMEOUT``/``MAX_RETRIES``
    take precedence when both are set.
    """
    if not read_env:
        return GlobalConfig()

    extra: dict[str, Any] = {}
    remote_provider = os.getenv("REMOTE_PROVIDER", "").strip()
    if remote_provider:
        extra["backend"] = remote_provider
    for remote_name, plain_name in (
        ("REMOTE_MODEL", "MODEL"),
        ("REMOTE_WORKFLOW", "WORKFLOW"),
        ("REMOTE_AUTH_HEADER", None),
        ("REMOTE_AUTH_SCHEME", None),
    ):
        value = os.getenv(remote_name, "").strip() or (
            os.getenv(plain_name, "").strip() if plain_name else ""
        )
        if value:
            extra[remote_name.removeprefix("REMOTE_").lower()] = value

    base_url = os.getenv("REMOTE_BASE_URL", "").strip()
    api_key = os.getenv("REMOTE_API_KEY", "").strip() or None
    timeout = _env_float(
        os.getenv("REMOTE_TIMEOUT", "").strip() or os.getenv("TIMEOUT", "").strip(),
        300.0,
    )
    max_retries = _env_int(
        os.getenv("REMOTE_MAX_RETRIES", "").strip() or os.getenv("MAX_RETRIES", "").strip(),
        3,
    )
    model = str(extra.get("model") or "")
    workflow = str(extra.get("workflow") or "")
    if workflow:
        extra["workflow"] = workflow
    if model:
        extra["model"] = model

    video_providers: dict[str, VideoProviderConfig] = {}
    if base_url or api_key or remote_provider:
        video_providers["remote"] = VideoProviderConfig(
            api_key=api_key,
            base_url=base_url or None,
            timeout_seconds=timeout,
            max_retries=max_retries,
            default_model=model,
            extra=extra,
        )

    return GlobalConfig(video_providers=video_providers)
