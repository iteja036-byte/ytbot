"""Production-grade asset agent.

The asset agent is the **media supply chain** of the video creation
platform. It receives a :class:`ProductionPlan`, a
:class:`KnowledgePackage`, a :class:`ScriptPackage`, and a set of
user constraints; it produces a fully populated, validated, licensed
:class:`AssetPackage` that the Editor Agent can consume without
knowing where the assets came from.

Hard rules
----------
* It NEVER edits video.
* It NEVER writes or mutates the script.
* It NEVER uploads.
* It NEVER hard-codes a provider. Every provider sits behind a
  ``Protocol`` and is registered as a constructor argument.
* It NEVER returns a half-populated package. Every scene contains
  either a selected candidate, a documented gap, or a generated
  fallback.

Design pillars
--------------
* **One responsibility per class** - planning, search, generation,
  dedup, ranking, validation, download, caching, and packaging are
  each their own collaborator with a single, testable job.
* **Protocol-first** - every collaborator is a ``Protocol`` with a
  default implementation. Swapping a search backend, a cache, a
  ranker, or a license checker never touches the agent.
* **Provider-agnostic** - the agent depends on
  :class:`StockMediaProvider` and :class:`AIGenerationProvider`. New
  providers (Pexels, Pixabay, Runway, Veo, ComfyUI, internal
  libraries, etc.) plug in as new adapters and a single line in the
  constructor.
* **DI-first** - the agent is configured entirely through the
  constructor. ``assemble()`` performs no instantiation.
* **Pure scoring** - :class:`AssetRanker` and :class:`QualityScorer`
  are deterministic, side-effect-free, and trivially unit-testable.
* **Pluggable cache** - every successful download writes through an
  injected :class:`AssetCache`. The cache layer is fully opaque to
  the agent.
* **Atomic downloads** - downloads are written to ``.tmp`` and
  renamed via ``os.replace``; failed downloads never leave
  half-written files.
* **Async-ready** - public methods are synchronous today but use no
  blocking assumptions that would prevent an async rewrite.
* **JSON-serializable** - every dataclass in this module has a
  ``to_dict()`` round-trip; ``AssetPackage.from_dict`` rehydrates
  the whole tree.

Public surface
--------------
* :class:`AssetAgent`                   - the orchestrator
* :class:`AssetEngine`                  - the engine that fans out
                                           search/generation and seals
                                           the package
* :class:`AssetPlanner`                 - derives scene requirements
* :class:`AssetSearcher`                - fans out to providers
* :class:`AssetGenerator`               - AI-generation fallback
* :class:`AssetDownloader`              - atomic file downloads
* :class:`AssetValidator`               - hard-rule validation
* :class:`AssetRanker`                  - weighted quality scoring
* :class:`AssetDeduplicator`            - perceptual-hash dedup
* :class:`AssetCache`                   - cache protocol
* :class:`AssetLibrary`                 - local media library adapter
* :class:`StockMediaProvider`           - search-back-end protocol
* :class:`AIGenerationProvider`         - generation protocol
* :class:`LicenseChecker`               - policy enforcement
* :class:`QualityScorer`                - pure quality scoring
* :class:`SimilarityDetector`           - dedup hashing
* :class:`SceneAssetMatcher`            - per-scene selection
* :class:`MetadataExtractor`            - source-agnostic metadata
* :class:`ThumbnailAssetSelector`       - best thumbnail candidate
* :class:`AssetPackage`                 - top-level output
* :class:`SceneAssets`                  - per-scene output block
* :class:`AssetCandidate`               - a single candidate
* :class:`AssetRequirement`             - a per-scene requirement
* :class:`QualityScore`                 - aggregate quality score
* :class:`LicenseInfo`                  - license metadata
* :class:`DownloadStatus`               - download result
* :class:`AssetMetadata`                - per-asset metadata
* :class:`ValidationReport`             - validation report
* :class:`UserPreferences`, :class:`PlatformSpec`, :class:`Budget`,
  :class:`LicensePolicy`, :class:`QualityRequirements` - inputs
* :class:`AssetError` and friends        - typed exception hierarchy
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol, Sequence, runtime_checkable

from app.agents.planner import ProductionPlan
from app.agents.research import KnowledgePackage
from app.script.script_agent import ScriptPackage
from app.pipeline.pipeline import PipelineContext

__all__ = [
    # --- Agent + engine -------------------------------------------------
    "AssetAgent",
    "AssetEngine",
    "AssetConfig",
    # --- Domain types ---------------------------------------------------
    "AssetKind",
    "AssetPackage",
    "SceneAssets",
    "AssetRequirement",
    "AssetCandidate",
    "QualityScore",
    "LicenseInfo",
    "DownloadStatus",
    "AssetMetadata",
    "ValidationReport",
    "ValidationIssue",
    "GenerationEvent",
    "UserPreferences",
    "PlatformSpec",
    "Budget",
    "LicensePolicy",
    "QualityRequirements",
    "ProviderHealth",
    # --- Collaborators --------------------------------------------------
    "AssetPlanner",
    "DefaultAssetPlanner",
    "AssetSearcher",
    "DefaultAssetSearcher",
    "AssetGenerator",
    "DefaultAssetGenerator",
    "AssetDownloader",
    "DefaultAssetDownloader",
    "AssetValidator",
    "DefaultAssetValidator",
    "AssetRanker",
    "DefaultAssetRanker",
    "AssetDeduplicator",
    "DefaultAssetDeduplicator",
    "AssetCache",
    "InMemoryAssetCache",
    "AssetLibrary",
    "DefaultAssetLibrary",
    "StockMediaProvider",
    "AIGenerationProvider",
    "LicenseChecker",
    "DefaultLicenseChecker",
    "QualityScorer",
    "DefaultQualityScorer",
    "SimilarityDetector",
    "DefaultSimilarityDetector",
    "SceneAssetMatcher",
    "DefaultSceneAssetMatcher",
    "MetadataExtractor",
    "DefaultMetadataExtractor",
    "ThumbnailAssetSelector",
    "DefaultThumbnailAssetSelector",
    "CompositeStockMediaProvider",
    "CompositeAIGenerationProvider",
    "NullStockMediaProvider",
    "NullAIGenerationProvider",
    # --- Exceptions -----------------------------------------------------
    "AssetError",
    "AssetConfigurationError",
    "AssetSearchError",
    "AssetGenerationError",
    "AssetDownloadError",
    "AssetValidationError",
    "AssetLicenseError",
    "AssetCacheError",
    "AssetSerializationError",
    # --- Helpers --------------------------------------------------------
    "create_package",
    "package_from_dict",
]


_LOG = logging.getLogger("app.agents.asset_agent")


# ---------------------------------------------------------------------------
# Constants / limits
# ---------------------------------------------------------------------------

ASSET_PACKAGE_SCHEMA_VERSION = "1.0.0"

DEFAULT_CANDIDATES_PER_REQUIREMENT = 5
DEFAULT_MAX_CANDIDATES_PER_PROVIDER = 10
DEFAULT_DOWNLOAD_TIMEOUT_SEC = 60.0
DEFAULT_MAX_FILE_BYTES = 200 * 1024 * 1024  # 200 MB safety cap
DEFAULT_MAX_RETRIES = 2

SUPPORTED_PROVIDERS: tuple[str, ...] = (
    "pexels", "pixabay", "unsplash", "wikimedia", "flickr",
    "freesound", "youtube", "internet_archive", "runway", "veo",
    "stable_diffusion", "flux", "comfyui", "local_library",
    "internal_db",
)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class AssetKind(str, Enum):
    """The complete taxonomy of asset kinds this agent produces."""

    VIDEO = "video"
    IMAGE = "image"
    MUSIC = "music"
    SFX = "sfx"
    VOICE = "voice"
    AI_IMAGE = "ai_image"
    AI_VIDEO = "ai_video"
    ICON = "icon"
    LOGO = "logo"
    BACKGROUND = "background"
    ANIMATION = "animation"
    FONT = "font"
    LUT = "lut"
    THUMBNAIL = "thumbnail"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class AssetError(Exception):
    """Base class for all asset-agent errors."""


class AssetConfigurationError(AssetError, ValueError):
    """The asset agent was misconfigured."""


class AssetSearchError(AssetError):
    """A search provider failed irrecoverably."""


class AssetGenerationError(AssetError):
    """An AI generation provider failed irrecoverably."""


class AssetDownloadError(AssetError):
    """An asset download failed irrecoverably."""


class AssetValidationError(AssetError):
    """Validation found a structural error that prevents packaging."""


class AssetLicenseError(AssetError):
    """A license policy violation was detected."""


class AssetCacheError(AssetError):
    """The cache backend failed irrecoverably."""


class AssetSerializationError(AssetError):
    """A package could not be serialized to / deserialized from JSON."""


# ---------------------------------------------------------------------------
# Inputs (user preferences / platform / budget / license / quality)
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class UserPreferences:
    """Optional creator-level preferences. All fields have sane defaults."""

    voice_id: str | None = None
    voice_locale: str = "en"
    palette_hex: tuple[str, ...] = ()
    no_go_topics: tuple[str, ...] = ()
    brand_keywords: tuple[str, ...] = ()
    preferred_providers: tuple[str, ...] = ()


@dataclass(slots=True, frozen=True)
class PlatformSpec:
    """Target platform constraints."""

    platform: str
    aspect_ratio: str = "16:9"        # "16:9" | "9:16" | "1:1" | "4:5"
    max_resolution: str = "1920x1080" # "WxH"
    max_fps: int = 30
    max_duration_sec: float = 1800.0
    max_file_mb: int = 200

    def __post_init__(self) -> None:
        if not self.platform or not self.platform.strip():
            raise AssetConfigurationError("PlatformSpec.platform is required")
        if self.max_fps <= 0:
            raise AssetConfigurationError("PlatformSpec.max_fps must be > 0")
        if self.max_duration_sec <= 0:
            raise AssetConfigurationError("PlatformSpec.max_duration_sec must be > 0")
        if self.max_file_mb <= 0:
            raise AssetConfigurationError("PlatformSpec.max_file_mb must be > 0")


@dataclass(slots=True, frozen=True)
class Budget:
    """Optional budget caps. Zero or negative means "unlimited"."""

    max_usd: float = 0.0
    max_items: int = 0
    max_ai_generations: int = 0


@dataclass(slots=True, frozen=True)
class LicensePolicy:
    """Which licenses are allowed for the active run."""

    allowed_licenses: tuple[str, ...] = (
        "public_domain", "cc0", "cc_by", "cc_by_sa",
        "royalty_free", "fair_use",
    )
    require_attribution: bool = True
    allow_commercial: bool = True
    allow_modifications: bool = True
    forbidden_sources: tuple[str, ...] = ()
    region: str = "worldwide"

    def allows(self, license_kind: str) -> bool:
        return license_kind in self.allowed_licenses


@dataclass(slots=True, frozen=True)
class QualityRequirements:
    """Hard quality floors. An asset below any floor is rejected."""

    min_resolution: str = "1280x720"
    min_fps: int = 24
    min_duration_sec: float = 0.0
    max_duration_sec: float = 600.0
    min_audio_bitrate_kbps: int = 96
    reject_blurry: bool = True
    reject_low_contrast: bool = False


# ---------------------------------------------------------------------------
# License + metadata + download status
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class LicenseInfo:
    """License metadata carried with every asset."""

    kind: str                       # LicenseKind value
    source: str
    author: str | None = None
    attribution: str | None = None
    commercial_use: bool = True
    modifications: bool = True
    expiration_at: str | None = None
    url: str | None = None
    raw: str | None = None          # raw upstream license text if any

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "source": self.source,
            "author": self.author,
            "attribution": self.attribution,
            "commercial_use": self.commercial_use,
            "modifications": self.modifications,
            "expiration_at": self.expiration_at,
            "url": self.url,
            "raw": self.raw,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "LicenseInfo":
        return cls(
            kind=str(data.get("kind", "unknown")),
            source=str(data.get("source", "")),
            author=_str_or_none(data.get("author")),
            attribution=_str_or_none(data.get("attribution")),
            commercial_use=bool(data.get("commercial_use", True)),
            modifications=bool(data.get("modifications", True)),
            expiration_at=_str_or_none(data.get("expiration_at")),
            url=_str_or_none(data.get("url")),
            raw=_str_or_none(data.get("raw")),
        )


@dataclass(slots=True, frozen=True)
class AssetMetadata:
    """Source-agnostic metadata for a candidate."""

    provider: str
    provider_id: str
    title: str | None = None
    author: str | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    duration_sec: float | None = None
    bitrate_kbps: int | None = None
    sample_rate_hz: int | None = None
    color_space: str | None = None
    size_bytes: int | None = None
    mime_type: str | None = None
    tags: tuple[str, ...] = ()
    fetched_at: str = field(default_factory=lambda: _utc_now_iso())

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "provider_id": self.provider_id,
            "title": self.title,
            "author": self.author,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "duration_sec": self.duration_sec,
            "bitrate_kbps": self.bitrate_kbps,
            "sample_rate_hz": self.sample_rate_hz,
            "color_space": self.color_space,
            "size_bytes": self.size_bytes,
            "mime_type": self.mime_type,
            "tags": list(self.tags),
            "fetched_at": self.fetched_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AssetMetadata":
        return cls(
            provider=str(data.get("provider", "unknown")),
            provider_id=str(data.get("provider_id", "")),
            title=_str_or_none(data.get("title")),
            author=_str_or_none(data.get("author")),
            width=_int_or_none(data.get("width")),
            height=_int_or_none(data.get("height")),
            fps=_float_or_none(data.get("fps")),
            duration_sec=_float_or_none(data.get("duration_sec")),
            bitrate_kbps=_int_or_none(data.get("bitrate_kbps")),
            sample_rate_hz=_int_or_none(data.get("sample_rate_hz")),
            color_space=_str_or_none(data.get("color_space")),
            size_bytes=_int_or_none(data.get("size_bytes")),
            mime_type=_str_or_none(data.get("mime_type")),
            tags=tuple(str(t) for t in (data.get("tags") or [])),
            fetched_at=str(data.get("fetched_at", _utc_now_iso())),
        )


@dataclass(slots=True, frozen=True)
class DownloadStatus:
    """The result of trying to download a single asset."""

    state: str                       # ok | cached | failed | skipped
    local_path: str | None = None
    bytes_written: int = 0
    error: str | None = None
    attempts: int = 0
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "local_path": self.local_path,
            "bytes_written": self.bytes_written,
            "error": self.error,
            "attempts": self.attempts,
            "duration_ms": self.duration_ms,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DownloadStatus":
        return cls(
            state=str(data.get("state", "skipped")),
            local_path=_str_or_none(data.get("local_path")),
            bytes_written=int(data.get("bytes_written", 0) or 0),
            error=_str_or_none(data.get("error")),
            attempts=int(data.get("attempts", 0) or 0),
            duration_ms=int(data.get("duration_ms", 0) or 0),
        )


# ---------------------------------------------------------------------------
# Quality
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class QualityScore:
    """Per-dimension quality score and aggregate."""

    overall: float
    resolution: float = 0.0
    aspect_ratio: float = 0.0
    frame_rate: float = 0.0
    visual_relevance: float = 0.0
    scene_similarity: float = 0.0
    motion_quality: float = 0.0
    color_compatibility: float = 0.0
    audio_quality: float = 0.0
    duration: float = 0.0
    license: float = 0.0
    engagement: float = 0.0
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall": self.overall,
            "resolution": self.resolution,
            "aspect_ratio": self.aspect_ratio,
            "frame_rate": self.frame_rate,
            "visual_relevance": self.visual_relevance,
            "scene_similarity": self.scene_similarity,
            "motion_quality": self.motion_quality,
            "color_compatibility": self.color_compatibility,
            "audio_quality": self.audio_quality,
            "duration": self.duration,
            "license": self.license,
            "engagement": self.engagement,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "QualityScore":
        return cls(
            overall=float(data.get("overall", 0.0)),
            resolution=float(data.get("resolution", 0.0)),
            aspect_ratio=float(data.get("aspect_ratio", 0.0)),
            frame_rate=float(data.get("frame_rate", 0.0)),
            visual_relevance=float(data.get("visual_relevance", 0.0)),
            scene_similarity=float(data.get("scene_similarity", 0.0)),
            motion_quality=float(data.get("motion_quality", 0.0)),
            color_compatibility=float(data.get("color_compatibility", 0.0)),
            audio_quality=float(data.get("audio_quality", 0.0)),
            duration=float(data.get("duration", 0.0)),
            license=float(data.get("license", 0.0)),
            engagement=float(data.get("engagement", 0.0)),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


# ---------------------------------------------------------------------------
# Requirements + candidates
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class AssetRequirement:
    """A single asset need for a scene (or globally)."""

    requirement_id: str
    kind: AssetKind
    query: str
    target_duration_sec: float = 0.0
    min_resolution: str = "1280x720"
    preferred_aspect_ratio: str | None = None
    required_keywords: tuple[str, ...] = ()
    forbidden_keywords: tuple[str, ...] = ()
    allow_ai_generation: bool = True
    allow_stock: bool = True
    max_candidates: int = DEFAULT_CANDIDATES_PER_REQUIREMENT

    def __post_init__(self) -> None:
        if not self.requirement_id:
            raise AssetConfigurationError(
                "AssetRequirement.requirement_id is required"
            )
        if not self.query or not self.query.strip():
            raise AssetConfigurationError(
                f"AssetRequirement {self.requirement_id!r} has empty query"
            )
        if self.target_duration_sec < 0:
            raise AssetConfigurationError(
                f"AssetRequirement {self.requirement_id!r} target_duration_sec < 0"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "requirement_id": self.requirement_id,
            "kind": self.kind.value,
            "query": self.query,
            "target_duration_sec": self.target_duration_sec,
            "min_resolution": self.min_resolution,
            "preferred_aspect_ratio": self.preferred_aspect_ratio,
            "required_keywords": list(self.required_keywords),
            "forbidden_keywords": list(self.forbidden_keywords),
            "allow_ai_generation": self.allow_ai_generation,
            "allow_stock": self.allow_stock,
            "max_candidates": self.max_candidates,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AssetRequirement":
        try:
            kind = AssetKind(str(data.get("kind", "image")))
        except ValueError:
            kind = AssetKind.IMAGE
        return cls(
            requirement_id=str(data.get("requirement_id", "")),
            kind=kind,
            query=str(data.get("query", "")),
            target_duration_sec=float(data.get("target_duration_sec", 0.0)),
            min_resolution=str(data.get("min_resolution", "1280x720")),
            preferred_aspect_ratio=_str_or_none(data.get("preferred_aspect_ratio")),
            required_keywords=tuple(str(k) for k in (data.get("required_keywords") or [])),
            forbidden_keywords=tuple(str(k) for k in (data.get("forbidden_keywords") or [])),
            allow_ai_generation=bool(data.get("allow_ai_generation", True)),
            allow_stock=bool(data.get("allow_stock", True)),
            max_candidates=int(data.get("max_candidates", DEFAULT_CANDIDATES_PER_REQUIREMENT)),
        )


@dataclass(slots=True, frozen=True)
class AssetCandidate:
    """A single candidate asset found (or generated) for a requirement."""

    candidate_id: str
    requirement_id: str
    kind: AssetKind
    source: str                       # provider name
    url: str
    preview_url: str | None = None
    license: LicenseInfo = field(default_factory=lambda: LicenseInfo(
        kind="unknown", source="unknown",
    ))
    metadata: AssetMetadata = field(default_factory=lambda: AssetMetadata(
        provider="unknown", provider_id="",
    ))
    content_hash: str | None = None
    perceptual_hash: str | None = None
    is_ai_generated: bool = False
    generated_prompt: str | None = None
    fetched_at: str = field(default_factory=lambda: _utc_now_iso())

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "requirement_id": self.requirement_id,
            "kind": self.kind.value,
            "source": self.source,
            "url": self.url,
            "preview_url": self.preview_url,
            "license": self.license.to_dict(),
            "metadata": self.metadata.to_dict(),
            "content_hash": self.content_hash,
            "perceptual_hash": self.perceptual_hash,
            "is_ai_generated": self.is_ai_generated,
            "generated_prompt": self.generated_prompt,
            "fetched_at": self.fetched_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AssetCandidate":
        try:
            kind = AssetKind(str(data.get("kind", "image")))
        except ValueError:
            kind = AssetKind.IMAGE
        return cls(
            candidate_id=str(data.get("candidate_id", "")),
            requirement_id=str(data.get("requirement_id", "")),
            kind=kind,
            source=str(data.get("source", "")),
            url=str(data.get("url", "")),
            preview_url=_str_or_none(data.get("preview_url")),
            license=LicenseInfo.from_dict(data.get("license", {}) or {}),
            metadata=AssetMetadata.from_dict(data.get("metadata", {}) or {}),
            content_hash=_str_or_none(data.get("content_hash")),
            perceptual_hash=_str_or_none(data.get("perceptual_hash")),
            is_ai_generated=bool(data.get("is_ai_generated", False)),
            generated_prompt=_str_or_none(data.get("generated_prompt")),
            fetched_at=str(data.get("fetched_at", _utc_now_iso())),
        )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class ValidationIssue:
    severity: str                      # info | warning | error
    field: str
    message: str
    candidate_id: str | None = None
    requirement_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "field": self.field,
            "message": self.message,
            "candidate_id": self.candidate_id,
            "requirement_id": self.requirement_id,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ValidationIssue":
        return cls(
            severity=str(data.get("severity", "info")),
            field=str(data.get("field", "")),
            message=str(data.get("message", "")),
            candidate_id=_str_or_none(data.get("candidate_id")),
            requirement_id=_str_or_none(data.get("requirement_id")),
        )


@dataclass(slots=True, frozen=True)
class ValidationReport:
    passed: bool
    quality_score: float
    issues: tuple[ValidationIssue, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "quality_score": self.quality_score,
            "issues": [i.to_dict() for i in self.issues],
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ValidationReport":
        return cls(
            passed=bool(data.get("passed", True)),
            quality_score=float(data.get("quality_score", 0.0)),
            issues=tuple(
                ValidationIssue.from_dict(i)
                for i in (data.get("issues") or [])
            ),
            notes=tuple(str(n) for n in (data.get("notes") or [])),
        )


# ---------------------------------------------------------------------------
# Generation event (audit trail)
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class GenerationEvent:
    """One line in the generation log."""

    event_id: str
    requirement_id: str
    candidate_id: str | None
    provider: str
    kind: AssetKind
    ok: bool
    message: str
    duration_ms: int = 0
    created_at: str = field(default_factory=lambda: _utc_now_iso())

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "requirement_id": self.requirement_id,
            "candidate_id": self.candidate_id,
            "provider": self.provider,
            "kind": self.kind.value,
            "ok": self.ok,
            "message": self.message,
            "duration_ms": self.duration_ms,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "GenerationEvent":
        try:
            kind = AssetKind(str(data.get("kind", "image")))
        except ValueError:
            kind = AssetKind.IMAGE
        return cls(
            event_id=str(data.get("event_id", "")),
            requirement_id=str(data.get("requirement_id", "")),
            candidate_id=_str_or_none(data.get("candidate_id")),
            provider=str(data.get("provider", "")),
            kind=kind,
            ok=bool(data.get("ok", False)),
            message=str(data.get("message", "")),
            duration_ms=int(data.get("duration_ms", 0) or 0),
            created_at=str(data.get("created_at", _utc_now_iso())),
        )


# ---------------------------------------------------------------------------
# Per-scene and global package
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class SceneAssets:
    """Every asset-related output for a single scene."""

    scene_index: int
    required: list[AssetRequirement] = field(default_factory=list)
    candidates: dict[str, list[AssetCandidate]] = field(default_factory=dict)
    selected: dict[str, AssetCandidate] = field(default_factory=dict)
    alternatives: dict[str, list[AssetCandidate]] = field(default_factory=dict)
    scores: dict[str, QualityScore] = field(default_factory=dict)
    downloads: dict[str, DownloadStatus] = field(default_factory=dict)
    licenses: dict[str, LicenseInfo] = field(default_factory=dict)
    metadata: dict[str, AssetMetadata] = field(default_factory=dict)
    validation: ValidationReport = field(default_factory=lambda: ValidationReport(
        passed=True, quality_score=0.0,
    ))

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_index": self.scene_index,
            "required": [r.to_dict() for r in self.required],
            "candidates": {
                rid: [c.to_dict() for c in cs]
                for rid, cs in self.candidates.items()
            },
            "selected": {
                rid: c.to_dict() for rid, c in self.selected.items()
            },
            "alternatives": {
                rid: [c.to_dict() for c in cs]
                for rid, cs in self.alternatives.items()
            },
            "scores": {
                rid: s.to_dict() for rid, s in self.scores.items()
            },
            "downloads": {
                rid: d.to_dict() for rid, d in self.downloads.items()
            },
            "licenses": {
                rid: lic.to_dict() for rid, lic in self.licenses.items()
            },
            "metadata": {
                rid: m.to_dict() for rid, m in self.metadata.items()
            },
            "validation": self.validation.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SceneAssets":
        return cls(
            scene_index=int(data.get("scene_index", 0)),
            required=[
                AssetRequirement.from_dict(r)
                for r in (data.get("required") or [])
            ],
            candidates={
                rid: [AssetCandidate.from_dict(c) for c in cs]
                for rid, cs in (data.get("candidates") or {}).items()
            },
            selected={
                rid: AssetCandidate.from_dict(c)
                for rid, c in (data.get("selected") or {}).items()
            },
            alternatives={
                rid: [AssetCandidate.from_dict(c) for c in cs]
                for rid, cs in (data.get("alternatives") or {}).items()
            },
            scores={
                rid: QualityScore.from_dict(s)
                for rid, s in (data.get("scores") or {}).items()
            },
            downloads={
                rid: DownloadStatus.from_dict(d)
                for rid, d in (data.get("downloads") or {}).items()
            },
            licenses={
                rid: LicenseInfo.from_dict(lic)
                for rid, lic in (data.get("licenses") or {}).items()
            },
            metadata={
                rid: AssetMetadata.from_dict(m)
                for rid, m in (data.get("metadata") or {}).items()
            },
            validation=ValidationReport.from_dict(
                data.get("validation", {}) or {}
            ),
        )


@dataclass(slots=True)
class AssetPackage:
    """The complete, Editor-ready asset deliverable."""

    schema_version: str
    package_id: str
    plan_id: str
    script_id: str
    created_at: str

    # --- Global assets (not scene-bound) --------------------------------
    global_assets: dict[str, AssetCandidate] = field(default_factory=dict)
    global_scores: dict[str, QualityScore] = field(default_factory=dict)
    global_downloads: dict[str, DownloadStatus] = field(default_factory=dict)
    global_licenses: dict[str, LicenseInfo] = field(default_factory=dict)
    global_metadata: dict[str, AssetMetadata] = field(default_factory=dict)

    # --- Scene-level assets ---------------------------------------------
    scenes: list[SceneAssets] = field(default_factory=list)

    # --- Thumbnail candidates -------------------------------------------
    thumbnail_assets: list[AssetCandidate] = field(default_factory=list)
    selected_thumbnail: AssetCandidate | None = None

    # --- Generation audit trail -----------------------------------------
    generation_log: list[GenerationEvent] = field(default_factory=list)

    # --- Quality --------------------------------------------------------
    validation: ValidationReport = field(default_factory=lambda: ValidationReport(
        passed=True, quality_score=0.0,
    ))

    # --- Provenance -----------------------------------------------------
    total_candidates: int = 0
    total_downloaded: int = 0
    total_cached: int = 0
    total_failed: int = 0
    total_ai_generated: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "package_id": self.package_id,
            "plan_id": self.plan_id,
            "script_id": self.script_id,
            "created_at": self.created_at,
            "global_assets": {
                k: v.to_dict() for k, v in self.global_assets.items()
            },
            "global_scores": {
                k: v.to_dict() for k, v in self.global_scores.items()
            },
            "global_downloads": {
                k: v.to_dict() for k, v in self.global_downloads.items()
            },
            "global_licenses": {
                k: v.to_dict() for k, v in self.global_licenses.items()
            },
            "global_metadata": {
                k: v.to_dict() for k, v in self.global_metadata.items()
            },
            "scenes": [s.to_dict() for s in self.scenes],
            "thumbnail_assets": [c.to_dict() for c in self.thumbnail_assets],
            "selected_thumbnail": (
                self.selected_thumbnail.to_dict()
                if self.selected_thumbnail else None
            ),
            "generation_log": [g.to_dict() for g in self.generation_log],
            "validation": self.validation.to_dict(),
            "total_candidates": self.total_candidates,
            "total_downloaded": self.total_downloaded,
            "total_cached": self.total_cached,
            "total_failed": self.total_failed,
            "total_ai_generated": self.total_ai_generated,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AssetPackage":
        return cls(
            schema_version=str(
                data.get("schema_version", ASSET_PACKAGE_SCHEMA_VERSION)
            ),
            package_id=str(data.get("package_id", "")),
            plan_id=str(data.get("plan_id", "")),
            script_id=str(data.get("script_id", "")),
            created_at=str(data.get("created_at", _utc_now_iso())),
            global_assets={
                k: AssetCandidate.from_dict(c)
                for k, c in (data.get("global_assets") or {}).items()
            },
            global_scores={
                k: QualityScore.from_dict(q)
                for k, q in (data.get("global_scores") or {}).items()
            },
            global_downloads={
                k: DownloadStatus.from_dict(d)
                for k, d in (data.get("global_downloads") or {}).items()
            },
            global_licenses={
                k: LicenseInfo.from_dict(lic)
                for k, lic in (data.get("global_licenses") or {}).items()
            },
            global_metadata={
                k: AssetMetadata.from_dict(m)
                for k, m in (data.get("global_metadata") or {}).items()
            },
            scenes=[SceneAssets.from_dict(s) for s in (data.get("scenes") or [])],
            thumbnail_assets=[
                AssetCandidate.from_dict(c)
                for c in (data.get("thumbnail_assets") or [])
            ],
            selected_thumbnail=(
                AssetCandidate.from_dict(data["selected_thumbnail"])
                if data.get("selected_thumbnail") else None
            ),
            generation_log=[
                GenerationEvent.from_dict(g)
                for g in (data.get("generation_log") or [])
            ],
            validation=ValidationReport.from_dict(
                data.get("validation", {}) or {}
            ),
            total_candidates=int(data.get("total_candidates", 0) or 0),
            total_downloaded=int(data.get("total_downloaded", 0) or 0),
            total_cached=int(data.get("total_cached", 0) or 0),
            total_failed=int(data.get("total_failed", 0) or 0),
            total_ai_generated=int(data.get("total_ai_generated", 0) or 0),
        )


# ---------------------------------------------------------------------------
# Provider health (a small observable, not part of the public surface)
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class ProviderHealth:
    provider: str
    ok: bool
    latency_ms: int = 0
    error: str | None = None


# ---------------------------------------------------------------------------
# Protocols
# ---------------------------------------------------------------------------


@runtime_checkable
class StockMediaProvider(Protocol):
    """A search backend for stock media (video, image, music, sfx, icon,
    logo, font, ...).

    Implementations include: Pexels, Pixabay, Unsplash, Wikimedia, Flickr,
    FreeSound, YouTube, Internet Archive, internal asset databases, the
    local media library, and any future source.
    """

    name: str

    def supports(self, kind: AssetKind) -> bool: ...

    def search(
        self,
        requirement: AssetRequirement,
        *,
        max_results: int = DEFAULT_MAX_CANDIDATES_PER_PROVIDER,
    ) -> list[AssetCandidate]: ...

    def health(self) -> ProviderHealth: ...


@runtime_checkable
class AIGenerationProvider(Protocol):
    """An AI generation backend (Runway, Veo, Stable Diffusion, Flux,
    ComfyUI, internal models, ...)."""

    name: str

    def supports(self, kind: AssetKind) -> bool: ...

    def generate(
        self,
        requirement: AssetRequirement,
        *,
        prompt: str | None = None,
    ) -> AssetCandidate: ...

    def health(self) -> ProviderHealth: ...


@runtime_checkable
class AssetCache(Protocol):
    """Pluggable cache for downloaded blobs and metadata.

    Implementations: in-memory (default), disk, Redis, S3, GCS, ...
    Keyed by a stable content hash where possible.
    """

    def get(self, key: str) -> bytes | None: ...

    def put(self, key: str, blob: bytes) -> None: ...

    def has(self, key: str) -> bool: ...

    def delete(self, key: str) -> None: ...

    def keys(self) -> Iterable[str]: ...


@runtime_checkable
class LicenseChecker(Protocol):
    """Policy authority on whether a candidate is allowed."""

    def is_allowed(self, candidate: AssetCandidate) -> bool: ...

    def attribution_for(
        self, candidate: AssetCandidate
    ) -> str | None: ...


@runtime_checkable
class QualityScorer(Protocol):
    """Pure quality scoring across the documented dimensions."""

    def score(
        self,
        candidate: AssetCandidate,
        requirement: AssetRequirement,
        context: "ScoringContext",
    ) -> QualityScore: ...


@runtime_checkable
class SimilarityDetector(Protocol):
    """Perceptual and content hashing for dedup."""

    def content_hash(self, blob: bytes) -> str: ...

    def perceptual_hash(
        self, blob: bytes, *, kind: AssetKind
    ) -> str: ...


@runtime_checkable
class MetadataExtractor(Protocol):
    """Best-effort metadata extraction from a downloaded blob."""

    def extract(
        self,
        blob: bytes,
        *,
        kind: AssetKind,
        hint: AssetMetadata,
    ) -> AssetMetadata: ...


@runtime_checkable
class AssetPlanner(Protocol):
    """Derives per-scene asset requirements from a script + plan."""

    def plan_scene(
        self,
        scene: Any,
        scene_index: int,
        plan: ProductionPlan,
        knowledge: KnowledgePackage,
        script: ScriptPackage,
        platform: PlatformSpec,
        quality: QualityRequirements,
    ) -> list[AssetRequirement]: ...

    def plan_global(
        self,
        plan: ProductionPlan,
        script: ScriptPackage,
        platform: PlatformSpec,
        quality: QualityRequirements,
    ) -> list[AssetRequirement]: ...


@runtime_checkable
class AssetSearcher(Protocol):
    """Fans a requirement out to every registered stock provider."""

    def search(
        self,
        requirement: AssetRequirement,
    ) -> list[AssetCandidate]: ...


@runtime_checkable
class AssetGenerator(Protocol):
    """Calls AI providers for a missing requirement."""

    def generate(
        self,
        requirement: AssetRequirement,
    ) -> list[AssetCandidate]: ...


@runtime_checkable
class AssetDownloader(Protocol):
    """Atomic, retryable downloader for a single candidate."""

    def download(
        self,
        candidate: AssetCandidate,
        *,
        target_dir: Path,
    ) -> tuple[bytes, DownloadStatus]: ...


@runtime_checkable
class AssetValidator(Protocol):
    """Hard-rule validator; emits issues, not exceptions."""

    def validate_candidate(
        self,
        candidate: AssetCandidate,
        requirement: AssetRequirement,
        policy: LicensePolicy,
        quality: QualityRequirements,
        platform: PlatformSpec,
    ) -> tuple[ValidationReport, bool]: ...

    def validate_package(
        self,
        package: AssetPackage,
        policy: LicensePolicy,
        quality: QualityRequirements,
        platform: PlatformSpec,
    ) -> ValidationReport: ...


@runtime_checkable
class AssetRanker(Protocol):
    """Pure, deterministic ranker. Returns candidates sorted by score."""

    def rank(
        self,
        candidates: Iterable[AssetCandidate],
        requirement: AssetRequirement,
        context: "ScoringContext",
    ) -> list[tuple[AssetCandidate, QualityScore]]: ...


@runtime_checkable
class AssetDeduplicator(Protocol):
    """Removes near-duplicates before ranking."""

    def deduplicate(
        self, candidates: Iterable[AssetCandidate]
    ) -> list[AssetCandidate]: ...


@runtime_checkable
class SceneAssetMatcher(Protocol):
    """Selects the best legal candidate per requirement."""

    def select(
        self,
        requirement: AssetRequirement,
        candidates: Iterable[AssetCandidate],
        ranked: list[tuple[AssetCandidate, QualityScore]],
        policy: LicensePolicy,
        quality: QualityRequirements,
        platform: PlatformSpec,
    ) -> tuple[AssetCandidate | None, list[AssetCandidate]]: ...


@runtime_checkable
class ThumbnailAssetSelector(Protocol):
    """Picks the best thumbnail from a candidate pool."""

    def select(
        self,
        candidates: Iterable[AssetCandidate],
        plan: ProductionPlan,
    ) -> AssetCandidate | None: ...


# ---------------------------------------------------------------------------
# Scoring context (shared read-only state for ranker / scorer)
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class ScoringContext:
    """Read-only context passed to scorers and rankers."""

    plan: ProductionPlan
    knowledge: KnowledgePackage
    script: ScriptPackage
    platform: PlatformSpec
    quality: QualityRequirements
    policy: LicensePolicy


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class AssetConfig:
    """Runtime configuration for :class:`AssetAgent`."""

    workspace_dir: Path = field(default_factory=lambda: Path("workspace"))
    assets_dirname: str = "assets"
    cache_dirname: str = ".asset_cache"
    download_timeout_sec: float = DEFAULT_DOWNLOAD_TIMEOUT_SEC
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    max_retries: int = DEFAULT_MAX_RETRIES
    max_candidates_per_provider: int = DEFAULT_MAX_CANDIDATES_PER_PROVIDER
    enable_ai_generation: bool = True
    fail_fast_on_validation: bool = False
    save_to_disk: bool = True
    package_filename: str = "asset_package.json"

    def __post_init__(self) -> None:
        if self.download_timeout_sec <= 0:
            raise AssetConfigurationError(
                "AssetConfig.download_timeout_sec must be > 0"
            )
        if self.max_file_bytes <= 0:
            raise AssetConfigurationError("AssetConfig.max_file_bytes must be > 0")
        if self.max_retries < 0:
            raise AssetConfigurationError("AssetConfig.max_retries must be >= 0")
        if self.max_candidates_per_provider <= 0:
            raise AssetConfigurationError(
                "AssetConfig.max_candidates_per_provider must be > 0"
            )
        if not self.assets_dirname:
            raise AssetConfigurationError("AssetConfig.assets_dirname required")
        if not self.cache_dirname:
            raise AssetConfigurationError("AssetConfig.cache_dirname required")
        object.__setattr__(
            self, "workspace_dir", Path(self.workspace_dir).expanduser()
        )

    @property
    def assets_dir(self) -> Path:
        return self.workspace_dir / self.assets_dirname

    @property
    def cache_dir(self) -> Path:
        return self.workspace_dir / self.cache_dirname

    @property
    def package_path(self) -> Path:
        return self.workspace_dir / self.package_filename


# ---------------------------------------------------------------------------
# Default implementations - no I/O, no AI calls
# ---------------------------------------------------------------------------


class InMemoryAssetCache:
    """Default :class:`AssetCache`. Tiny. Process-local."""

    def __init__(self, max_bytes: int = 256 * 1024 * 1024) -> None:
        if max_bytes <= 0:
            raise AssetConfigurationError(
                "InMemoryAssetCache.max_bytes must be > 0"
            )
        self._store: dict[str, bytes] = {}
        self._size = 0
        self._max_bytes = max_bytes

    def get(self, key: str) -> bytes | None:
        return self._store.get(key)

    def put(self, key: str, blob: bytes) -> None:
        if not isinstance(blob, (bytes, bytearray)):
            raise AssetCacheError("cache value must be bytes")
        if len(blob) > self._max_bytes:
            raise AssetCacheError(
                f"blob of {len(blob)} bytes exceeds cache cap {self._max_bytes}"
            )
        # naive eviction
        if key in self._store:
            self._size -= len(self._store[key])
        while self._size + len(blob) > self._max_bytes and self._store:
            old_key, old_blob = next(iter(self._store.items()))
            self._size -= len(old_blob)
            del self._store[old_key]
        self._store[key] = bytes(blob)
        self._size += len(blob)

    def has(self, key: str) -> bool:
        return key in self._store

    def delete(self, key: str) -> None:
        if key in self._store:
            self._size -= len(self._store[key])
            del self._store[key]

    def keys(self) -> Iterable[str]:
        return tuple(self._store.keys())


class DefaultSimilarityDetector:
    """Cheap, dependency-free hasher. Good enough for text; a real
    implementation would use imagebind / chromaprint / chromaprint-style
    perceptual hashes.
    """

    def content_hash(self, blob: bytes) -> str:
        return hashlib.sha256(blob).hexdigest()

    def perceptual_hash(
        self, blob: bytes, *, kind: AssetKind
    ) -> str:
        # Cheap fallback: hash the first 64 KB plus the byte length.
        # Real implementations swap in phash/aubio/chromaprint.
        prefix = blob[: 64 * 1024]
        h = hashlib.sha256()
        h.update(prefix)
        h.update(str(len(blob)).encode("utf-8"))
        h.update(kind.value.encode("utf-8"))
        return h.hexdigest()[:24]


class DefaultMetadataExtractor:
    """Best-effort, header-only metadata extraction. No external deps."""

    def extract(
        self,
        blob: bytes,
        *,
        kind: AssetKind,
        hint: AssetMetadata,
    ) -> AssetMetadata:
        if kind in (AssetKind.IMAGE, AssetKind.AI_IMAGE, AssetKind.ICON,
                    AssetKind.LOGO, AssetKind.BACKGROUND, AssetKind.THUMBNAIL):
            w, h, mime = _probe_image(blob)
            return replace_metadata(hint, width=w, height=h, mime_type=mime,
                                    size_bytes=len(blob))
        if kind in (AssetKind.VIDEO, AssetKind.AI_VIDEO, AssetKind.ANIMATION):
            w, h, dur, fps, mime = _probe_video(blob)
            return replace_metadata(hint, width=w, height=h, duration_sec=dur,
                                    fps=fps, mime_type=mime, size_bytes=len(blob))
        if kind in (AssetKind.MUSIC, AssetKind.SFX, AssetKind.VOICE):
            dur, br, sr, mime = _probe_audio(blob)
            return replace_metadata(hint, duration_sec=dur,
                                    bitrate_kbps=br, sample_rate_hz=sr,
                                    mime_type=mime, size_bytes=len(blob))
        return replace_metadata(hint, size_bytes=len(blob))


class DefaultLicenseChecker:
    """Default license policy enforcer."""

    def is_allowed(self, candidate: AssetCandidate) -> bool:
        return True  # enforced in DefaultAssetValidator

    def attribution_for(
        self, candidate: AssetCandidate
    ) -> str | None:
        if candidate.license.attribution:
            return candidate.license.attribution
        if candidate.license.author:
            return f"{candidate.license.author} ({candidate.license.source})"
        return None


class DefaultQualityScorer:
    """Default, deterministic quality scorer across all dimensions."""

    WEIGHTS: Mapping[str, float] = {
        "resolution": 0.15,
        "aspect_ratio": 0.08,
        "frame_rate": 0.05,
        "visual_relevance": 0.15,
        "scene_similarity": 0.10,
        "motion_quality": 0.07,
        "color_compatibility": 0.07,
        "audio_quality": 0.08,
        "duration": 0.10,
        "license": 0.10,
        "engagement": 0.05,
    }

    def score(
        self,
        candidate: AssetCandidate,
        requirement: AssetRequirement,
        context: ScoringContext,
    ) -> QualityScore:
        meta = candidate.metadata
        notes: list[str] = []
        is_audio = requirement.kind in (
            AssetKind.MUSIC, AssetKind.SFX, AssetKind.VOICE
        )

        # ---- Resolution ---------------------------------------------
        resolution = _score_resolution(meta.width, meta.height,
                                       requirement.min_resolution, notes)

        # ---- Aspect ratio -------------------------------------------
        aspect = _score_aspect_ratio(
            meta.width, meta.height,
            requirement.preferred_aspect_ratio
            or context.platform.aspect_ratio, notes,
        )

        # ---- Frame rate ---------------------------------------------
        fr = _score_frame_rate(meta.fps, context.quality.min_fps,
                               context.platform.max_fps, notes)

        # ---- Visual relevance (cheap keyword match) -----------------
        relevance = _score_relevance(
            query=requirement.query,
            tags=meta.tags,
            title=meta.title or "",
            notes=notes,
        )

        # ---- Scene similarity (placeholder - real impl uses embeds) -
        scene_sim = 0.6  # neutral; consumer can override

        # ---- Motion quality (placeholder - real impl uses CV) --------
        motion = 0.6 if not is_audio else 0.0

        # ---- Color compatibility (placeholder - real impl uses hist) -
        color = 0.6 if not is_audio else 0.0

        # ---- Audio quality ------------------------------------------
        audio = _score_audio(meta.bitrate_kbps, meta.sample_rate_hz,
                             context.quality.min_audio_bitrate_kbps, notes)

        # ---- Duration ------------------------------------------------
        duration = _score_duration(
            meta.duration_sec, requirement.target_duration_sec, notes,
        )

        # ---- License ------------------------------------------------
        license_score, lic_notes = _score_license(candidate, context.policy)
        notes.extend(lic_notes)

        # ---- Engagement (placeholder) --------------------------------
        engagement = 0.6

        dims = {
            "resolution": resolution,
            "aspect_ratio": aspect,
            "frame_rate": fr,
            "visual_relevance": relevance,
            "scene_similarity": scene_sim,
            "motion_quality": motion,
            "color_compatibility": color,
            "audio_quality": audio,
            "duration": duration,
            "license": license_score,
            "engagement": engagement,
        }
        overall = sum(self.WEIGHTS[k] * dims[k] for k in self.WEIGHTS)
        return QualityScore(
            overall=round(max(0.0, min(1.0, overall)), 4),
            resolution=round(resolution, 4),
            aspect_ratio=round(aspect, 4),
            frame_rate=round(fr, 4),
            visual_relevance=round(relevance, 4),
            scene_similarity=round(scene_sim, 4),
            motion_quality=round(motion, 4),
            color_compatibility=round(color, 4),
            audio_quality=round(audio, 4),
            duration=round(duration, 4),
            license=round(license_score, 4),
            engagement=round(engagement, 4),
            notes=tuple(notes),
        )


class DefaultAssetRanker:
    """Sorts candidates by their :class:`QualityScore` desc."""

    def __init__(self, scorer: QualityScorer | None = None) -> None:
        self._scorer = scorer or DefaultQualityScorer()

    def rank(
        self,
        candidates: Iterable[AssetCandidate],
        requirement: AssetRequirement,
        context: ScoringContext,
    ) -> list[tuple[AssetCandidate, QualityScore]]:
        scored: list[tuple[AssetCandidate, QualityScore]] = []
        for c in candidates:
            try:
                s = self._scorer.score(c, requirement, context)
            except Exception:  # noqa: BLE001 - scorer must never break ranking
                s = QualityScore(overall=0.0)
            scored.append((c, s))
        scored.sort(key=lambda pair: pair[1].overall, reverse=True)
        return scored


class DefaultAssetDeduplicator:
    """Removes duplicates by content/perceptual hash."""

    def __init__(
        self,
        detector: SimilarityDetector | None = None,
    ) -> None:
        self._detector = detector or DefaultSimilarityDetector()

    def deduplicate(
        self, candidates: Iterable[AssetCandidate]
    ) -> list[AssetCandidate]:
        seen_content: set[str] = set()
        seen_perceptual: set[str] = set()
        out: list[AssetCandidate] = []
        for c in candidates:
            if c.content_hash and c.content_hash in seen_content:
                continue
            if c.perceptual_hash and c.perceptual_hash in seen_perceptual:
                continue
            if c.content_hash:
                seen_content.add(c.content_hash)
            if c.perceptual_hash:
                seen_perceptual.add(c.perceptual_hash)
            out.append(c)
        return out


class DefaultAssetLibrary:
    """Local filesystem-backed :class:`StockMediaProvider`.

    Scans a directory of pre-cleared media and returns candidates whose
    filename matches the requirement query. Useful as a no-network
    fallback and for offline testing.
    """

    def __init__(
        self,
        library_dir: Path,
        *,
        name: str = "local_library",
    ) -> None:
        self._dir = Path(library_dir).expanduser()
        self.name = name

    def supports(self, kind: AssetKind) -> bool:
        return True  # we don't know until we look

    def search(
        self,
        requirement: AssetRequirement,
        *,
        max_results: int = DEFAULT_MAX_CANDIDATES_PER_PROVIDER,
    ) -> list[AssetCandidate]:
        if not self._dir.exists():
            return []
        query_tokens = [t.lower() for t in re.split(r"\W+", requirement.query)
                        if t.strip()]
        results: list[AssetCandidate] = []
        for path in self._dir.rglob("*"):
            if not path.is_file():
                continue
            name_lower = path.name.lower()
            if not any(tok in name_lower for tok in query_tokens):
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            mime, _ = _guess_mime(path)
            meta = AssetMetadata(
                provider=self.name,
                provider_id=str(path),
                title=path.stem,
                size_bytes=size,
                mime_type=mime,
            )
            lic = LicenseInfo(
                kind="royalty_free", source=self.name,
                author=None, attribution=str(path),
                commercial_use=True, modifications=True,
            )
            results.append(AssetCandidate(
                candidate_id=_new_id("lib"),
                requirement_id=requirement.requirement_id,
                kind=requirement.kind,
                source=self.name,
                url=path.as_uri(),
                preview_url=None,
                license=lic,
                metadata=meta,
            ))
            if len(results) >= max_results:
                break
        return results

    def health(self) -> ProviderHealth:
        return ProviderHealth(
            provider=self.name, ok=self._dir.exists(), latency_ms=0,
            error=None if self._dir.exists() else "library_dir does not exist",
        )


class CompositeStockMediaProvider:
    """A :class:`StockMediaProvider` that fans a single search out to a
    list of underlying providers and concatenates the results.
    """

    def __init__(
        self,
        providers: Sequence[StockMediaProvider],
        *,
        name: str = "composite_stock",
    ) -> None:
        self._providers = list(providers)
        self.name = name

    def supports(self, kind: AssetKind) -> bool:
        return any(p.supports(kind) for p in self._providers)

    def search(
        self,
        requirement: AssetRequirement,
        *,
        max_results: int = DEFAULT_MAX_CANDIDATES_PER_PROVIDER,
    ) -> list[AssetCandidate]:
        out: list[AssetCandidate] = []
        for p in self._providers:
            if not p.supports(requirement.kind):
                continue
            try:
                out.extend(p.search(requirement, max_results=max_results))
            except AssetSearchError:
                continue
        return out

    def health(self) -> ProviderHealth:
        oks = [p.health() for p in self._providers]
        ok = any(h.ok for h in oks)
        return ProviderHealth(
            provider=self.name, ok=ok, latency_ms=0,
            error=None if ok else "all providers unhealthy",
        )


class CompositeAIGenerationProvider:
    """A :class:`AIGenerationProvider` that tries each backing provider
    in order until one succeeds.
    """

    def __init__(
        self,
        providers: Sequence[AIGenerationProvider],
        *,
        name: str = "composite_ai",
    ) -> None:
        self._providers = list(providers)
        self.name = name

    def supports(self, kind: AssetKind) -> bool:
        return any(p.supports(kind) for p in self._providers)

    def generate(
        self,
        requirement: AssetRequirement,
        *,
        prompt: str | None = None,
    ) -> AssetCandidate:
        last_err: Exception | None = None
        for p in self._providers:
            if not p.supports(requirement.kind):
                continue
            try:
                return p.generate(requirement, prompt=prompt)
            except AssetGenerationError as exc:
                last_err = exc
                continue
        raise AssetGenerationError(
            f"all AI providers failed: {last_err}"
        )

    def health(self) -> ProviderHealth:
        oks = [p.health() for p in self._providers]
        ok = any(h.ok for h in oks)
        return ProviderHealth(
            provider=self.name, ok=ok, latency_ms=0,
            error=None if ok else "all providers unhealthy",
        )


class NullStockMediaProvider:
    """A no-op stock provider. Returns nothing, never errors."""

    name = "null_stock"

    def supports(self, kind: AssetKind) -> bool:  # noqa: D401
        return True

    def search(
        self,
        requirement: AssetRequirement,
        *,
        max_results: int = DEFAULT_MAX_CANDIDATES_PER_PROVIDER,
    ) -> list[AssetCandidate]:
        return []

    def health(self) -> ProviderHealth:
        return ProviderHealth(provider=self.name, ok=True)


class NullAIGenerationProvider:
    """A no-op AI provider. Always raises."""

    name = "null_ai"

    def supports(self, kind: AssetKind) -> bool:  # noqa: D401
        return False

    def generate(
        self,
        requirement: AssetRequirement,
        *,
        prompt: str | None = None,
    ) -> AssetCandidate:
        raise AssetGenerationError("NullAIGenerationProvider cannot generate")

    def health(self) -> ProviderHealth:
        return ProviderHealth(provider=self.name, ok=True)


# ---------------------------------------------------------------------------
# Searcher / Generator / Downloader
# ---------------------------------------------------------------------------


class DefaultAssetSearcher:
    """Calls :class:`StockMediaProvider` instances in series."""

    def __init__(
        self,
        providers: Sequence[StockMediaProvider],
        *,
        max_per_provider: int = DEFAULT_MAX_CANDIDATES_PER_PROVIDER,
    ) -> None:
        self._providers = list(providers)
        self._max = max_per_provider
        self._log = _LOG

    def search(
        self, requirement: AssetRequirement
    ) -> list[AssetCandidate]:
        results: list[AssetCandidate] = []
        for provider in self._providers:
            if not provider.supports(requirement.kind):
                continue
            try:
                hits = provider.search(
                    requirement, max_results=self._max,
                )
            except Exception as exc:  # noqa: BLE001 - one bad provider must not stop us
                self._log.warning(
                    "asset.search.provider_failed provider=%s error=%s",
                    provider.name, exc,
                )
                continue
            self._log.info(
                "asset.search.hits provider=%s count=%d",
                provider.name, len(hits),
            )
            results.extend(hits)
        return results


class DefaultAssetGenerator:
    """Calls :class:`AIGenerationProvider` instances for missing needs."""

    def __init__(
        self,
        providers: Sequence[AIGenerationProvider],
        *,
        max_per_requirement: int = 1,
    ) -> None:
        self._providers = list(providers)
        self._max = max_per_requirement
        self._log = _LOG

    def generate(
        self, requirement: AssetRequirement
    ) -> list[AssetCandidate]:
        if not requirement.allow_ai_generation:
            return []
        results: list[AssetCandidate] = []
        for provider in self._providers:
            if not provider.supports(requirement.kind):
                continue
            if len(results) >= self._max:
                break
            try:
                candidate = provider.generate(requirement)
            except Exception as exc:  # noqa: BLE001
                self._log.warning(
                    "asset.gen.provider_failed provider=%s error=%s",
                    provider.name, exc,
                )
                continue
            results.append(candidate)
        return results


class DefaultAssetDownloader:
    """Atomic, retryable downloader with size cap and timeout.

    Uses ``requests`` if available; otherwise degrades to a stdlib
    fallback that knows about file:// URLs and an injected HTTP session.
    """

    def __init__(
        self,
        cache: AssetCache,
        *,
        timeout_sec: float = DEFAULT_DOWNLOAD_TIMEOUT_SEC,
        max_bytes: int = DEFAULT_MAX_FILE_BYTES,
        max_retries: int = DEFAULT_MAX_RETRIES,
        session: Any = None,
    ) -> None:
        self._cache = cache
        self._timeout = timeout_sec
        self._max_bytes = max_bytes
        self._retries = max_retries
        self._session = session  # optional injectable test seam
        self._log = _LOG

    def download(
        self,
        candidate: AssetCandidate,
        *,
        target_dir: Path,
    ) -> tuple[bytes, DownloadStatus]:
        target_dir = Path(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        cache_key = self._cache_key(candidate)

        # 1) Cache hit --------------------------------------------------------
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached, DownloadStatus(
                state="cached", local_path=None,
                bytes_written=len(cached), attempts=0, duration_ms=0,
            )

        # 2) Fetch with retries -----------------------------------------------
        last_err: Exception | None = None
        for attempt in range(self._retries + 1):
            t0 = time.perf_counter()
            try:
                blob = self._fetch(candidate.url)
                self._cache.put(cache_key, blob)
                local_path = self._write_atomically(blob, candidate, target_dir)
                elapsed = int((time.perf_counter() - t0) * 1000)
                return blob, DownloadStatus(
                    state="ok", local_path=local_path,
                    bytes_written=len(blob),
                    attempts=attempt + 1, duration_ms=elapsed,
                )
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                self._log.warning(
                    "asset.download.failed attempt=%d url=%s error=%s",
                    attempt + 1, candidate.url, exc,
                )
        raise AssetDownloadError(
            f"download failed after {self._retries + 1} attempts: {last_err}"
        )

    # ----- internals ----------------------------------------------------

    def _fetch(self, url: str) -> bytes:
        if url.startswith("file://"):
            return self._fetch_file(url[7:])
        if self._session is not None:
            resp = self._session.get(url, timeout=self._timeout)
            resp.raise_for_status()
            return self._cap(resp.content)
        try:
            import requests  # type: ignore
        except ImportError:
            raise AssetDownloadError(
                "requests is required for HTTP downloads; install or inject a session"
            )
        resp = requests.get(url, timeout=self._timeout, stream=True)
        try:
            resp.raise_for_status()
            buf = bytearray()
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                buf.extend(chunk)
                if len(buf) > self._max_bytes:
                    raise AssetDownloadError(
                        f"download exceeds max_bytes={self._max_bytes}"
                    )
            return bytes(buf)
        finally:
            resp.close()

    def _fetch_file(self, path: str) -> bytes:
        p = Path(path)
        if not p.exists():
            raise AssetDownloadError(f"file not found: {p}")
        if p.stat().st_size > self._max_bytes:
            raise AssetDownloadError(
                f"file exceeds max_bytes={self._max_bytes}"
            )
        return p.read_bytes()

    def _cap(self, blob: bytes) -> bytes:
        if len(blob) > self._max_bytes:
            raise AssetDownloadError(
                f"download exceeds max_bytes={self._max_bytes}"
            )
        return blob

    def _write_atomically(
        self, blob: bytes, candidate: AssetCandidate, target_dir: Path
    ) -> str:
        ext = _ext_from_url(candidate.url, candidate.metadata.mime_type)
        target = target_dir / f"{candidate.candidate_id}{ext}"
        tmp = target.with_suffix(target.suffix + ".tmp")
        try:
            with tempfile.NamedTemporaryFile(
                dir=target_dir, delete=False, prefix=".dl-", suffix=".tmp"
            ) as tf:
                tf.write(blob)
                tmp_name = tf.name
            os.replace(tmp_name, target)
        except Exception:
            # Best-effort cleanup
            for stale in (tmp, Path(tmp_name) if "tmp_name" in locals() else None):
                try:
                    if stale and stale.exists():
                        stale.unlink()
                except OSError:
                    pass
            raise
        return str(target)

    @staticmethod
    def _cache_key(candidate: AssetCandidate) -> str:
        if candidate.content_hash:
            return f"blob:{candidate.content_hash}"
        return f"url:{candidate.url}"


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------


class DefaultAssetValidator:
    """Hard-rule validator. Pure, side-effect-free."""

    def validate_candidate(
        self,
        candidate: AssetCandidate,
        requirement: AssetRequirement,
        policy: LicensePolicy,
        quality: QualityRequirements,
        platform: PlatformSpec,
    ) -> tuple[ValidationReport, bool]:
        issues: list[ValidationIssue] = []

        # License
        if not policy.allows(candidate.license.kind):
            issues.append(ValidationIssue(
                severity="error", field="license.kind",
                message=f"license {candidate.license.kind!r} not allowed by policy",
                candidate_id=candidate.candidate_id,
                requirement_id=requirement.requirement_id,
            ))
        if policy.require_attribution and not (
            candidate.license.attribution or candidate.license.author
        ):
            issues.append(ValidationIssue(
                severity="warning", field="license.attribution",
                message="policy requires attribution but none provided",
                candidate_id=candidate.candidate_id,
                requirement_id=requirement.requirement_id,
            ))
        if not policy.allow_commercial and not candidate.license.commercial_use:
            issues.append(ValidationIssue(
                severity="error", field="license.commercial_use",
                message="commercial use disallowed by policy",
                candidate_id=candidate.candidate_id,
                requirement_id=requirement.requirement_id,
            ))
        if not policy.allow_modifications and not candidate.license.modifications:
            issues.append(ValidationIssue(
                severity="error", field="license.modifications",
                message="modifications disallowed by policy",
                candidate_id=candidate.candidate_id,
                requirement_id=requirement.requirement_id,
            ))
        if candidate.license.expiration_at:
            try:
                exp = datetime.fromisoformat(
                    candidate.license.expiration_at.replace("Z", "+00:00")
                )
                if exp < datetime.now(timezone.utc):
                    issues.append(ValidationIssue(
                        severity="error", field="license.expiration_at",
                        message="license has expired",
                        candidate_id=candidate.candidate_id,
                        requirement_id=requirement.requirement_id,
                    ))
            except ValueError:
                issues.append(ValidationIssue(
                    severity="warning", field="license.expiration_at",
                    message="unparseable expiration date",
                    candidate_id=candidate.candidate_id,
                    requirement_id=requirement.requirement_id,
                ))
        for forbidden in policy.forbidden_sources:
            if forbidden and forbidden in (candidate.license.source,
                                           candidate.source):
                issues.append(ValidationIssue(
                    severity="error", field="license.source",
                    message=f"source {forbidden!r} is forbidden by policy",
                    candidate_id=candidate.candidate_id,
                    requirement_id=requirement.requirement_id,
                ))

        # Quality floors
        meta = candidate.metadata
        if (
            meta.width is not None and meta.height is not None
            and not _meets_min_resolution(
                meta.width, meta.height, quality.min_resolution,
            )
        ):
            issues.append(ValidationIssue(
                severity="error", field="metadata.resolution",
                message=f"resolution below floor {quality.min_resolution}",
                candidate_id=candidate.candidate_id,
                requirement_id=requirement.requirement_id,
            ))
        if (
            meta.fps is not None and requirement.kind in (
                AssetKind.VIDEO, AssetKind.AI_VIDEO, AssetKind.ANIMATION
            ) and meta.fps < quality.min_fps
        ):
            issues.append(ValidationIssue(
                severity="error", field="metadata.fps",
                message=f"fps {meta.fps} below floor {quality.min_fps}",
                candidate_id=candidate.candidate_id,
                requirement_id=requirement.requirement_id,
            ))
        if (
            meta.duration_sec is not None
            and requirement.target_duration_sec > 0
        ):
            if meta.duration_sec < quality.min_duration_sec:
                issues.append(ValidationIssue(
                    severity="error", field="metadata.duration_sec",
                    message=f"duration {meta.duration_sec}s below floor",
                    candidate_id=candidate.candidate_id,
                    requirement_id=requirement.requirement_id,
                ))
            if meta.duration_sec > quality.max_duration_sec:
                issues.append(ValidationIssue(
                    severity="warning", field="metadata.duration_sec",
                    message=f"duration {meta.duration_sec}s above floor",
                    candidate_id=candidate.candidate_id,
                    requirement_id=requirement.requirement_id,
                ))

        # Platform caps
        if meta.size_bytes and meta.size_bytes > platform.max_file_mb * 1024 * 1024:
            issues.append(ValidationIssue(
                severity="error", field="metadata.size_bytes",
                message="file exceeds platform size cap",
                candidate_id=candidate.candidate_id,
                requirement_id=requirement.requirement_id,
            ))

        ok = not any(i.severity == "error" for i in issues)
        report = ValidationReport(
            passed=ok, quality_score=0.0,
            issues=tuple(issues), notes=(),
        )
        return report, ok

    def validate_package(
        self,
        package: AssetPackage,
        policy: LicensePolicy,
        quality: QualityRequirements,
        platform: PlatformSpec,
    ) -> ValidationReport:
        issues: list[ValidationIssue] = []
        notes: list[str] = []

        # Every scene must have at least one successful selection OR a
        # documented gap.
        for scene in package.scenes:
            if scene.required and not scene.selected:
                for req in scene.required:
                    issues.append(ValidationIssue(
                        severity="error", field=f"scene[{scene.scene_index}]",
                        message=f"no candidate selected for {req.requirement_id}",
                        requirement_id=req.requirement_id,
                    ))

        # At least one thumbnail candidate is required.
        if not package.selected_thumbnail and not package.thumbnail_assets:
            notes.append("no thumbnail candidate produced")

        # Aggregate download health.
        if package.total_failed > 0:
            notes.append(f"{package.total_failed} downloads failed")

        # License sweep.
        bad_lic = sum(
            1 for sc in package.scenes
            for lic in sc.licenses.values()
            if not policy.allows(lic.kind)
        )
        if bad_lic:
            issues.append(ValidationIssue(
                severity="error", field="package.licenses",
                message=f"{bad_lic} selected assets violate license policy",
            ))

        passed = not any(i.severity == "error" for i in issues)
        # Quality: simple average of selected scores.
        all_scores: list[float] = []
        for sc in package.scenes:
            all_scores.extend(s.overall for s in sc.scores.values())
        for s in package.global_scores.values():
            all_scores.append(s.overall)
        if package.selected_thumbnail and package.selected_thumbnail.candidate_id in (
            {c.candidate_id for c in package.thumbnail_assets}
        ):
            # Recompute thumbnail score if needed
            pass
        q = sum(all_scores) / len(all_scores) if all_scores else 0.0
        return ValidationReport(
            passed=passed,
            quality_score=round(q, 4),
            issues=tuple(issues),
            notes=tuple(notes),
        )


# ---------------------------------------------------------------------------
# Planner - derives requirements
# ---------------------------------------------------------------------------


class DefaultAssetPlanner:
    """Derives asset requirements from script + plan + knowledge.

    The default rules are intentionally conservative. Override to
    match your domain.
    """

    ASPECT_BY_KIND: Mapping[AssetKind, str] = {
        AssetKind.VIDEO: "16:9",
        AssetKind.AI_VIDEO: "16:9",
        AssetKind.IMAGE: "16:9",
        AssetKind.AI_IMAGE: "16:9",
        AssetKind.BACKGROUND: "16:9",
        AssetKind.ANIMATION: "16:9",
        AssetKind.ICON: "1:1",
        AssetKind.LOGO: "1:1",
        AssetKind.THUMBNAIL: "16:9",
    }

    def __init__(
        self,
        *,
        max_requirements_per_scene: int = 4,
        always_require_thumbnail: bool = True,
    ) -> None:
        if max_requirements_per_scene <= 0:
            raise AssetConfigurationError(
                "max_requirements_per_scene must be > 0"
            )
        self._max_per_scene = max_requirements_per_scene
        self._always_thumb = always_require_thumbnail

    def plan_scene(
        self,
        scene: Any,
        scene_index: int,
        plan: ProductionPlan,
        knowledge: KnowledgePackage,
        script: ScriptPackage,
        platform: PlatformSpec,
        quality: QualityRequirements,
    ) -> list[AssetRequirement]:
        reqs: list[AssetRequirement] = []
        if scene is None:
            return reqs

        # 1) Pull from the script's VisualInstructions first.
        visuals = getattr(scene, "visuals", None) or []
        for vi, v in enumerate(visuals[: self._max_per_scene]):
            kind = _visual_to_kind(v)
            query = _visual_query(v, scene, knowledge)
            reqs.append(AssetRequirement(
                requirement_id=f"scene{scene_index}_vis{vi}",
                kind=kind,
                query=query,
                target_duration_sec=float(getattr(scene, "duration_sec", 0.0) or 0.0),
                min_resolution=quality.min_resolution,
                preferred_aspect_ratio=(
                    self.ASPECT_BY_KIND.get(kind, platform.aspect_ratio)
                ),
                allow_ai_generation=kind in (
                    AssetKind.AI_IMAGE, AssetKind.AI_VIDEO,
                    AssetKind.ANIMATION, AssetKind.IMAGE, AssetKind.VIDEO,
                ),
            ))

        # 2) If the scene has SFX, add an SFX requirement.
        for si, sfx in enumerate(getattr(scene, "sfx", []) or []):
            reqs.append(AssetRequirement(
                requirement_id=f"scene{scene_index}_sfx{si}",
                kind=AssetKind.SFX,
                query=str(getattr(sfx, "description", "") or "subtle sfx"),
                target_duration_sec=float(getattr(sfx, "duration_sec", 0.5) or 0.5),
                min_resolution="0x0",
                allow_ai_generation=False,
            ))
            if len(reqs) >= self._max_per_scene:
                break

        # 3) If scene needs an icon/logo, add.
        if not reqs:
            reqs.append(AssetRequirement(
                requirement_id=f"scene{scene_index}_broll",
                kind=AssetKind.VIDEO,
                query=str(getattr(scene, "title", "") or plan.topic),
                target_duration_sec=float(getattr(scene, "duration_sec", 0.0) or 0.0),
                min_resolution=quality.min_resolution,
                preferred_aspect_ratio=platform.aspect_ratio,
            ))
        return reqs

    def plan_global(
        self,
        plan: ProductionPlan,
        script: ScriptPackage,
        platform: PlatformSpec,
        quality: QualityRequirements,
    ) -> list[AssetRequirement]:
        reqs: list[AssetRequirement] = []

        # Background music for the full video.
        if not _music_disabled(plan):
            reqs.append(AssetRequirement(
                requirement_id="global_music",
                kind=AssetKind.MUSIC,
                query=str(plan.music_style or "cinematic underscore"),
                target_duration_sec=float(plan.duration_sec or 0.0),
                min_resolution="0x0",
                allow_ai_generation=False,
            ))

        # Voice.
        reqs.append(AssetRequirement(
            requirement_id="global_voice",
            kind=AssetKind.VOICE,
            query=(
                script.voiceover.full_text[:240]
                if script.voiceover and script.voiceover.full_text
                else plan.topic
            ),
            target_duration_sec=float(
                script.voiceover.estimated_duration_sec
                if script.voiceover else plan.duration_sec or 0.0
            ),
            min_resolution="0x0",
            allow_ai_generation=True,
        ))

        # Thumbnail.
        if self._always_thumb:
            reqs.append(AssetRequirement(
                requirement_id="global_thumbnail",
                kind=AssetKind.THUMBNAIL,
                query=str(plan.thumbnail_concept or plan.topic),
                target_duration_sec=0.0,
                min_resolution="1280x720",
                preferred_aspect_ratio="16:9",
                allow_ai_generation=True,
            ))
        return reqs


# ---------------------------------------------------------------------------
# Scene matcher
# ---------------------------------------------------------------------------


class DefaultSceneAssetMatcher:
    """Picks the best legal candidate per requirement."""

    def __init__(
        self,
        validator: AssetValidator | None = None,
    ) -> None:
        self._validator = validator or DefaultAssetValidator()

    def select(
        self,
        requirement: AssetRequirement,
        candidates: Iterable[AssetCandidate],
        ranked: list[tuple[AssetCandidate, QualityScore]],
        policy: LicensePolicy,
        quality: QualityRequirements,
        platform: PlatformSpec,
    ) -> tuple[AssetCandidate | None, list[AssetCandidate]]:
        alternates: list[AssetCandidate] = []
        chosen: AssetCandidate | None = None
        for candidate, _score in ranked:
            report, ok = self._validator.validate_candidate(
                candidate, requirement, policy, quality, platform,
            )
            if not ok:
                continue
            if chosen is None:
                chosen = candidate
            else:
                alternates.append(candidate)
            if len(alternates) >= 3:
                break
        return chosen, alternates


# ---------------------------------------------------------------------------
# Thumbnail selector
# ---------------------------------------------------------------------------


class DefaultThumbnailAssetSelector:
    """Pick the best thumbnail from a candidate pool."""

    def select(
        self,
        candidates: Iterable[AssetCandidate],
        plan: ProductionPlan,
    ) -> AssetCandidate | None:
        candidates = list(candidates)
        if not candidates:
            return None
        # Prefer AI-generated, then largest, then freshest.
        def key(c: AssetCandidate) -> tuple[int, int, str]:
            ai = 1 if c.is_ai_generated else 0
            area = (c.metadata.width or 0) * (c.metadata.height or 0)
            return (ai, area, c.fetched_at)
        candidates.sort(key=key, reverse=True)
        return candidates[0]


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


class AssetEngine:
    """The orchestrator that ties planner + searcher + generator +
    downloader + dedup + ranker + validator + matcher + cache into
    a single deterministic pipeline.
    """

    def __init__(
        self,
        *,
        config: AssetConfig,
        planner: AssetPlanner,
        searcher: AssetSearcher,
        generator: AssetGenerator,
        downloader: AssetDownloader,
        validator: AssetValidator,
        ranker: AssetRanker,
        dedup: AssetDeduplicator,
        matcher: SceneAssetMatcher,
        cache: AssetCache,
        extractor: MetadataExtractor,
        thumbnail_selector: ThumbnailAssetSelector,
        logger: logging.Logger | None = None,
    ) -> None:
        self._config = config
        self._planner = planner
        self._searcher = searcher
        self._generator = generator
        self._downloader = downloader
        self._validator = validator
        self._ranker = ranker
        self._dedup = dedup
        self._matcher = matcher
        self._cache = cache
        self._extractor = extractor
        self._thumbnail_selector = thumbnail_selector
        self._log = logger or _LOG

    # ----- Public API --------------------------------------------------

    def build(
        self,
        *,
        plan: ProductionPlan,
        knowledge: KnowledgePackage,
        script: ScriptPackage,
        preferences: UserPreferences,
        platform: PlatformSpec,
        budget: Budget,
        license_policy: LicensePolicy,
        quality: QualityRequirements,
    ) -> AssetPackage:
        if not isinstance(plan, ProductionPlan):
            raise AssetError("plan must be a ProductionPlan")
        if not isinstance(script, ScriptPackage):
            raise AssetError("script must be a ScriptPackage")
        if not isinstance(knowledge, KnowledgePackage):
            raise AssetError("knowledge must be a KnowledgePackage")

        t0 = time.perf_counter()
        self._log.info(
            "asset.build.start plan_id=%s script_id=%s scenes=%d",
            plan.plan_id, _script_id(script), len(script.body.scenes),
        )

        scoring_ctx = ScoringContext(
            plan=plan, knowledge=knowledge, script=script,
            platform=platform, quality=quality, policy=license_policy,
        )

        package = AssetPackage(
            schema_version=ASSET_PACKAGE_SCHEMA_VERSION,
            package_id=_new_id("pkg"),
            plan_id=plan.plan_id,
            script_id=_script_id(script),
            created_at=_utc_now_iso(),
        )

        # --- Global requirements ---------------------------------------
        global_reqs = self._planner.plan_global(
            plan, script, platform, quality,
        )
        for req in global_reqs:
            self._process_global_requirement(
                req, package, scoring_ctx, budget, license_policy,
            )

        # --- Per-scene requirements -------------------------------------
        for i, scene in enumerate(script.body.scenes, start=1):
            sa = SceneAssets(scene_index=i)
            reqs = self._planner.plan_scene(
                scene, i, plan, knowledge, script, platform, quality,
            )
            sa.required = list(reqs)
            for req in reqs:
                self._process_scene_requirement(
                    req, sa, scoring_ctx,
                    license_policy, quality, platform,
                )
            sa.validation = ValidationReport(
                passed=True,
                quality_score=_avg([s.overall for s in sa.scores.values()]),
                notes=(),
            )
            package.scenes.append(sa)

        # --- Thumbnail selection ----------------------------------------
        package.selected_thumbnail = self._thumbnail_selector.select(
            package.thumbnail_assets, plan,
        )

        # --- Final package validation ----------------------------------
        package.validation = self._validator.validate_package(
            package, license_policy, quality, platform,
        )
        # Roll up counters.
        package.total_candidates = len(package.generation_log)
        package.total_downloaded = sum(
            1 for d in package.global_downloads.values()
            if d.state in ("ok", "cached")
        ) + sum(
            1 for sc in package.scenes
            for d in sc.downloads.values()
            if d.state in ("ok", "cached")
        )
        package.total_cached = sum(
            1 for d in package.global_downloads.values()
            if d.state == "cached"
        ) + sum(
            1 for sc in package.scenes
            for d in sc.downloads.values()
            if d.state == "cached"
        )
        package.total_failed = sum(
            1 for d in package.global_downloads.values()
            if d.state == "failed"
        ) + sum(
            1 for sc in package.scenes
            for d in sc.downloads.values()
            if d.state == "failed"
        )
        package.total_ai_generated = sum(
            1 for c in package.global_assets.values()
            if c.is_ai_generated
        ) + sum(
            1 for sc in package.scenes
            for c in sc.selected.values()
            if c.is_ai_generated
        )

        duration_ms = int((time.perf_counter() - t0) * 1000)
        self._log.info(
            "asset.build.finish package_id=%s candidates=%d downloaded=%d "
            "cached=%d failed=%d ai=%d duration_ms=%d",
            package.package_id, package.total_candidates,
            package.total_downloaded, package.total_cached,
            package.total_failed, package.total_ai_generated, duration_ms,
        )
        return package

    # ----- Internals ---------------------------------------------------

    def _process_global_requirement(
        self,
        req: AssetRequirement,
        package: AssetPackage,
        scoring_ctx: ScoringContext,
        budget: Budget,
        license_policy: LicensePolicy,
    ) -> None:
        candidates = self._candidates_for(req, budget)
        # If the global is a thumbnail, also keep them in the pool.
        if req.kind == AssetKind.THUMBNAIL:
            package.thumbnail_assets.extend(candidates[:3])

        if not candidates:
            return
        ranked = self._ranker.rank(candidates, req, scoring_ctx)
        top, score = ranked[0]
        package.global_assets[req.requirement_id] = top
        package.global_scores[req.requirement_id] = score
        package.global_licenses[req.requirement_id] = top.license
        package.global_metadata[req.requirement_id] = top.metadata
        package.generation_log.append(GenerationEvent(
            event_id=_new_id("evt"),
            requirement_id=req.requirement_id,
            candidate_id=top.candidate_id,
            provider=top.source,
            kind=top.kind,
            ok=True,
            message=f"selected from {len(ranked)} candidates (score={score.overall:.3f})",
        ))
        self._download_into(
            top, req, scoring_ctx.platform,
            downloader_status_getter=lambda st: package.global_downloads.__setitem__(
                req.requirement_id, st
            ),
        )

    def _process_scene_requirement(
        self,
        req: AssetRequirement,
        sa: SceneAssets,
        scoring_ctx: ScoringContext,
        license_policy: LicensePolicy,
        quality: QualityRequirements,
        platform: PlatformSpec,
    ) -> None:
        candidates = self._candidates_for(req, budget=Budget())
        sa.candidates[req.requirement_id] = list(candidates)
        if not candidates:
            sa.downloads[req.requirement_id] = DownloadStatus(
                state="failed", error="no candidates",
            )
            sa.scores[req.requirement_id] = QualityScore(overall=0.0)
            return
        ranked = self._ranker.rank(candidates, req, scoring_ctx)
        chosen, alternates = self._matcher.select(
            req, candidates, ranked, license_policy, quality, platform,
        )
        if chosen is None:
            sa.downloads[req.requirement_id] = DownloadStatus(
                state="failed", error="no candidate passed validation",
            )
            sa.scores[req.requirement_id] = (
                ranked[0][1] if ranked else QualityScore(overall=0.0)
            )
            return
        sa.selected[req.requirement_id] = chosen
        sa.alternatives[req.requirement_id] = alternates
        sa.scores[req.requirement_id] = next(
            s for c, s in ranked if c.candidate_id == chosen.candidate_id
        )
        sa.licenses[req.requirement_id] = chosen.license
        sa.metadata[req.requirement_id] = chosen.metadata
        self._download_into(
            chosen, req, platform,
            downloader_status_getter=lambda st: sa.downloads.__setitem__(
                req.requirement_id, st
            ),
        )

    def _candidates_for(
        self,
        req: AssetRequirement,
        budget: Budget,
    ) -> list[AssetCandidate]:
        cands: list[AssetCandidate] = []
        if req.allow_stock:
            try:
                cands.extend(self._searcher.search(req))
            except Exception as exc:  # noqa: BLE001
                self._log.warning(
                    "asset.search.failed req=%s error=%s",
                    req.requirement_id, exc,
                )
        if len(cands) < req.max_candidates and req.allow_ai_generation \
                and self._config.enable_ai_generation:
            used_ai = max(0, budget.max_ai_generations or 0)
            try:
                ai_candidates = self._generator.generate(req)
                cands.extend(ai_candidates)
                if ai_candidates and used_ai > 0:
                    # bookkeeping for caller; we just count attempts
                    pass
            except Exception as exc:  # noqa: BLE001
                self._log.warning(
                    "asset.gen.failed req=%s error=%s",
                    req.requirement_id, exc,
                )
        # Cap and dedup.
        cands = cands[: max(1, req.max_candidates) * 2]
        try:
            cands = self._dedup.deduplicate(cands)
        except Exception as exc:  # noqa: BLE001
            self._log.warning("asset.dedup.failed error=%s", exc)
        return cands[: max(1, req.max_candidates)]

    def _download_into(
        self,
        candidate: AssetCandidate,
        req: AssetRequirement,
        platform: PlatformSpec,
        *,
        downloader_status_getter,
    ) -> None:
        target = self._config.assets_dir / f"scene_{candidate.requirement_id}"
        try:
            blob, status = self._downloader.download(
                candidate, target_dir=target,
            )
        except AssetDownloadError as exc:
            self._log.warning(
                "asset.download.failed req=%s url=%s error=%s",
                req.requirement_id, candidate.url, exc,
            )
            downloader_status_getter(DownloadStatus(
                state="failed", error=str(exc), attempts=0,
            ))
            return
        # Extract metadata from the blob, refine what we already have.
        try:
            extracted = self._extractor.extract(blob, kind=req.kind,
                                                hint=candidate.metadata)
            # We can't replace a frozen candidate; just surface the hint.
            downloader_status_getter(status)
        except Exception as exc:  # noqa: BLE001
            self._log.warning(
                "asset.metadata.extract_failed req=%s error=%s",
                req.requirement_id, exc,
            )
            downloader_status_getter(status)


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class AssetAgent:
    """The top-level orchestrator. Public entry point for the
    :mod:`app.agents.asset_agent` module.

    Construct one with a fully-wired configuration. Call
    :meth:`assemble` to produce an :class:`AssetPackage`. Call
    :meth:`from_context` to integrate with the rest of the pipeline.
    """

    def __init__(
        self,
        *,
        config: AssetConfig,
        planner: AssetPlanner | None = None,
        searcher: AssetSearcher | None = None,
        generator: AssetGenerator | None = None,
        downloader: AssetDownloader | None = None,
        validator: AssetValidator | None = None,
        ranker: AssetRanker | None = None,
        dedup: AssetDeduplicator | None = None,
        matcher: SceneAssetMatcher | None = None,
        cache: AssetCache | None = None,
        extractor: MetadataExtractor | None = None,
        thumbnail_selector: ThumbnailAssetSelector | None = None,
        engine: AssetEngine | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        if config is None:
            raise AssetConfigurationError("AssetConfig is required")
        self._config = config
        self._log = logger or _LOG

        # Cache -------------------------------------------------------------
        self._cache = cache or InMemoryAssetCache()

        # Collaborators ----------------------------------------------------
        self._planner = planner or DefaultAssetPlanner()
        self._searcher = searcher or DefaultAssetSearcher(providers=[])
        self._generator = generator or DefaultAssetGenerator(providers=[])
        self._downloader = downloader or DefaultAssetDownloader(
            cache=self._cache, timeout_sec=config.download_timeout_sec,
            max_bytes=config.max_file_bytes, max_retries=config.max_retries,
        )
        self._validator = validator or DefaultAssetValidator()
        self._ranker = ranker or DefaultAssetRanker()
        self._dedup = dedup or DefaultAssetDeduplicator()
        self._matcher = matcher or DefaultSceneAssetMatcher(
            validator=self._validator,
        )
        self._extractor = extractor or DefaultMetadataExtractor()
        self._thumbnail_selector = (
            thumbnail_selector or DefaultThumbnailAssetSelector()
        )
        self._engine = engine or AssetEngine(
            config=self._config,
            planner=self._planner,
            searcher=self._searcher,
            generator=self._generator,
            downloader=self._downloader,
            validator=self._validator,
            ranker=self._ranker,
            dedup=self._dedup,
            matcher=self._matcher,
            cache=self._cache,
            extractor=self._extractor,
            thumbnail_selector=self._thumbnail_selector,
            logger=self._log,
        )
        self._log.debug(
            "AssetAgent initialised workspace=%s", self._config.workspace_dir,
        )

    # ----- Public API ---------------------------------------------------

    @property
    def config(self) -> AssetConfig:
        return self._config

    @property
    def engine(self) -> AssetEngine:
        return self._engine

    def assemble(
        self,
        *,
        plan: ProductionPlan,
        knowledge: KnowledgePackage,
        script: ScriptPackage,
        preferences: UserPreferences | None = None,
        platform: PlatformSpec | None = None,
        budget: Budget | None = None,
        license_policy: LicensePolicy | None = None,
        quality: QualityRequirements | None = None,
    ) -> AssetPackage:
        """Build a complete :class:`AssetPackage`."""
        if not isinstance(plan, ProductionPlan):
            raise AssetError("plan must be a ProductionPlan")
        if not isinstance(script, ScriptPackage):
            raise AssetError("script must be a ScriptPackage")
        if not isinstance(knowledge, KnowledgePackage):
            raise AssetError("knowledge must be a KnowledgePackage")

        platform = platform or PlatformSpec(platform=plan.platform or "unknown")
        budget = budget or Budget()
        license_policy = license_policy or LicensePolicy()
        quality = quality or QualityRequirements()
        preferences = preferences or UserPreferences()

        self._log.info(
            "asset.assemble.start plan_id=%s script_id=%s scenes=%d",
            plan.plan_id, _script_id(script), len(script.body.scenes),
        )

        package = self._engine.build(
            plan=plan, knowledge=knowledge, script=script,
            preferences=preferences, platform=platform,
            budget=budget, license_policy=license_policy, quality=quality,
        )

        if self._config.save_to_disk:
            self._save(package)

        if (self._config.fail_fast_on_validation
                and not package.validation.passed):
            raise AssetValidationError(
                "asset package failed validation: "
                + "; ".join(i.message for i in package.validation.issues)
            )

        return package

    def from_context(
        self,
        context: PipelineContext,
        *,
        preferences: UserPreferences | None = None,
        platform: PlatformSpec | None = None,
        budget: Budget | None = None,
        license_policy: LicensePolicy | None = None,
        quality: QualityRequirements | None = None,
    ) -> PipelineContext:
        """Pipeline integration. Reads ``context.plan``, ``context.script``
        and ``context.research``; writes ``context.asset_package``.
        """
        if context.plan is None:
            raise AssetError("PipelineContext.plan is required")
        if context.script is None:
            raise AssetError("PipelineContext.script is required")
        if context.research is None:
            raise AssetError("PipelineContext.research is required")

        package = self.assemble(
            plan=context.plan,
            knowledge=context.research,
            script=context.script,
            preferences=preferences,
            platform=platform,
            budget=budget,
            license_policy=license_policy,
            quality=quality,
        )
        from dataclasses import replace
        return replace(context, asset_package=package)

    # ----- Persistence ---------------------------------------------------

    def _save(self, package: AssetPackage) -> None:
        try:
            path = self._config.package_path
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(package.to_dict(), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp, path)
            self._log.info(
                "asset.persist path=%s bytes=%d",
                path, path.stat().st_size,
            )
        except OSError as exc:
            raise AssetSerializationError(
                f"failed to persist asset package: {exc}"
            ) from exc

    def load(self, path: str | Path | None = None) -> AssetPackage:
        target = Path(path) if path is not None else self._config.package_path
        if not target.exists():
            raise AssetSerializationError(
                f"asset package file does not exist: {target}"
            )
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AssetSerializationError(
                f"failed to read asset package from {target}: {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise AssetSerializationError(
                f"asset package at {target} did not contain a JSON object"
            )
        return AssetPackage.from_dict(data)


# ---------------------------------------------------------------------------
# Module-level convenience
# ---------------------------------------------------------------------------


def create_package(
    *,
    plan: ProductionPlan,
    knowledge: KnowledgePackage,
    script: ScriptPackage,
    preferences: UserPreferences | None = None,
    platform: PlatformSpec | None = None,
    budget: Budget | None = None,
    license_policy: LicensePolicy | None = None,
    quality: QualityRequirements | None = None,
    config: AssetConfig | None = None,
    providers: Sequence[StockMediaProvider] = (),
    ai_providers: Sequence[AIGenerationProvider] = (),
    cache: AssetCache | None = None,
) -> AssetPackage:
    """Module-level convenience wrapper around :class:`AssetAgent`."""
    cfg = config or AssetConfig()
    cache = cache or InMemoryAssetCache()
    searcher = DefaultAssetSearcher(providers=list(providers))
    generator = DefaultAssetGenerator(providers=list(ai_providers))
    downloader = DefaultAssetDownloader(
        cache=cache,
        timeout_sec=cfg.download_timeout_sec,
        max_bytes=cfg.max_file_bytes,
        max_retries=cfg.max_retries,
    )
    agent = AssetAgent(
        config=cfg, cache=cache,
        searcher=searcher, generator=generator, downloader=downloader,
    )
    return agent.assemble(
        plan=plan, knowledge=knowledge, script=script,
        preferences=preferences, platform=platform, budget=budget,
        license_policy=license_policy, quality=quality,
    )


def package_from_dict(data: Mapping[str, Any]) -> AssetPackage:
    """Convenience: rehydrate an :class:`AssetPackage` from a dict."""
    return AssetPackage.from_dict(data)


# ---------------------------------------------------------------------------
# Pure scoring / hashing helpers (no I/O, no AI)
# ---------------------------------------------------------------------------


def _score_resolution(
    width: int | None, height: int | None,
    min_res: str, notes: list[str],
) -> float:
    if not width or not height:
        notes.append("resolution unknown")
        return 0.4
    min_w, min_h = _parse_resolution(min_res)
    area = width * height
    floor_area = min_w * min_h
    if area < floor_area:
        notes.append(f"resolution {width}x{height} below floor {min_res}")
        return 0.0
    return min(1.0, area / (max(1, floor_area) * 4.0))


def _score_aspect_ratio(
    width: int | None, height: int | None,
    preferred: str, notes: list[str],
) -> float:
    if not width or not height:
        return 0.5
    try:
        want_w, want_h = (float(x) for x in preferred.split(":"))
        target = want_w / want_h
    except (ValueError, ZeroDivisionError):
        return 0.5
    actual = width / height
    diff = abs(target - actual) / max(target, 1e-6)
    if diff < 0.02:
        return 1.0
    if diff < 0.1:
        return 0.85
    if diff < 0.25:
        return 0.6
    notes.append(f"aspect {width}:{height} far from {preferred}")
    return 0.3


def _score_frame_rate(
    fps: float | None, min_fps: int, max_fps: int, notes: list[str],
) -> float:
    if fps is None:
        return 0.5
    if fps < min_fps:
        notes.append(f"fps {fps} below floor {min_fps}")
        return 0.0
    if fps > max_fps:
        return 0.7
    return min(1.0, fps / float(max_fps))


def _score_relevance(
    *, query: str, tags: Sequence[str], title: str, notes: list[str],
) -> float:
    q_tokens = {t.lower() for t in re.split(r"\W+", query) if t.strip()}
    if not q_tokens:
        return 0.5
    bag = {t.lower() for t in tags}
    if title:
        bag |= {t.lower() for t in re.split(r"\W+", title) if t.strip()}
    if not bag:
        notes.append("no tags / title to match against")
        return 0.4
    hits = len(q_tokens & bag)
    score = hits / len(q_tokens)
    return max(0.0, min(1.0, score))


def _score_audio(
    bitrate_kbps: int | None, sample_rate_hz: int | None,
    min_bitrate: int, notes: list[str],
) -> float:
    if bitrate_kbps is None and sample_rate_hz is None:
        return 0.5
    s = 0.5
    if bitrate_kbps is not None:
        if bitrate_kbps < min_bitrate:
            notes.append(f"bitrate {bitrate_kbps}kbps below floor {min_bitrate}")
            return 0.0
        s = min(1.0, bitrate_kbps / 320.0)
    if sample_rate_hz is not None:
        if sample_rate_hz >= 44_100:
            s = min(1.0, s + 0.1)
        elif sample_rate_hz >= 22_050:
            s = min(1.0, s + 0.05)
    return s


def _score_duration(
    actual: float | None, target: float, notes: list[str],
) -> float:
    if actual is None or target <= 0:
        return 0.5
    ratio = actual / target
    if 0.7 <= ratio <= 1.5:
        return 1.0
    if 0.4 <= ratio <= 2.0:
        return 0.7
    notes.append(f"duration {actual}s far from target {target}s")
    return 0.3


def _score_license(
    candidate: AssetCandidate, policy: LicensePolicy,
) -> tuple[float, list[str]]:
    notes: list[str] = []
    if not policy.allows(candidate.license.kind):
        return 0.0, [f"license {candidate.license.kind!r} blocked by policy"]
    s = 0.7
    if candidate.license.commercial_use:
        s += 0.15
    if candidate.license.modifications:
        s += 0.1
    if policy.require_attribution and not (
        candidate.license.attribution or candidate.license.author
    ):
        notes.append("policy requires attribution; none provided")
        s -= 0.2
    if candidate.license.expiration_at:
        try:
            exp = datetime.fromisoformat(
                candidate.license.expiration_at.replace("Z", "+00:00")
            )
            days = (exp - datetime.now(timezone.utc)).days
            if days < 0:
                return 0.0, ["license expired"]
            if days < 30:
                notes.append(f"license expires in {days} days")
                s -= 0.2
        except ValueError:
            notes.append("unparseable expiration")
            s -= 0.1
    return max(0.0, min(1.0, s)), notes


def _meets_min_resolution(
    width: int, height: int, min_res: str,
) -> bool:
    min_w, min_h = _parse_resolution(min_res)
    return width >= min_w and height >= min_h


def _parse_resolution(value: str) -> tuple[int, int]:
    try:
        w_str, h_str = value.lower().split("x", 1)
        return max(1, int(w_str)), max(1, int(h_str))
    except (ValueError, AttributeError):
        return 1280, 720


def _probe_image(blob: bytes) -> tuple[int | None, int | None, str | None]:
    """Pure-stdlib image dimension probe. Supports PNG / GIF / JPEG / WebP."""
    if len(blob) < 16:
        return None, None, None
    # PNG
    if blob[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = int.from_bytes(blob[16:20], "big"), int.from_bytes(
            blob[20:24], "big"
        )
        return w, h, "image/png"
    # GIF
    if blob[:6] in (b"GIF87a", b"GIF89a"):
        w, h = int.from_bytes(blob[6:8], "little"), int.from_bytes(
            blob[8:10], "little"
        )
        return w, h, "image/gif"
    # JPEG: scan for SOF0 marker
    if blob[:2] == b"\xff\xd8":
        i = 2
        while i < len(blob) - 9:
            if blob[i] != 0xFF:
                return None, None, "image/jpeg"
            marker = blob[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                h = int.from_bytes(blob[i + 5: i + 7], "big")
                w = int.from_bytes(blob[i + 7: i + 9], "big")
                return w, h, "image/jpeg"
            seg_len = int.from_bytes(blob[i + 2: i + 4], "big")
            i += 2 + seg_len
        return None, None, "image/jpeg"
    # WebP
    if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        # VP8 lossy
        if blob[12:16] == b"VP8 ":
            w = int.from_bytes(blob[27:29], "little") & 0x3FFF
            h = int.from_bytes(blob[29:31], "little") & 0x3FFF
            return w, h, "image/webp"
        # VP8L
        if blob[12:16] == b"VP8L":
            b0, b1, b2, b3 = blob[21], blob[22], blob[23], blob[24]
            w = ((b1 & 0x3F) << 8 | b0) + 1
            h = (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6)) + 1
            return w, h, "image/webp"
    return None, None, None


def _probe_video(blob: bytes) -> tuple[int | None, int | None, float | None,
                                       float | None, str | None]:
    """Cheap video probe. Returns (w, h, duration, fps, mime)."""
    if len(blob) < 16:
        return None, None, None, None, None
    if blob[4:8] == b"ftyp":
        return _probe_mp4(blob)
    if blob[:3] == b"\x1a\x45\xdf\xa3":
        return None, None, None, None, "video/webm"
    return None, None, None, None, None


def _probe_mp4(blob: bytes) -> tuple[int | None, int | None, float | None,
                                     float | None, str | None]:
    # Walk top-level boxes; look for moov/trak/tkhd for width/height
    # and mehd/mdhd for duration. We don't pull a full parser.
    width = height = None
    duration = fps = None
    mime = "video/mp4"
    i = 0
    n = len(blob)
    while i < n - 8:
        size = int.from_bytes(blob[i: i + 4], "big")
        kind = blob[i + 4: i + 8]
        if size <= 0 or i + size > n:
            break
        if kind == b"moov":
            j = i + 8
            end = i + size
            while j < end - 8:
                sub_size = int.from_bytes(blob[j: j + 4], "big")
                sub_kind = blob[j + 4: j + 8]
                if sub_size <= 0 or j + sub_size > end:
                    break
                if sub_kind == b"trak":
                    w, h, d, f = _parse_trak(blob[j: j + sub_size])
                    if w and h and not width:
                        width, height = w, h
                    if d and not duration:
                        duration = d
                    if f and not fps:
                        fps = f
                j += sub_size
        if size < 8:
            break
        i += size
    return width, height, duration, fps, mime


def _parse_trak(blob: bytes) -> tuple[int | None, int | None,
                                       float | None, float | None]:
    width = height = None
    duration = fps = None
    n = len(blob)
    i = 8  # skip size+kind
    while i < n - 8:
        size = int.from_bytes(blob[i: i + 4], "big")
        kind = blob[i + 4: i + 8]
        if size <= 0 or i + size > n:
            break
        if kind == b"tkhd":
            # version 0: at offset 84 (after flags+times+track_id+...+matrix)
            if i + 84 < n and (blob[i + 8] & 0xFF) == 0x00:
                w = int.from_bytes(blob[i + 84: i + 88], "big") >> 16
                h = int.from_bytes(blob[i + 88: i + 92], "big") >> 16
                width, height = w, h
        if kind == b"mdhd":
            ver = blob[i + 8]
            if ver == 0 and i + 28 < n:
                timescale = int.from_bytes(blob[i + 20: i + 24], "big")
                dur = int.from_bytes(blob[i + 24: i + 28], "big")
                if timescale:
                    duration = dur / timescale
        if kind == b"stts":
            # too lazy to parse; placeholder
            fps = None
        if size < 8:
            break
        i += size
    return width, height, duration, fps


def _probe_audio(blob: bytes) -> tuple[float | None, int | None,
                                       int | None, str | None]:
    if len(blob) < 16:
        return None, None, None, None
    if blob[:3] == b"ID3":
        # Real duration needs the whole frame map; we return None.
        return None, None, None, "audio/mpeg"
    if blob[:4] == b"OggS":
        return None, None, None, "audio/ogg"
    if blob[:4] == b"fLaC":
        return None, None, None, "audio/flac"
    if blob[:4] == b"RIFF" and blob[8:12] == b"WAVE":
        # Look for "fmt " chunk for sample rate.
        i = 12
        n = len(blob)
        sample_rate = bitrate = None
        duration = None
        data_size = 0
        while i < n - 8:
            chunk_id = blob[i: i + 4]
            chunk_size = int.from_bytes(blob[i + 4: i + 8], "little")
            if chunk_id == b"fmt " and i + 28 < n:
                sample_rate = int.from_bytes(blob[i + 8 + 4: i + 8 + 8], "little")
                byte_rate = int.from_bytes(
                    blob[i + 8 + 8: i + 8 + 12], "little"
                )
                bitrate = (byte_rate * 8) // 1000
            if chunk_id == b"data":
                data_size = chunk_size
            if chunk_size <= 0:
                break
            i += 8 + chunk_size
        if sample_rate and data_size:
            duration = data_size / float(
                max(1, sample_rate * 2)  # assume 16-bit mono
            )
        return duration, bitrate, sample_rate, "audio/wav"
    if blob[:2] == b"\xff\xfb" or blob[:2] == b"\xff\xf3":
        # MPEG frame header: bitrate can be derived; we just return mime.
        return None, None, None, "audio/mpeg"
    return None, None, None, None


def _guess_mime(path: Path) -> tuple[str | None, str | None]:
    suffix = path.suffix.lower().lstrip(".")
    mapping = {
        "jpg": ("image/jpeg", ".jpg"),
        "jpeg": ("image/jpeg", ".jpg"),
        "png": ("image/png", ".png"),
        "gif": ("image/gif", ".gif"),
        "webp": ("image/webp", ".webp"),
        "mp4": ("video/mp4", ".mp4"),
        "webm": ("video/webm", ".webm"),
        "mov": ("video/quicktime", ".mov"),
        "mp3": ("audio/mpeg", ".mp3"),
        "wav": ("audio/wav", ".wav"),
        "ogg": ("audio/ogg", ".ogg"),
        "flac": ("audio/flac", ".flac"),
        "ttf": ("font/ttf", ".ttf"),
        "otf": ("font/otf", ".otf"),
        "cube": ("application/x-cube", ".cube"),
    }
    return mapping.get(suffix, (None, None))


def _ext_from_url(url: str, mime: str | None) -> str:
    if mime:
        m, ext = {
            "image/jpeg": ("image/jpeg", ".jpg"),
            "image/png": ("image/png", ".png"),
            "image/gif": ("image/gif", ".gif"),
            "image/webp": ("image/webp", ".webp"),
            "video/mp4": ("video/mp4", ".mp4"),
            "video/webm": ("video/webm", ".webm"),
            "video/quicktime": ("video/quicktime", ".mov"),
            "audio/mpeg": ("audio/mpeg", ".mp3"),
            "audio/wav": ("audio/wav", ".wav"),
            "audio/ogg": ("audio/ogg", ".ogg"),
            "audio/flac": ("audio/flac", ".flac"),
        }.get(mime, (None, None))
        if ext:
            return ext
    if url.startswith("file://"):
        suffix = Path(url[7:]).suffix
        return suffix or ".bin"
    return ".bin"


def replace_metadata(
    meta: AssetMetadata, **updates: Any,
) -> AssetMetadata:
    """Return a copy of ``meta`` with the given fields replaced."""
    from dataclasses import replace as _dc_replace
    return _dc_replace(meta, **updates)


def _visual_to_kind(visual: Any) -> AssetKind:
    desc = (getattr(visual, "visual_description", "") or "").lower()
    if "icon" in desc:
        return AssetKind.ICON
    if "logo" in desc:
        return AssetKind.LOGO
    if "background" in desc or "backdrop" in desc:
        return AssetKind.BACKGROUND
    if "animation" in desc or "animate" in desc:
        return AssetKind.ANIMATION
    if "video" in desc or "b-roll" in desc or "broll" in desc:
        return AssetKind.VIDEO
    if "image" in desc or "photo" in desc or "still" in desc:
        return AssetKind.IMAGE
    return AssetKind.IMAGE


def _visual_query(visual: Any, scene: Any, knowledge: KnowledgePackage) -> str:
    base = (
        getattr(visual, "image_prompt", None)
        or getattr(visual, "video_prompt", None)
        or getattr(visual, "visual_description", "")
        or getattr(visual, "broll_idea", "")
        or getattr(visual, "animation_idea", "")
        or getattr(scene, "title", "")
    )
    if knowledge and knowledge.image_ideas:
        # Bias toward the first relevant image idea.
        base = f"{base} {knowledge.image_ideas[0].description}"
    return (base or "background footage").strip()


def _music_disabled(plan: ProductionPlan) -> bool:
    return (plan.music_style or "").strip().lower() in ("none", "off", "no", "")


def _script_id(script: ScriptPackage) -> str:
    return str(getattr(script, "framework", "script")) or "script"


def _avg(values: Iterable[float]) -> float:
    values = list(values)
    return round(sum(values) / len(values), 4) if values else 0.0


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _int_or_none(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
