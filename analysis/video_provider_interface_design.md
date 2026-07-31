# Video Generation Provider Interface — Architecture Design

## Objective

Design a strictly typed, vendor-agnostic abstract interface and centralized factory pattern for the YTBot pipeline to query and instruct any video generation engine (local open-weight runtimes and commercial cloud APIs) without creating vendor lock-in.

---

## A. Discovery Report

### Existing Provider Patterns Found

Two parallel provider abstraction systems exist in the repo — both focused on **text/LLM** generation:

| Layer | File | Focus | Base Class | Methods |
|-------|------|-------|------------|---------|
| Async text LLM | `app/providers/interfaces.py` | Text generation, embeddings, streaming | `ProviderInterface(ABC)` | `generate`, `stream`, `embeddings`, `health_check` |
| Sync multi-modal | `app/brain/ai_client.py` | Text, image gen/analysis, audio transcription | `_ProviderAdapter(ABC)` | `generate_text`, `generate_json`, `generate_image`, `analyze_image`, `transcribe_audio`, `health_check` |

**No video generation abstraction exists anywhere in the repository.** The existing `ProviderInterface` carries `GenerationRequest`/`GenerationResponse` (message sequences, token usage) — incompatible with video parameters. Extending it would violate ISP. Correct approach: **sibling `VideoProviderInterface(ABC)`** in the same `app/providers/` namespace.

---

## B. Fully Decoupled Factory & Provider Graph

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                       Pipeline Manager / Executor                            │
│  (app/pipeline/executor.py, build_reel.py, cut_clips.py)                     │
│                                                                              │
│  Receives: SceneContract (scene_id, visual_prompt, duration, …)              │
│  Returns:  output_path → SceneContract(status=COMPLETE, output_path=…)       │
└──────────────────┬──────────────────────────────────────────────────────────┘
                   │ 1. Asks Factory: provider = factory.create_video()
                   │ 2. Calls:        handle = provider.generate_scene(request)
                   │ 3. Polls:        status = provider.check_status(handle)
                   │ 4. Cancels:      provider.cancel_generation(handle)
                   ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                          VideoProviderFactory                                │
│  (app/providers/factory.py — extended with video registry)                   │
│                                                                              │
│  ┌─ Registry ────────────────────────────────────────────────────────────┐  │
│  │  "wan"     → WanVideoProvider(VideoProviderInterface)                  │  │
│  │  "runway"  → RunwayVideoProvider(VideoProviderInterface)               │  │
│  │  "pika"    → PikaVideoProvider(VideoProviderInterface)                 │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
│                                                                              │
│  Config-driven: VIDEO_PROVIDER=wan  (from GlobalConfig / env var)            │
│  Singleton cache per provider name                                           │
└──────────────────────┬──────────────────────────────────────────────────────┘
                       │ 3. Returns: VideoProviderInterface instance
                       ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    VideoProviderInterface (ABC)                               │
│  (app/providers/interfaces.py — sibling to ProviderInterface)                │
│                                                                              │
│  @abstractmethod async generate_scene(request: VideoGenerationRequest)       │
│      → VideoJobHandle                                                        │
│  @abstractmethod async check_status(handle: VideoJobHandle)                  │
│      → VideoJobStatus                                                        │
│  @abstractmethod async cancel_generation(handle: VideoJobHandle)             │
│      → None                                                                  │
│  @abstractmethod async get_capabilities()                                    │
│      → VideoProviderCapabilities                                             │
└──────────────────────┬──────────────────────────────────────────────────────┘
                       │ 4. Concrete adapter wraps vendor SDK
                       ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                   WanVideoProvider(VideoProviderInterface)                    │
│  (app/providers/wan_provider.py)                                             │
│                                                                              │
│  ┌─ Internal ──────────────────────────────────────────────────────────┐    │
│  │  - vendor HTTP calls, signing upload URLs, polling job endpoints     │    │
│  │  - try/except vendor errors → re-raise as VideoProviderError         │    │
│  │  - NO vendor SDK types cross the module boundary                     │    │
│  └──────────────────────────────────────────────────────────────────────┘    │
└──────────────────────┬──────────────────────────────────────────────────────┘
                       │ 5. Translation boundary
                       ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                   Domain Model Translation Layer                              │
