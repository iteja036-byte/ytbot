from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping

from app.providers.config import GlobalConfig, ProviderConfig


def _read_env(env: Mapping[str, str] | None = None) -> Mapping[str, str]:
    """Return the process environment unless an explicit mapping is given.

    The default ``None`` value is what every caller in production uses;
    tests pass a stub mapping so they can exercise env-driven code
    without mutating the real process environment.
    """
    return os.environ if env is None else env


def _build_default_global_config(env: Mapping[str, str] | None = None) -> GlobalConfig:
    """Construct the default :class:`GlobalConfig` honouring env vars.

    Centralising the env reads here means :meth:`OrchestratorConfig`,
    :meth:`OrchestratorConfig.from_env`, and any future factory produce
    identical results for the same environment.
    """
    src = _read_env(env)
    return GlobalConfig(
        default_provider="openai",
        providers={
            "openai": ProviderConfig(
                api_key=src.get("OPENAI_API_KEY"),
                default_model=src.get("OPENAI_DEFAULT_MODEL", "gpt-4o-mini"),
            ),
            "ollama": ProviderConfig(
                base_url=src.get("OLLAMA_BASE_URL", "http://localhost:11434"),
                default_model=src.get("OLLAMA_DEFAULT_MODEL", "minimax-m3:cloud"),
            ),
        },
    )


@dataclass(frozen=True, slots=True)
class OrchestratorConfig:
    version: str = "0.1.0"
    debug: bool = False
    data_dir: str = field(
        default_factory=lambda: os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "..", "data",
        ),
    )
    log_level: str = "INFO"
    db_path: str = "jobs.db"
    event_log_path: str = "events.log"
    worker_concurrency: int = 1
    providers: GlobalConfig = field(default_factory=_build_default_global_config)

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
    ) -> OrchestratorConfig:
        """Build an :class:`OrchestratorConfig` from the process environment.

        Parameters
        ----------
        env
            Optional explicit environment mapping. When ``None`` (the
            default) the real :data:`os.environ` is consulted. Tests
            pass a stub mapping to override env vars without leaking
            state.
        """
        src = _read_env(env)
        return cls(
            debug=src.get("ORCHESTRATOR_DEBUG", "").lower() in ("1", "true", "yes"),
            log_level=src.get("ORCHESTRATOR_LOG_LEVEL", "INFO"),
            providers=_build_default_global_config(src),
        )

    def sanitize(self) -> OrchestratorConfig:
        sanitized_providers: dict[str, ProviderConfig] = {}
        for name, pconf in self.providers.providers.items():
            sanitized_providers[name] = ProviderConfig(
                api_key=self._mask(pconf.api_key, 0) if pconf.api_key else None,
                base_url=pconf.base_url,
                default_model=pconf.default_model,
                timeout=pconf.timeout,
                max_retries=pconf.max_retries,
            )
        return OrchestratorConfig(
            version=self.version,
            debug=self.debug,
            data_dir=self.data_dir,
            log_level=self.log_level,
            providers=GlobalConfig(
                default_provider=self.providers.default_provider,
                providers=sanitized_providers,
            ),
        )

    @staticmethod
    def _mask(value: str, visible: int = 4) -> str:
        if len(value) <= visible:
            return value
        return value[:visible] + "*" * (len(value) - visible)
