from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """Static metadata about a registered model.

    Attributes
    ----------
    id
        Canonical model identifier (e.g. ``"gpt-4o-mini"``).
    provider
        Name of the provider that serves this model (e.g. ``"openai"``,
        ``"ollama"``).
    context
        Maximum context window in tokens. Defaults to ``4096``.
    capabilities
        Tuple of capability tags, e.g. ``("text", "json", "vision")``.
        Defaults to ``("text",)``.
    cost_per_1k_input
        USD cost per 1,000 input tokens. Defaults to ``0.0``.
    cost_per_1k_output
        USD cost per 1,000 output tokens. Defaults to ``0.0``.
    remote
        ``True`` when the model is served from a remote backend
        proxied through the configured provider (e.g. an Ollama
        ``:cloud`` tag) rather than running locally on the host.
        Defaults to ``False``. Callers can use this to surface
        accurate cost/privacy metadata to end users.
    """

    id: str
    provider: str
    context: int = 4096
    capabilities: tuple[str, ...] = ("text",)
    cost_per_1k_input: float = 0.0
    cost_per_1k_output: float = 0.0
    remote: bool = False


_MODELS: dict[str, ModelInfo] = {
    "gpt-4o-mini": ModelInfo(
        id="gpt-4o-mini",
        provider="openai",
        context=128_000,
        capabilities=("text", "json", "vision"),
        cost_per_1k_input=0.00015,
        cost_per_1k_output=0.0006,
        remote=False,
    ),
    "gpt-4o": ModelInfo(
        id="gpt-4o",
        provider="openai",
        context=128_000,
        capabilities=("text", "json", "vision"),
        cost_per_1k_input=0.0025,
        cost_per_1k_output=0.01,
        remote=False,
    ),
    "llama3.2": ModelInfo(
        id="llama3.2",
        provider="ollama",
        context=128_000,
        capabilities=("text", "json"),
        cost_per_1k_input=0.0,
        cost_per_1k_output=0.0,
        remote=False,
    ),
    "minimax-m3:cloud": ModelInfo(
        id="minimax-m3:cloud",
        provider="ollama",
        context=524_288,
        capabilities=("text", "json", "tools", "thinking", "vision"),
        cost_per_1k_input=0.0,
        cost_per_1k_output=0.0,
        remote=True,
    ),
    "llama3.1": ModelInfo(
        id="llama3.1",
        provider="ollama",
        context=128_000,
        capabilities=("text",),
        cost_per_1k_input=0.0,
        cost_per_1k_output=0.0,
        remote=False,
    ),
    "nemotron-3-super:cloud": ModelInfo(
        id="nemotron-3-super:cloud",
        provider="ollama",
        context=262_144,
        capabilities=("text", "tools", "thinking"),
        cost_per_1k_input=0.0,
        cost_per_1k_output=0.0,
        remote=True,
    ),
}


@dataclass(frozen=True, slots=True)
class ModelRegistry:
    models: dict[str, ModelInfo] = field(default_factory=lambda: dict(_MODELS))

    def get(self, model_id: str) -> ModelInfo | None:
        return self.models.get(model_id)

    def all(self) -> tuple[ModelInfo, ...]:
        return tuple(self.models.values())

    def by_provider(self, provider: str) -> tuple[ModelInfo, ...]:
        return tuple(m for m in self.models.values() if m.provider == provider)

    def providers(self) -> tuple[str, ...]:
        return tuple(sorted({m.provider for m in self.models.values()}))

    def remotes(self) -> tuple[ModelInfo, ...]:
        """Return all models whose ``remote`` flag is ``True``."""
        return tuple(m for m in self.models.values() if m.remote)

    def locals(self) -> tuple[ModelInfo, ...]:
        """Return all models whose ``remote`` flag is ``False``."""
        return tuple(m for m in self.models.values() if not m.remote)

    def register(self, info: ModelInfo) -> ModelRegistry:
        new = dict(self.models)
        new[info.id] = info
        return ModelRegistry(models=new)
