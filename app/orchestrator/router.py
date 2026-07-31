from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from app.providers.models import GenerationRequest, Message


# ---------------------------------------------------------------------------
# Minimal structural type so this module does not depend on
# ``app.providers.config`` directly. Any object that exposes a
# ``default_provider: str`` and a ``providers: dict[str, ProviderConfigLike]``
# satisfies this protocol. ``app.providers.config.GlobalConfig`` is the
# canonical implementer; tests may pass a stub.
# ---------------------------------------------------------------------------


class _ProviderConfigLike(Protocol):
    default_model: str


class _GlobalConfigLike(Protocol):
    default_provider: str
    providers: dict[str, _ProviderConfigLike]


@dataclass(frozen=True, slots=True)
class Route:
    provider: str
    model: str

    def __str__(self) -> str:
        return f"{self.provider}/{self.model}"


@dataclass(frozen=True, slots=True)
class RoutedRequest:
    route: Route
    request: GenerationRequest
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RouterError(Exception):
    message: str
    route: Route | None = None


# Module-level fallback constants, used only when the router is
# constructed without a ``GlobalConfig``. This preserves the original
# behaviour for the bare ``RequestRouter()`` zero-argument path so the
# legacy ``test_resolve_basic`` expectation still holds.
_LEGACY_DEFAULT_PROVIDER: str = "openai"
_LEGACY_DEFAULT_MODEL: str = "gpt-4o-mini"


class RequestRouter:
    """Resolve a generation request to a concrete (provider, model) route.

    Resolution rules
    ----------------
    1. If the caller supplies an explicit ``model``, that model is used
       verbatim — irrespective of provider.
    2. If the caller supplies a ``provider`` but no ``model``, the
       router looks up that provider's ``default_model`` from the
       injected ``GlobalConfig``. This is the corrected behaviour.
    3. If neither ``provider`` nor ``model`` is supplied, the router
       falls back to the global default provider/model from the
       ``GlobalConfig`` if available, otherwise to the legacy
       ``openai`` / ``gpt-4o-mini`` constants.

    The router is intentionally decoupled from
    :class:`app.providers.config.GlobalConfig` via a structural
    protocol — this keeps it testable in isolation.
    """

    def __init__(self, config: _GlobalConfigLike | None = None) -> None:
        self._config = config

    def resolve(
        self,
        prompt: str,
        *,
        model: str | None = None,
        provider: str | None = None,
        system: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        top_p: float = 1.0,
        stop: list[str] | None = None,
        json_mode: bool = False,
    ) -> RoutedRequest:
        messages: list[Message] = []
        if system:
            messages.append(Message(role="system", content=system))
        messages.append(Message(role="user", content=prompt))

        resolved_provider, resolved_model = self._resolve_route(
            model=model,
            provider=provider,
        )

        gen_request = GenerationRequest(
            messages=tuple(messages),
            model=resolved_model,
            temperature=temperature,
            max_tokens=max_tokens,
            top_p=top_p,
            stop=tuple(stop) if stop else None,
        )

        route = Route(provider=resolved_provider, model=resolved_model)
        return RoutedRequest(
            route=route,
            request=gen_request,
            metadata={"json_mode": json_mode},
        )

    # -- internal ---------------------------------------------------------

    def _resolve_route(
        self,
        *,
        model: str | None,
        provider: str | None,
    ) -> tuple[str, str]:
        """Compute ``(provider, model)`` from caller input and config."""
        # Rule 1: explicit model wins.
        if model is not None:
            resolved_provider = (
                provider
                or self._config_default_provider()
                or _LEGACY_DEFAULT_PROVIDER
            )
            return resolved_provider, model

        # Rule 2: provider given, no model — consult the provider's
        # configured default_model.
        if provider is not None:
            default_model = self._provider_default_model(provider)
            if default_model is not None:
                return provider, default_model
            # Provider has no entry in the config — fall back to legacy
            # behaviour (openai default model) so we never silently drop
            # the caller's provider hint.
            return provider, _LEGACY_DEFAULT_MODEL

        # Rule 3: nothing supplied — use the global default provider and
        # its default model, with legacy fallback.
        if self._config is not None:
            default_provider = self._config.default_provider
            default_model = self._provider_default_model(default_provider)
            if default_model is not None:
                return default_provider, default_model
            return default_provider, _LEGACY_DEFAULT_MODEL

        return _LEGACY_DEFAULT_PROVIDER, _LEGACY_DEFAULT_MODEL

    def _config_default_provider(self) -> str | None:
        if self._config is None:
            return None
        return self._config.default_provider

    def _provider_default_model(self, provider: str) -> str | None:
        if self._config is None:
            return None
        pconf = self._config.providers.get(provider)
        if pconf is None:
            return None
        return pconf.default_model
