from __future__ import annotations

from app.providers.config import GlobalConfig, ProviderConfig, VideoProviderConfig
from app.providers.interfaces import ProviderInterface, VideoProviderInterface


class ProviderFactory:
    """Dual-registry factory for text and video providers.

    Text and video registries are completely independent so that
    text providers never accidentally satisfy video orchestration
    methods and vice versa.
    """

    def __init__(
        self,
        config: GlobalConfig,
        *,
        allow_test_providers: bool = False,
    ) -> None:
        self._config = config
        self._allow_test_providers = allow_test_providers

        # ── Text provider registry (existing) ──────────────────────────
        self._cache: dict[str, ProviderInterface] = {}
        self._registry: dict[str, type[ProviderInterface]] = {}

        # ── Video provider registry (sibling) ──────────────────────────
        self._video_cache: dict[str, VideoProviderInterface] = {}
        self._video_registry: dict[str, type[VideoProviderInterface]] = {}

        self._register_defaults()

    # ── Text provider methods (unchanged contract) ─────────────────────

    def register(self, name: str, provider_cls: type[ProviderInterface]) -> None:
        self._registry[name] = provider_cls

    def create(self, name: str | None = None) -> ProviderInterface:
        resolved = name or self._config.default_provider
        cached = self._cache.get(resolved)
        if cached is not None:
            return cached
        provider = self._build(resolved)
        self._cache[resolved] = provider
        return provider

    def clear_cache(self) -> None:
        self._cache.clear()

    def _register_defaults(self) -> None:
        from app.providers.openai_provider import OpenAIProvider
        from app.providers.ollama_provider import OllamaProvider
        self._registry["openai"] = OpenAIProvider
        self._registry["ollama"] = OllamaProvider

        from app.providers.remote.provider import RemoteVideoGenerationProvider
        from app.providers.wan_comfyui_provider import WanComfyUIProvider
        self._video_registry["wan"] = WanComfyUIProvider
        self._video_registry["remote"] = RemoteVideoGenerationProvider

        # Stub provider exists ONLY for tests; it produces testsrc2
        # placeholder videos that would silently substitute for real
        # generation in production if exposed. Test code must opt-in
        # explicitly via ``allow_test_providers=True``.
        if self._allow_test_providers:
            from app.providers.stub_video_provider import StubVideoProvider
            self._video_registry["stub"] = StubVideoProvider

    def _build(self, name: str) -> ProviderInterface:
        pconf = self._config.providers.get(name) or ProviderConfig()
        provider_cls = self._registry.get(name)
        if provider_cls is None:
            msg = f"Unknown provider: {name!r}"
            raise ValueError(msg)
        return provider_cls(config=pconf)

    # ── Video provider methods (sibling registry) ──────────────────────

    def register_video(
        self,
        name: str,
        provider_cls: type[VideoProviderInterface],
    ) -> None:
        """Register a video provider class under a logical name."""
        self._video_registry[name] = provider_cls

    def create_video(
        self,
        name: str | None = None,
    ) -> VideoProviderInterface:
        """Return a cached or newly-built VideoProviderInterface instance.

        Parameters
        ----------
        name
            Logical provider name. Falls back to
            ``config.video_default_provider`` when ``None``.

        Returns
        -------
        VideoProviderInterface
            A concrete video provider implementation.

        Raises
        ------
        ValueError
            Unknown provider name.
        """
        resolved = name or self._config.video_default_provider
        cached = self._video_cache.get(resolved)
        if cached is not None:
            return cached
        provider = self._build_video(resolved)
        self._video_cache[resolved] = provider
        return provider

    def get_video_capabilities(
        self,
        name: str | None = None,
    ) -> VideoProviderCapabilities:
        """Return provider capabilities without holding a long-lived ref.

        Parameters
        ----------
        name
            Logical provider name. Falls back to
            ``config.video_default_provider`` when ``None``.

        Returns
        -------
        VideoProviderCapabilities
            Static capability schema from the provider.
        """
        from app.providers.models import VideoProviderCapabilities
        provider = self.create_video(name)
        return provider.get_capabilities()

    def clear_video_cache(self) -> None:
        """Drop all cached video provider instances."""
        self._video_cache.clear()

    def _build_video(self, name: str) -> VideoProviderInterface:
        vconf = self._config.video_providers.get(name) or VideoProviderConfig()
        provider_cls = self._video_registry.get(name)
        if provider_cls is None:
            msg = f"Unknown video provider: {name!r}"
            raise ValueError(msg)
        return provider_cls(config=vconf)