│  (private: app/providers/_video_translators.py)                              │
│                                                                              │
│  Vendor response                    ──►  VideoGenerationResult                │
│  (e.g. {"id":"job_xxx",             │  scene_id: str                         │
│         "status":"completed",       │  output_path: str                      │
│         "output":{"video_url":..}}) │  duration_frames: int                  │
│                                     │  format: str                           │
│  Vendor error                       ──►  ProviderRateLimitError              │
│  (429, "rate limit")                     | ProviderGenerationError           │
│  (content block)                          | ProviderContentModeratedError    │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Domain Model Integration

```
SceneContract (domain_models.py)         VideoGenerationResult (models.py)
┌──────────────────────────────┐        ┌─────────────────────────────┐
│  scene_id: str              ─┼────┐   │  scene_id: str             │
│  visual_prompt: str        ─┼──┐ ├──►│  output_path: str          │
│  status: SceneStatus       ─┼─┐│ │   │  duration_frames: int      │
│  output_path: str | None   ◄┘│ │ │   │  format: str               │
│  prompt: str (scene_title)   │ │ │   │  metadata: dict             │
└──────────────────────────────┘ │ │   └─────────────────────────────┘
                                 │ │
VideoGenerationRequest           │ │
┌──────────────────────────────┐ │ │
│  scene_id: str              ◄─┘ │
│  prompt: str (visual)      ◄───┘
│  duration_seconds: int
│  width: int / height: int
│  fps: int
│  image_path: str | None        for image-to-video
└──────────────────────────────┘
```

**Note:** `SceneContract` currently lacks `duration_seconds`, `width`, `height` — these should be added in a future evolution. Until then, defaults are resolved from `VideoProviderCapabilities`.

---

## C. Interface Field & Capability Categorization

### 1. Abstract Lifecycle & Capability Methods

```python
# ── app/providers/interfaces.py (add this class as sibling) ─────────────────

class VideoProviderInterface(ABC):
    """Sibling to ProviderInterface — video generation only.

    All methods async. Every parameter and return type is a project
    domain model or vendor-neutral primitive. No vendor types escape.
    """

    @abstractmethod
    async def generate_scene(
        self,
        request: VideoGenerationRequest,
    ) -> VideoJobHandle:
        """Submit a single scene for video generation.

        Args:
            request: Fully resolved generation parameters (prompt,
                     dimensions, duration, seed, optional image ref).

        Returns:
            Opaque handle used for polling/cancellation.

        Raises:
            ProviderRateLimitError
            ProviderInvalidRequestError
            ProviderGenerationError
        """
        ...

    @abstractmethod
    async def check_status(
        self,
        handle: VideoJobHandle,
    ) -> VideoJobStatus:
        """Poll the generation job for current state.

        Returns:
            VideoJobStatus with:
            - status: QUEUED | PROCESSING | COMPLETE | FAILED | CANCELLED
            - progress: 0.0–1.0
            - result: VideoGenerationResult (only when COMPLETE)
            - error: str | None (only when FAILED)
        """
        ...

    @abstractmethod
    async def cancel_generation(
        self,
        handle: VideoJobHandle,
    ) -> None:
        """Attempt to cancel an in-flight generation.

        Implementors should log a warning when the provider has
        no cancellation endpoint — never raise.
        """
        ...

    @abstractmethod
    async def get_capabilities(self) -> VideoProviderCapabilities:
        """Return the static capabilities of this provider engine.

        Called once at registration time and cached by the factory.
        Pipeline Manager uses this for provider selection and
        parameter validation.
        """
        ...
```

### 2. VideoProviderCapabilities Schema

