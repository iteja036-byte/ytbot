from __future__ import annotations


class ProviderError(Exception):
    """Base exception for all provider-layer errors."""


class AuthenticationError(ProviderError):
    """The provider rejected the configured credentials."""


class TimeoutError(ProviderError):
    """The request exceeded the configured timeout."""


class RateLimitError(ProviderError):
    """The provider returned a rate-limit response."""


class ConnectionError(ProviderError):
    """A network-level connection failure occurred."""


class InvalidRequestError(ProviderError):
    """The request payload was rejected as invalid."""


class ModelUnavailableError(ProviderError):
    """The requested model is not available on the provider."""


# ── Video-generation-specific exceptions ─────────────────────────────────


class VideoProviderError(ProviderError):
    """Base exception for all video-generation provider errors."""


class ProviderGenerationError(VideoProviderError):
    """Unrecoverable generation failure.

    Mapped from: vendor 5xx, ``generation_failed`` status,
    empty or corrupt output.
    """


class ProviderRateLimitError(VideoProviderError):
    """Quota exhaustion or rate-limit hit.

    Mapped from: vendor 429, ``rate_limit_exceeded``, quota-zero responses.
    """


class ProviderInvalidRequestError(VideoProviderError):
    """Request parameters violated the provider's schema.

    Mapped from: vendor 400, dimension / duration / format
    validation errors.
    """


class ProviderContentModeratedError(VideoProviderError):
    """Provider rejected the prompt due to content policy.

    Mapped from: vendor safety filter blocks, content moderation flags.
    """


class ProviderJobTimeoutError(VideoProviderError):
    """Generation job exceeded the maximum wall-clock wait time.

    Raised by the shared polling loop, not by the provider SDK directly.
    """


class ProviderInfrastructureError(VideoProviderError):
    """The generation backend is unreachable or misconfigured.

    Raised when a remote execution endpoint (remote ComfyUI, RunPod,
    Vast.ai, Modal, etc.) cannot be contacted, authenticated, or used to
    start a job.  Distinct from a *generation* failure: this is an
    infrastructure/availability problem, so it is marked retryable and
    never falls back to a placeholder video.
    """
