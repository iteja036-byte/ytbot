from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class RemoteBackendConfig:
    """Resolved configuration for a remote video-generation backend.

    Parsed from :class:`VideoProviderConfig` (which in turn is populated
    from ``REMOTE_*`` / ``MODEL`` / ``WORKFLOW`` / ``TIMEOUT`` /
    ``MAX_RETRIES`` environment variables).
    """

    backend: str = "comfyui"
    base_url: str = ""
    api_key: str | None = None
    auth_header: str = "Authorization"
    auth_scheme: str = "Bearer"
    model: str = ""
    workflow: str = ""
    timeout_seconds: float = 300.0
    connect_timeout: float = 10.0
    max_retries: int = 3
    poll_interval_seconds: float = 5.0
    max_job_timeout_seconds: float = 1800.0
    webhook_url: str | None = None
    capabilities: dict[str, Any] = field(default_factory=dict)
    capabilities_url: str | None = None
    upload_url: str | None = None
    websocket_url: str | None = None
    ws_enabled: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_provider_config(cls, config: Any) -> RemoteBackendConfig:
        """Parse a :class:`VideoProviderConfig` into a backend config."""
        if config is None:
            return cls()

        base_url = (getattr(config, "base_url", None) or "").rstrip("/")
        extra = dict(getattr(config, "extra", None) or {})

        backend = str(extra.get("backend") or "comfyui").lower()
        api_key = getattr(config, "api_key", None) or extra.get("api_key")
        model = str(
            extra.get("model")
            or getattr(config, "default_model", None)
            or ""
        )
        workflow = str(extra.get("workflow") or "")
        timeout = float(extra.get("timeout", getattr(config, "timeout_seconds", 300.0)))
        max_retries = int(extra.get("max_retries", getattr(config, "max_retries", 3)))
        poll_interval = float(extra.get("poll_interval", getattr(config, "poll_interval_seconds", 5.0)))
        webhook_url = extra.get("webhook_url")
        capabilities = dict(extra.get("capabilities") or {})
        capabilities_url = extra.get("capabilities_url")
        upload_url = extra.get("upload_url")
        websocket_url = extra.get("websocket_url")

        return cls(
            backend=backend,
            base_url=base_url,
            api_key=api_key if isinstance(api_key, str) and api_key else None,
            auth_header=str(extra.get("auth_header") or "Authorization"),
            auth_scheme=str(extra.get("auth_scheme") or "Bearer"),
            model=model,
            workflow=workflow,
            timeout_seconds=timeout,
            max_retries=max_retries,
            poll_interval_seconds=poll_interval,
            max_job_timeout_seconds=float(
                extra.get("max_job_timeout", 1800.0)
            ),
            webhook_url=webhook_url,
            capabilities=capabilities,
            capabilities_url=capabilities_url,
            upload_url=upload_url,
            websocket_url=websocket_url,
            ws_enabled=bool(extra.get("ws_enabled", True)),
            extra=extra,
        )

    @property
    def auth_headers(self) -> dict[str, str]:
        if not self.api_key:
            return {}
        scheme = self.auth_scheme
        if scheme:
            return {self.auth_header: f"{scheme} {self.api_key}"}
        return {self.auth_header: self.api_key}