```python
# ── app/providers/models.py (add these dataclasses) ─────────────────────────

@dataclass(frozen=True, slots=True)
class VideoProviderCapabilities:
    """Self-descriptive schema exposed by every video provider.

    Pipeline Manager queries this to decide routing and validate
    SceneContract parameters before submission.
    """
    provider_name: str

    # ── Format constraints ──────────────────────────────────────────────
    supported_formats: tuple[str, ...] = ("mp4",)
    max_resolution: tuple[int, int] = (1920, 1080)    # (width, height)
    min_resolution: tuple[int, int] = (384, 384)
    max_duration_seconds: int = 30
    min_duration_seconds: int = 2
    supported_fps: tuple[int, ...] = (24, 30)

    # ── Modality support ────────────────────────────────────────────────
    supports_text_to_video: bool = True
    supports_image_to_video: bool = False
    supports_negative_prompt: bool = False

    # ── Content type support ────────────────────────────────────────────
    supports_shorts: bool = True        # 9:16 vertical, ≤60s
    supports_long_form: bool = False    # 16:9 horizontal, >60s

    # ── Concurrency ─────────────────────────────────────────────────────
    max_concurrent_jobs: int = 1

    # ── Deployment tier (for routing hints) ─────────────────────────────
    tier: Literal["open_weight", "cloud_api"] = "cloud_api"


@dataclass(frozen=True, slots=True)
class VideoGenerationRequest:
    scene_id: str
    prompt: str
    negative_prompt: str = ""
    duration_seconds: int = 8
    width: int = 1920
    height: int = 1080
    fps: int = 24
    seed: int | None = None
    image_path: str | None = None


@dataclass(frozen=True, slots=True)
class VideoJobHandle:
    provider: str
    job_id: str                    # opaque provider-side job ID
    scene_id: str                  # domain scene ID for correlation


class VideoJobState(str, Enum):
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True, slots=True)
class VideoJobStatus:
    handle: VideoJobHandle
    status: VideoJobState
    progress: float = 0.0
    estimated_remaining_seconds: float | None = None
    result: VideoGenerationResult | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class VideoGenerationResult:
    scene_id: str
    output_path: str
    duration_frames: int
    format: str
    metadata: dict[str, Any] = field(default_factory=dict)
```

### 3. ProviderFactory Configuration Schema

```python
# ── app/providers/factory.py (extend with video registry) ───────────────────

class ProviderFactory:
    """Text + video provider registry with singleton caching.

    Text and video registries are independent — providers never
    satisfy methods from the other domain.
    """

    # ── Existing text provider methods (unchanged) ──────────────────────

    def __init__(self, config: GlobalConfig) -> None: ...
    def register(self, name: str, provider_cls: type[ProviderInterface]) -> None: ...
    def create(self, name: str | None = None) -> ProviderInterface: ...
    def clear_cache(self) -> None: ...

    # ── New: video provider registry ────────────────────────────────────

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

        Args:
            name: Logical provider name. Falls back to
                  config.video_default_provider when None.

        Returns:
            Concrete VideoProviderInterface implementation.

        Raises:
            ValueError: Unknown provider name.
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
        """Convenience — get capabilities without holding a provider ref."""
        provider = self.create_video(name)
        return provider.get_capabilities()

    def clear_video_cache(self) -> None:
        self._video_cache.clear()
```

**Configuration schema (extend `app/providers/config.py`):**

```python
@dataclass(frozen=True, slots=True)
class GlobalConfig:
    default_provider: str = "openai"
    video_default_provider: str = "wan"
    providers: dict[str, ProviderConfig] = field(default_factory=dict)
    video_providers: dict[str, VideoProviderConfig] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class VideoProviderConfig:
    api_key: str | None = None
    base_url: str | None = None
    timeout_seconds: float = 300.0       # videos take minutes
    poll_interval_seconds: float = 5.0
    max_retries: int = 3
    default_model: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
```

### 4. Isolated Error Translation Tree

```python
# ── app/providers/exceptions.py (extend with video-specific exceptions) ─────

class ProviderError(Exception):
    """Base for all provider-layer errors."""

# ── Existing text-focused exceptions (unchanged) ────────────────────────────
class AuthenticationError(ProviderError): ...
class TimeoutError(ProviderError): ...
class RateLimitError(ProviderError): ...
class ConnectionError(ProviderError): ...
class InvalidRequestError(ProviderError): ...
class ModelUnavailableError(ProviderError): ...

# ── New: video-generation-specific exceptions ───────────────────────────────
# (siblings in the ProviderError hierarchy, not subclasses of text exceptions)

class VideoProviderError(ProviderError):
    """Base for all video-generation provider errors."""

class ProviderGenerationError(VideoProviderError):
    """Unrecoverable generation failure.
    Mapped from: vendor 5xx, 'generation_failed' status, empty output.
    """

class ProviderRateLimitError(VideoProviderError):
    """Quota exhaustion or rate-limit hit.
    Mapped from: vendor 429, 'rate_limit_exceeded', quota-zero.
    """

class ProviderInvalidRequestError(VideoProviderError):
    """Request parameters violated the provider's schema.
    Mapped from: vendor 400, dimension/duration/format validation errors.
    """

class ProviderContentModeratedError(VideoProviderError):
    """Provider rejected the prompt due to content policy.
    Mapped from: vendor safety filter blocks, content moderation flags.
    """

class ProviderJobTimeoutError(VideoProviderError):
    """Generation job exceeded max wall-clock wait time.
    Raised by the shared polling loop, not by provider SDK directly.
    """
```

**Translation rule:** Every concrete provider's `generate_scene()` wraps its vendor calls in try/except blocks that catch vendor-specific HTTP errors and re-raise solely as `VideoProviderError` subtypes. No vendor exception crosses the module boundary.

---

## D. Side-by-Side Verification: "No Concrete Provider Dependency" Rule

| Component | Depends On | Violates Rule? |
|-----------|-----------|----------------|
| Pipeline Manager / Executor | `VideoProviderInterface` (ABC), `VideoJobHandle`, `VideoJobStatus`, `VideoGenerationResult` (dataclasses) | **No** — depends only on abstract types and frozen data contracts |
| `build_reel.py` / consumers | `SceneContract.output_path` (populated from `VideoGenerationResult.output_path`) | **No** — depends on domain model, not provider |
| `VideoProviderFactory` | `VideoProviderInterface`, `VideoProviderConfig`, `VideoProviderCapabilities` | **No** — returns ABC; concrete binding is external (env/config) |
| `WanVideoProvider` | `VideoProviderInterface` (implements it), vendor HTTP SDK (private) | **No** — vendor SDK is internal; public surface is only ABC methods |
| `app/providers/__init__.py` | Re-exports both interfaces + factories + models + exceptions | **No** — package boundary; no pipeline code imports concrete providers |
| `app/pipeline/domain_models.py` | `SceneContract`, `SceneStatus` (no provider references) | **No** — completely isolated |
| `app/main.py` (orchestrator) | `VideoProviderFactory.create_video("wan")` | **No** — string-based factory lookup; swaps via env var |

**System-wide Confidence Level:** **HIGH**

The existing `app/providers/` namespace already proves this pattern works — `OpenAIProvider` and `OllamaProvider` implement `ProviderInterface` without leaking vendor types. `VideoProviderInterface` follows the identical pattern as a sibling. The factory, config, and error hierarchy are direct analogues of proven code.

---

## E. Interface Implementation Risk Score: **MEDIUM**

**Core risk:** The asynchronous polling loop for job-based video generation. Generation can take 5–300+ seconds; polling interval, timeout, and cancellation semantics vary significantly across vendors. A naive fixed-interval poll causes unnecessary latency on fast providers and excessive API calls on slow ones. The abstract contract must define **what** `check_status` returns, but a shared `_poll_with_backoff` helper should enforce adaptive cadence, max timeout, and consistent timeout-error translation — ensuring every concrete provider doesn't reimplement this logic inconsistently.

---

## F. File Manifest (What Gets Created/Modified)

| Action | File | What |
|--------|------|------|
| Modify | `app/providers/models.py` | Add `VideoProviderCapabilities`, `VideoGenerationRequest`, `VideoJobHandle`, `VideoJobState`, `VideoJobStatus`, `VideoGenerationResult` |
| Modify | `app/providers/interfaces.py` | Add `VideoProviderInterface(ABC)` with 4 abstract methods |
| Modify | `app/providers/exceptions.py` | Add `VideoProviderError` base + 5 subclasses |
| Modify | `app/providers/config.py` | Add `VideoProviderConfig`, extend `GlobalConfig` with `video_default_provider`, `video_providers` |
| Modify | `app/providers/factory.py` | Add `register_video`, `create_video`, `get_video_capabilities`, `clear_video_cache` |
| Modify | `app/providers/__init__.py` | Re-export new models, interface, exceptions, config |
| Create | `app/providers/_video_translators.py` | Private helper: vendor-response → `VideoGenerationResult` mapping |
| Create | `app/providers/wan_provider.py` | Example: `WanVideoProvider(VideoProviderInterface)` (local open-weight) |
| Create | `app/providers/cloud_provider.py` | Example: generic cloud API provider (Runway, Pika, etc.) |
| (future) | `app/pipeline/domain_models.py` | Add `duration_seconds`, `width`, `height` to `SceneContract` |
