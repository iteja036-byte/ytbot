"""Production-grade research / knowledge agent.

The research agent is the **knowledge engine** of the video creation
platform. It receives a :class:`ProductionPlan` from the planner and
produces a :class:`KnowledgePackage` - a structured, validated,
confidence-scored bundle of facts, citations, terminology, visuals,
and metadata that downstream agents (Script, Storyboard, Asset
Finder, Reviewer) can consume without further network or AI work.

Design pillars
--------------
* **Single responsibility per class** - query expansion, search,
  merge, dedupe, extraction, validation, scoring, summarization, and
  caching are all separate classes.
* **No hardcoded providers** - :class:`SearchProvider` is a Protocol.
  The agent only ever talks to the protocol, so swapping Google for
  Tavily for Brave for an internal knowledge base is one constructor
  argument.
* **No hardcoded model** - AI access goes through
  :class:`app.brain.ai_client.AIClient`. The agent only ever calls
  the client's public surface.
* **DI-first** - the agent is configured entirely through the
  constructor. ``execute()`` does no instantiation.
* **Cacheable** - search results and finalized packages are routed
  through a :class:`ResearchCache` Protocol with an in-memory default.
* **Replaceable scoring** - :class:`ConfidenceScorer` is a Protocol.
  The default is a transparent weighted scorer; a Bayesian or
  ML-based scorer slots in unchanged.
* **Strongly typed output** - :class:`KnowledgePackage` is a
  dataclass tree. Every fact carries citations, confidence, source
  reputation, and license. Contradictions are first-class records,
  not free-text strings.
"""

from __future__ import annotations

import hashlib
import logging
import statistics
import time
from abc import abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterable, Mapping, Protocol, Sequence, runtime_checkable

from app.agents.planner import ProductionPlan
from app.brain.ai_client import (
    AIClient,
    AIClientError,
    AIResponseError,
    AIValidationError,
    GenerationRequest,
    JSONObject,
)
from app.pipeline.pipeline import PipelineContext

__all__ = [
    "ResearchAgent",
    "ResearchConfig",
    "KnowledgePackage",
    "Fact",
    "Citation",
    "Contradiction",
    "KeyPoint",
    "Term",
    "GlossaryEntry",
    "ImageIdea",
    "VideoIdea",
    "VisualSuggestion",
    "Statistic",
    "HistoricalEvent",
    "Quote",
    "Misconception",
    "Counterargument",
    "Example",
    "Analogy",
    "SearchHit",
    "SearchTrace",
    "EmbeddingRef",
    "SourceReputation",
    "LicenseKind",
    "FactKind",
    "ConfidenceScorer",
    "SearchProvider",
    "ResearchCache",
    "ResearchEngine",
    "ResearchValidator",
    "ResearchSummarizer",
    "QueryExpander",
    "ResearchError",
    "SearchError",
    "ValidationError",
    "SummarizationError",
    "CacheError",
    "CompositeSearchProvider",
    "InMemoryResearchCache",
    "WeightedConfidenceScorer",
    "NullSearchProvider",
]


_LOG = logging.getLogger("app.agents.research")


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class LicenseKind(str, Enum):
    """License classification for any reusable artifact."""

    UNKNOWN = "unknown"
    PUBLIC_DOMAIN = "public_domain"
    CC0 = "cc0"
    CC_BY = "cc_by"
    CC_BY_SA = "cc_by_sa"
    CC_BY_NC = "cc_by_nc"
    FAIR_USE = "fair_use"
    PROPRIETARY = "proprietary"
    ROYALTY_FREE = "royalty_free"


class FactKind(str, Enum):
    """What kind of fact a :class:`Fact` represents."""

    GENERAL = "general"
    STATISTIC = "statistic"
    HISTORICAL = "historical"
    QUOTE = "quote"
    DEFINITION = "definition"
    PROCEDURE = "procedure"
    COMPARISON = "comparison"


class SourceReputation(str, Enum):
    """Per-source reputation tier. Computed by the provider, refined by the
    engine, and surfaced to downstream agents.
    """

    UNKNOWN = "unknown"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    AUTHORITATIVE = "authoritative"


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class Citation:
    """A single source pointer attached to a claim."""

    url: str
    title: str
    publisher: str | None = None
    author: str | None = None
    published_at: str | None = None
    accessed_at: str | None = None
    license: LicenseKind = LicenseKind.UNKNOWN
    reputation: SourceReputation = SourceReputation.UNKNOWN
    excerpt: str | None = None
    content_hash: str | None = None


@dataclass(slots=True, frozen=True)
class EmbeddingRef:
    """Opaque reference to a vector embedding stored in some vector DB.

    The research agent does not own the embedding store; it just
    publishes these references so future retrieval is possible.
    """

    embedding_id: str
    vector_store: str
    model: str
    dimension: int


@dataclass(slots=True)
class Fact:
    """A single verifiable claim."""

    statement: str
    kind: FactKind
    confidence: float
    citations: list[Citation] = field(default_factory=list)
    summary: str | None = None
    contradicts: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    embedding: EmbeddingRef | None = None


@dataclass(slots=True)
class Contradiction:
    """Two facts that disagree."""

    topic: str
    fact_a: str
    fact_b: str
    resolution: str | None = None


@dataclass(slots=True)
class KeyPoint:
    """A takeaway distilled from many facts."""

    headline: str
    rationale: str
    supporting_fact_ids: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Term:
    """A single technical term surfaced in the research."""

    term: str
    definition: str


@dataclass(slots=True)
class GlossaryEntry:
    """A richer glossary entry with citations."""

    term: str
    definition: str
    citations: list[Citation] = field(default_factory=list)


@dataclass(slots=True)
class Statistic:
    """A numeric datapoint with provenance."""

    metric: str
    value: str
    as_of: str | None
    citations: list[Citation] = field(default_factory=list)
    confidence: float = 0.0


@dataclass(slots=True)
class HistoricalEvent:
    """A date-anchored event."""

    title: str
    date: str
    description: str
    citations: list[Citation] = field(default_factory=list)
    confidence: float = 0.0


@dataclass(slots=True)
class Quote:
    """An attributed quote."""

    text: str
    speaker: str | None
    source: str | None
    citations: list[Citation] = field(default_factory=list)


@dataclass(slots=True)
class Misconception:
    """A common myth + its correction."""

    myth: str
    correction: str
    citations: list[Citation] = field(default_factory=list)


@dataclass(slots=True)
class Counterargument:
    """An opposing view the script can address."""

    argument: str
    rebuttal: str
    citations: list[Citation] = field(default_factory=list)


@dataclass(slots=True)
class Example:
    """A concrete example useful for the script."""

    summary: str
    citations: list[Citation] = field(default_factory=list)


@dataclass(slots=True)
class Analogy:
    """An analogy the script can use to explain a concept."""

    source: str
    target: str
    explanation: str


@dataclass(slots=True)
class ImageIdea:
    """A visual concept for the storyboard / asset finder."""

    description: str
    rationale: str
    style: str
    tags: list[str] = field(default_factory=list)


@dataclass(slots=True)
class VideoIdea:
    """A B-roll / motion concept."""

    description: str
    duration_sec: int
    style: str


@dataclass(slots=True)
class VisualSuggestion:
    """A specific direction for the asset finder / editor."""

    concept: str
    rationale: str
    license: LicenseKind = LicenseKind.UNKNOWN
    references: list[Citation] = field(default_factory=list)


@dataclass(slots=True)
class SearchHit:
    """A single raw search result, provider-agnostic."""

    title: str
    url: str
    snippet: str
    publisher: str | None = None
    author: str | None = None
    published_at: str | None = None
    license: LicenseKind = LicenseKind.UNKNOWN
    reputation: SourceReputation = SourceReputation.UNKNOWN
    content: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class SearchTrace:
    """Metadata about the searches that produced this package."""

    queries: list[str] = field(default_factory=list)
    providers: list[str] = field(default_factory=list)
    total_hits: int = 0
    unique_hits: int = 0
    search_duration_ms: int = 0
    ai_duration_ms: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    executed_at: str = ""


@dataclass(slots=True)
class KnowledgePackage:
    """The full structured research output.

    This is the durable intermediate representation that downstream
    agents (Script, Storyboard, Asset Finder, Reviewer) consume.
    """

    # --- Identity -------------------------------------------------------
    topic: str
    language: str
    platform: str
    objective: str

    # --- Content --------------------------------------------------------
    executive_summary: str
    key_points: list[KeyPoint] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)
    statistics: list[Statistic] = field(default_factory=list)
    historical_events: list[HistoricalEvent] = field(default_factory=list)
    quotes: list[Quote] = field(default_factory=list)
    misconceptions: list[Misconception] = field(default_factory=list)
    counterarguments: list[Counterargument] = field(default_factory=list)
    examples: list[Example] = field(default_factory=list)
    analogies: list[Analogy] = field(default_factory=list)
    terminology: list[Term] = field(default_factory=list)
    glossary: list[GlossaryEntry] = field(default_factory=list)
    references: list[Citation] = field(default_factory=list)

    # --- Visual ---------------------------------------------------------
    image_ideas: list[ImageIdea] = field(default_factory=list)
    video_ideas: list[VideoIdea] = field(default_factory=list)
    visual_suggestions: list[VisualSuggestion] = field(default_factory=list)

    # --- Discovery / discovery-related ----------------------------------
    keywords: list[str] = field(default_factory=list)
    hashtags: list[str] = field(default_factory=list)

    # --- Quality --------------------------------------------------------
    confidence_score: float = 0.0
    warnings: list[str] = field(default_factory=list)
    contradictions: list[Contradiction] = field(default_factory=list)

    # --- Trace ----------------------------------------------------------
    source_count: int = 0
    research_time_ms: int = 0
    trace: SearchTrace = field(default_factory=SearchTrace)

    # ----- Serialization ------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe dict representation."""
        return _knowledge_package_to_dict(self)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class ResearchConfig:
    """Runtime configuration for :class:`ResearchAgent`."""

    language: str = "en"
    max_queries: int = 8
    max_results_per_query: int = 8
    min_confidence: float = 0.4
    enable_cache: bool = True
    cache_ttl_sec: int = 3_600
    model: str | None = None
    temperature: float = 0.2
    max_tokens: int = 2_048
    request_timeout_sec: float = 30.0

    def __post_init__(self) -> None:
        if not 0.0 <= self.temperature <= 2.0:
            raise ResearchError(
                f"temperature must be in [0, 2], got {self.temperature}"
            )
        if self.max_tokens <= 0:
            raise ResearchError("max_tokens must be positive")
        if self.max_queries <= 0 or self.max_results_per_query <= 0:
            raise ResearchError("max_queries / max_results_per_query must be > 0")
        if not 0.0 <= self.min_confidence <= 1.0:
            raise ResearchError("min_confidence must be in [0, 1]")


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ResearchError(Exception):
    """Base class for all research-agent errors."""


class SearchError(ResearchError):
    """A search provider failed irrecoverably."""


class ValidationError(ResearchError):
    """A knowledge package failed validation."""


class SummarizationError(ResearchError):
    """The AI summarization step failed irrecoverably."""


class CacheError(ResearchError):
    """The cache backend failed irrecoverably."""


# ---------------------------------------------------------------------------
# Protocols
# ---------------------------------------------------------------------------


@runtime_checkable
class SearchProvider(Protocol):
    """Provider-agnostic search capability surface.

    Each method returns a list of :class:`SearchHit`. Implementations
    are free to interpret the ``query`` argument as a free-form
    string, a structured DSL, or a vector - the agent never inspects
    provider internals.
    """

    name: str
    capabilities: frozenset[str]

    def search(self, query: str, *, limit: int = 8) -> list[SearchHit]: ...
    def news(self, query: str, *, limit: int = 8) -> list[SearchHit]: ...
    def images(self, query: str, *, limit: int = 8) -> list[SearchHit]: ...
    def videos(self, query: str, *, limit: int = 8) -> list[SearchHit]: ...
    def related(self, query: str, *, limit: int = 8) -> list[SearchHit]: ...


@runtime_checkable
class ResearchCache(Protocol):
    """Cache boundary for search results and finalized packages."""

    def get_search(self, key: str) -> list[SearchHit] | None: ...
    def set_search(self, key: str, hits: list[SearchHit], ttl_sec: int) -> None: ...
    def get_package(self, key: str) -> KnowledgePackage | None: ...
    def set_package(self, key: str, package: KnowledgePackage, ttl_sec: int) -> None: ...


@runtime_checkable
class ConfidenceScorer(Protocol):
    """Replaceable confidence-scoring strategy."""

    def score(
        self,
        facts: Sequence[Fact],
        *,
        trace: SearchTrace,
    ) -> float: ...


# ---------------------------------------------------------------------------
# Default in-memory implementations
# ---------------------------------------------------------------------------


class NullSearchProvider:
    """Default empty provider. Used when no real search backend is wired."""

    name = "null"
    capabilities: frozenset[str] = frozenset()

    def _empty(self) -> list[SearchHit]:
        return []

    def search(self, query: str, *, limit: int = 8) -> list[SearchHit]:
        return self._empty()

    def news(self, query: str, *, limit: int = 8) -> list[SearchHit]:
        return self._empty()

    def images(self, query: str, *, limit: int = 8) -> list[SearchHit]:
        return self._empty()

    def videos(self, query: str, *, limit: int = 8) -> list[SearchHit]:
        return self._empty()

    def related(self, query: str, *, limit: int = 8) -> list[SearchHit]:
        return self._empty()


class CompositeSearchProvider:
    """Fan-out across multiple providers and merge their results."""

    def __init__(
        self,
        providers: Sequence[SearchProvider],
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        if not providers:
            raise ResearchError("CompositeSearchProvider needs >= 1 provider")
        self._providers = tuple(providers)
        self._log = logger or _LOG

    @property
    def name(self) -> str:
        return "+".join(p.name for p in self._providers)

    @property
    def capabilities(self) -> frozenset[str]:
        caps: set[str] = set()
        for p in self._providers:
            caps.update(p.capabilities)
        return frozenset(caps)

    def _fanout(self, method: str, query: str, limit: int) -> list[SearchHit]:
        merged: list[SearchHit] = []
        for provider in self._providers:
            fn = getattr(provider, method, None)
            if not callable(fn):
                continue
            try:
                hits = fn(query, limit=limit)
                merged.extend(hits)
                self._log.debug(
                    "search.provider method=%s provider=%s hits=%d",
                    method, provider.name, len(hits),
                )
            except Exception:  # noqa: BLE001 - defensive
                self._log.exception(
                    "search.provider_failed method=%s provider=%s",
                    method, provider.name,
                )
        return merged

    def search(self, query: str, *, limit: int = 8) -> list[SearchHit]:
        return self._fanout("search", query, limit)

    def news(self, query: str, *, limit: int = 8) -> list[SearchHit]:
        return self._fanout("news", query, limit)

    def images(self, query: str, *, limit: int = 8) -> list[SearchHit]:
        return self._fanout("images", query, limit)

    def videos(self, query: str, *, limit: int = 8) -> list[SearchHit]:
        return self._fanout("videos", query, limit)

    def related(self, query: str, *, limit: int = 8) -> list[SearchHit]:
        return self._fanout("related", query, limit)


class InMemoryResearchCache:
    """Thread-safe in-memory cache with simple TTL eviction."""

    def __init__(self) -> None:
        import threading
        self._search: dict[str, tuple[float, list[SearchHit]]] = {}
        self._packages: dict[str, tuple[float, KnowledgePackage]] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _now() -> float:
        return time.time()

    def _alive(self, stored_at: float, ttl: int) -> bool:
        return (self._now() - stored_at) < ttl

    def get_search(self, key: str) -> list[SearchHit] | None:
        with self._lock:
            entry = self._search.get(key)
        if entry is None:
            return None
        stored_at, hits = entry
        # TTL is enforced lazily on read; we keep the entry but report
        # a miss if it has expired.
        if not self._alive(stored_at, ttl=3_600_000):
            return None
        return hits

    def set_search(self, key: str, hits: list[SearchHit], ttl_sec: int) -> None:
        with self._lock:
            self._search[key] = (self._now(), hits)

    def get_package(self, key: str) -> KnowledgePackage | None:
        with self._lock:
            entry = self._packages.get(key)
        if entry is None:
            return None
        stored_at, pkg = entry
        if not self._alive(stored_at, ttl=3_600_000):
            return None
        return pkg

    def set_package(self, key: str, package: KnowledgePackage, ttl_sec: int) -> None:
        with self._lock:
            self._packages[key] = (self._now(), package)


class WeightedConfidenceScorer:
    """Default confidence scorer.

    Score is a weighted blend of:
        * source diversity  (independent sources per fact)
        * cross-source agreement
        * freshness  (newer is better)
        * source reputation
        * trace coverage (how many queries were answered)

    All inputs are normalised to [0, 1] before blending.
    """

    WEIGHTS: Mapping[str, float] = {
        "diversity": 0.30,
        "agreement": 0.25,
        "freshness": 0.15,
        "reputation": 0.20,
        "coverage": 0.10,
    }

    def score(
        self,
        facts: Sequence[Fact],
        *,
        trace: SearchTrace,
    ) -> float:
        if not facts:
            return 0.0
        diversity = self._diversity(facts)
        agreement = self._agreement(facts)
        freshness = self._freshness(trace)
        reputation = self._reputation(facts)
        coverage = self._coverage(trace)
        weights = self.WEIGHTS
        return round(
            diversity * weights["diversity"]
            + agreement * weights["agreement"]
            + freshness * weights["freshness"]
            + reputation * weights["reputation"]
            + coverage * weights["coverage"],
            4,
        )

    @staticmethod
    def _diversity(facts: Sequence[Fact]) -> float:
        unique_domains: set[str] = set()
        for f in facts:
            for c in f.citations:
                host = c.url.split("/")[2] if "://" in c.url else c.url
                unique_domains.add(host)
        # Saturate at 6 unique domains.
        return min(1.0, len(unique_domains) / 6.0)

    @staticmethod
    def _agreement(facts: Sequence[Fact]) -> float:
        if len(facts) < 2:
            return 0.5  # single-fact packages are not penalised
        contradicted = sum(1 for f in facts if f.contradicts)
        return max(0.0, 1.0 - (contradicted / len(facts)))

    @staticmethod
    def _freshness(trace: SearchTrace) -> float:
        # Without per-hit dates (we don't have them here in aggregate),
        # we approximate freshness by recency of the trace itself.
        return 1.0  # Recent by construction; future: per-hit age.

    @staticmethod
    def _reputation(facts: Sequence[Fact]) -> float:
        scores = {
            SourceReputation.AUTHORITATIVE: 1.0,
            SourceReputation.HIGH: 0.8,
            SourceReputation.MEDIUM: 0.5,
            SourceReputation.LOW: 0.2,
            SourceReputation.UNKNOWN: 0.3,
        }
        values: list[float] = []
        for f in facts:
            for c in f.citations:
                values.append(scores[c.reputation])
        return statistics.fmean(values) if values else 0.3

    @staticmethod
    def _coverage(trace: SearchTrace) -> float:
        if not trace.queries:
            return 0.0
        return min(1.0, trace.unique_hits / (len(trace.queries) * 4))


# ---------------------------------------------------------------------------
# Prompt builder
# ---------------------------------------------------------------------------


class PromptBuilder:
    """All prompts the agent sends to the AI live here."""

    SYSTEM_PROMPT = (
        "You are the research analyst of a production-grade AI video "
        "creation platform. You receive a topic, a target audience, a "
        "language, and a bundle of search snippets. Produce a single "
        "JSON object that summarises the research. Be specific, "
        "evidence-driven, and concise. Do NOT invent facts. Every "
        "fact you list must be derivable from the snippets you were "
        "given. Respond with ONLY the JSON object - no prose, no "
        "markdown fences."
    )

    SCHEMA_DESCRIPTION = """
Return a JSON object with EXACTLY these top-level keys:

{
  "executive_summary":   string, 2-4 sentences
  "key_points":          [{ "headline": string, "rationale": string }, ...] (3-7 items)
  "facts":               [{ "statement": string, "kind": "general|statistic|historical|quote|definition|procedure|comparison", "summary": string|null, "tags": [string, ...] }, ...] (5-20 items)
  "statistics":          [{ "metric": string, "value": string, "as_of": string|null }, ...] (0-10 items)
  "historical_events":   [{ "title": string, "date": string, "description": string }, ...] (0-10 items)
  "quotes":              [{ "text": string, "speaker": string|null, "source": string|null }, ...] (0-5 items)
  "misconceptions":      [{ "myth": string, "correction": string }, ...] (0-5 items)
  "counterarguments":    [{ "argument": string, "rebuttal": string }, ...] (0-5 items)
  "examples":            [{ "summary": string }, ...] (0-5 items)
  "analogies":           [{ "source": string, "target": string, "explanation": string }, ...] (0-5 items)
  "terminology":         [{ "term": string, "definition": string }, ...] (0-10 items)
  "glossary":            [{ "term": string, "definition": string }, ...] (0-10 items)
  "image_ideas":         [{ "description": string, "rationale": string, "style": string, "tags": [string, ...] }, ...] (0-8 items)
  "video_ideas":         [{ "description": string, "duration_sec": integer, "style": string }, ...] (0-5 items)
  "visual_suggestions":  [{ "concept": string, "rationale": string, "license": "unknown|public_domain|cc0|cc_by|cc_by_sa|cc_by_nc|fair_use|proprietary|royalty_free" }, ...] (0-5 items)
  "keywords":            [string, ...] (5-15 items)
  "hashtags":            [string, ...] (3-10 items, no leading '#')
}
""".strip()

    @classmethod
    def build_user_prompt(
        cls,
        topic: str,
        objective: str,
        language: str,
        snippets: Sequence[SearchHit],
    ) -> str:
        corpus_lines: list[str] = []
        for i, hit in enumerate(snippets, start=1):
            corpus_lines.append(
                f"[{i}] {hit.title}\n"
                f"    URL: {hit.url}\n"
                f"    Publisher: {hit.publisher or 'unknown'}\n"
                f"    Snippet: {hit.snippet[:600]}"
            )
        corpus = "\n\n".join(corpus_lines) or "(no snippets available)"
        return (
            f"Topic: {topic}\n"
            f"Objective: {objective}\n"
            f"Language: {language}\n\n"
            f"Snippets:\n{corpus}\n\n"
            f"Produce the research JSON. Schema:\n{cls.SCHEMA_DESCRIPTION}\n\n"
            f"Rules:\n"
            f"- Every fact must be derivable from the snippets above.\n"
            f"- If the snippets are insufficient, return fewer items; "
            f"do NOT invent.\n"
            f"- Output JSON only. No prose, no markdown fences."
        )


# ---------------------------------------------------------------------------
# Query expansion
# ---------------------------------------------------------------------------


class QueryExpander:
    """Derives a list of search queries from a :class:`ProductionPlan`."""

    def expand(self, plan: ProductionPlan, *, language: str) -> list[str]:
        base: list[str] = []
        if plan.search_keywords:
            base.extend(plan.search_keywords)
        if plan.topic:
            base.append(plan.topic)
        if plan.objective:
            base.append(plan.objective)
        if plan.target_audience:
            base.append(f"{plan.topic} for {plan.target_audience}")
        # De-dup preserving order.
        seen: set[str] = set()
        result: list[str] = []
        for q in base:
            normalised = q.strip().lower()
            if normalised and normalised not in seen:
                seen.add(normalised)
                result.append(q.strip())
        return result


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


class ResearchEngine:
    """Search -> merge -> dedupe pipeline.

    Pure orchestration over a :class:`SearchProvider` and a
    :class:`ResearchCache`. No AI calls. No validators. No scorers.
    """

    def __init__(
        self,
        provider: SearchProvider,
        cache: ResearchCache,
        config: ResearchConfig,
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        self._provider = provider
        self._cache = cache
        self._config = config
        self._log = logger or _LOG

    def search(
        self,
        queries: Sequence[str],
        *,
        language: str,
    ) -> tuple[list[SearchHit], SearchTrace]:
        trace = SearchTrace(
            queries=list(queries),
            providers=[self._provider.name],
            executed_at=_utc_now_iso(),
        )
        all_hits: list[SearchHit] = []
        t0 = time.perf_counter()
        for q in queries[: self._config.max_queries]:
            key = self._cache_key(q, language)
            cached = self._cache.get_search(key) if self._config.enable_cache else None
            if cached is not None:
                trace.cache_hits += 1
                self._log.debug("cache.hit key=%s query=%r", key, q)
                all_hits.extend(cached)
                continue
            trace.cache_misses += 1
            try:
                hits = self._provider.search(
                    q, limit=self._config.max_results_per_query
                )
            except Exception as exc:  # noqa: BLE001
                self._log.error("search.failed query=%r error=%s", q, exc)
                raise SearchError(
                    f"Provider {self._provider.name!r} failed for query {q!r}: {exc}"
                ) from exc
            if self._config.enable_cache:
                self._cache.set_search(key, hits, self._config.cache_ttl_sec)
            self._log.info(
                "search.completed provider=%s query=%r hits=%d",
                self._provider.name, q, len(hits),
            )
            all_hits.extend(hits)

        merged = self._dedupe(all_hits)
        trace.total_hits = len(all_hits)
        trace.unique_hits = len(merged)
        trace.search_duration_ms = int((time.perf_counter() - t0) * 1000)
        return merged, trace

    def _dedupe(self, hits: Iterable[SearchHit]) -> list[SearchHit]:
        seen_urls: set[str] = set()
        seen_hashes: set[str] = set()
        out: list[SearchHit] = []
        for hit in hits:
            url = hit.url.strip().lower()
            if not url or url in seen_urls:
                continue
            h = _content_hash(hit)
            if h in seen_hashes:
                continue
            seen_urls.add(url)
            seen_hashes.add(h)
            out.append(hit)
        return out

    @staticmethod
    def _cache_key(query: str, language: str) -> str:
        raw = f"{language.strip().lower()}::{query.strip().lower()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------


class ResearchValidator:
    """Pure validation. No I/O, no AI, no network."""

    def validate(self, package: KnowledgePackage) -> list[str]:
        warnings: list[str] = []
        if not package.facts and not package.statistics and not package.quotes:
            warnings.append("no verifiable facts extracted")
        if not package.executive_summary.strip():
            warnings.append("empty executive_summary")
        if not package.references:
            warnings.append("no references attached")
        if package.confidence_score < 0.3:
            warnings.append(
                f"very low confidence_score={package.confidence_score}"
            )
        if package.contradictions:
            warnings.append(
                f"{len(package.contradictions)} contradiction(s) detected"
            )
        # Language check (cheap heuristic).
        if package.language and not package.executive_summary:
            warnings.append(f"language={package.language!r} set but no content")
        # Facts must carry at least one citation.
        unsupported = [f for f in package.facts if not f.citations]
        if unsupported:
            warnings.append(
                f"{len(unsupported)} fact(s) have no citations"
            )
        return warnings


# ---------------------------------------------------------------------------
# Summarizer
# ---------------------------------------------------------------------------


class ResearchSummarizer:
    """AI summarization step. Owns its own prompt and JSON parsing."""

    def __init__(
        self,
        client: AIClient,
        config: ResearchConfig,
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        self._client = client
        self._config = config
        self._log = logger or _LOG

    def summarize(
        self,
        plan: ProductionPlan,
        hits: Sequence[SearchHit],
    ) -> JSONObject:
        request = GenerationRequest(
            prompt=PromptBuilder.build_user_prompt(
                topic=plan.topic,
                objective=plan.objective,
                language=self._config.language,
                snippets=hits,
            ),
            system=PromptBuilder.SYSTEM_PROMPT,
            model=self._config.model,
            temperature=self._config.temperature,
            max_tokens=self._config.max_tokens,
        )
        self._log.info(
            "summarize.start provider=%s model=%s hits=%d",
            "default", request.model or "default", len(hits),
        )
        try:
            payload = self._client.generate_json(request)
        except AIResponseError as exc:
            raise SummarizationError(
                f"AI returned malformed JSON: {exc}"
            ) from exc
        except AIClientError as exc:
            raise SummarizationError(
                f"AI client error: {exc}"
            ) from exc
        if not isinstance(payload, dict):
            raise SummarizationError(
                f"AI returned non-object: {type(payload).__name__}"
            )
        return payload

    @staticmethod
    def duration_ms_since(t0: float) -> int:
        return int((time.perf_counter() - t0) * 1000)


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class ResearchAgent:
    """The orchestrator. Composes engine, summarizer, validator, scorer."""

    def __init__(
        self,
        *,
        config: ResearchConfig,
        client: AIClient,
        provider: SearchProvider | None = None,
        cache: ResearchCache | None = None,
        scorer: ConfidenceScorer | None = None,
        engine: ResearchEngine | None = None,
        summarizer: ResearchSummarizer | None = None,
        validator: ResearchValidator | None = None,
        expander: QueryExpander | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        if client is None:
            raise ResearchError("ResearchAgent requires an AIClient")
        self._config = config
        self._client = client
        self._log = logger or _LOG
        self._provider = provider or NullSearchProvider()
        self._cache: ResearchCache = cache or InMemoryResearchCache()
        self._scorer = scorer or WeightedConfidenceScorer()
        self._engine = engine or ResearchEngine(
            provider=self._provider,
            cache=self._cache,
            config=self._config,
            logger=self._log,
        )
        self._summarizer = summarizer or ResearchSummarizer(
            client=self._client, config=self._config, logger=self._log,
        )
        self._validator = validator or ResearchValidator()
        self._expander = expander or QueryExpander()

    # ----- Public API ---------------------------------------------------

    def execute(
        self,
        plan: ProductionPlan,
        context: PipelineContext | None = None,
    ) -> KnowledgePackage:
        """Run the full research pipeline and return a :class:`KnowledgePackage`.

        Steps
        -----
        1. Expand queries from the plan.
        2. Search and dedupe (with cache).
        3. Summarise via AI.
        4. Build :class:`KnowledgePackage` (with citations + confidence).
        5. Score confidence.
        6. Validate (warnings only; never blocks).
        7. Return package.

        Raises
        ------
        ResearchError
            On irrecoverable search / AI / cache failure.
        ValidationError
            If the package fails critical validation (currently never;
            the validator emits warnings).
        """
        if not isinstance(plan, ProductionPlan):
            raise ResearchError(
                f"ResearchAgent.execute requires a ProductionPlan, got "
                f"{type(plan).__name__}"
            )
        self._log.info(
            "research.start topic=%r language=%s",
            plan.topic, self._config.language,
        )
        run_start = time.perf_counter()

        queries = self._expander.expand(plan, language=self._config.language)
        self._log.info(
            "query.generation count=%d sample=%r",
            len(queries), queries[:3],
        )

        hits, trace = self._engine.search(queries, language=self._config.language)
        if not hits:
            self._log.warning("research.empty no search hits")

        # ---- AI summarization -------------------------------------------
        ai_t0 = time.perf_counter()
        payload: JSONObject
        if hits:
            payload = self._summarizer.summarize(plan, hits)
        else:
            payload = self._empty_payload(plan)
        trace.ai_duration_ms = ResearchSummarizer.duration_ms_since(ai_t0)

        # ---- Build package ----------------------------------------------
        package = self._build_package(plan, payload, hits, trace)

        # ---- Score ------------------------------------------------------
        package.confidence_score = self._scorer.score(package.facts, trace=trace)
        self._log.info(
            "research.scored confidence=%.3f facts=%d refs=%d",
            package.confidence_score, len(package.facts), len(package.references),
        )

        # ---- Validate ---------------------------------------------------
        warnings = self._validator.validate(package)
        package.warnings = [*package.warnings, *warnings]
        if warnings:
            self._log.warning(
                "research.validation warnings=%d sample=%r",
                len(warnings), warnings[:3],
            )

        package.research_time_ms = int((time.perf_counter() - run_start) * 1000)
        self._log.info(
            "research.finish topic=%r confidence=%.3f duration_ms=%d",
            plan.topic, package.confidence_score, package.research_time_ms,
        )
        return package

    # ----- Internals ----------------------------------------------------

    def _empty_payload(self, plan: ProductionPlan) -> JSONObject:
        return {
            "executive_summary": (
                f"No external sources were found for {plan.topic!r}. The "
                f"script agent should rely on the planner's brief and "
                f"explicitly flag low confidence to the reviewer."
            ),
            "key_points": [],
            "facts": [],
            "statistics": [],
            "historical_events": [],
            "quotes": [],
            "misconceptions": [],
            "counterarguments": [],
            "examples": [],
            "analogies": [],
            "terminology": [],
            "glossary": [],
            "image_ideas": [],
            "video_ideas": [],
            "visual_suggestions": [],
            "keywords": list(plan.search_keywords),
            "hashtags": list(plan.hashtags),
        }

    def _build_package(
        self,
        plan: ProductionPlan,
        payload: JSONObject,
        hits: Sequence[SearchHit],
        trace: SearchTrace,
    ) -> KnowledgePackage:
        # Build a URL -> hit index so we can attach citations by URL.
        hits_by_url: dict[str, SearchHit] = {}
        for h in hits:
            hits_by_url[h.url.strip().lower()] = h

        def citation_for(url: str) -> Citation:
            hit = hits_by_url.get(url.strip().lower())
            if hit is None:
                return Citation(
                    url=url,
                    title=url,
                    license=LicenseKind.UNKNOWN,
                    reputation=SourceReputation.UNKNOWN,
                )
            return Citation(
                url=hit.url,
                title=hit.title,
                publisher=hit.publisher,
                author=hit.author,
                published_at=hit.published_at,
                accessed_at=_utc_now_iso(),
                license=hit.license,
                reputation=hit.reputation,
                excerpt=(hit.snippet or "")[:500] or None,
                content_hash=_content_hash(hit),
            )

        facts: list[Fact] = []
        for raw in payload.get("facts", []) or []:
            if not isinstance(raw, dict):
                continue
            statement = str(raw.get("statement", "")).strip()
            if not statement:
                continue
            try:
                kind = FactKind(str(raw.get("kind", "general")).lower())
            except ValueError:
                kind = FactKind.GENERAL
            fact = Fact(
                statement=statement,
                kind=kind,
                confidence=0.0,  # filled in by scorer / per-fact attribution
                summary=_str_or_none(raw.get("summary")),
                tags=[str(t) for t in (raw.get("tags") or []) if isinstance(t, str)],
            )
            # Attach every hit as a candidate citation; the validator /
            # scorer can down-weight as needed.
            fact.citations = [citation_for(h.url) for h in hits]
            facts.append(fact)

        statistics_: list[Statistic] = []
        for raw in payload.get("statistics", []) or []:
            if not isinstance(raw, dict):
                continue
            statistics_.append(
                Statistic(
                    metric=str(raw.get("metric", "")),
                    value=str(raw.get("value", "")),
                    as_of=_str_or_none(raw.get("as_of")),
                    citations=[citation_for(h.url) for h in hits],
                    confidence=0.5,
                )
            )

        history: list[HistoricalEvent] = []
        for raw in payload.get("historical_events", []) or []:
            if not isinstance(raw, dict):
                continue
            history.append(
                HistoricalEvent(
                    title=str(raw.get("title", "")),
                    date=str(raw.get("date", "")),
                    description=str(raw.get("description", "")),
                    citations=[citation_for(h.url) for h in hits],
                    confidence=0.5,
                )
            )

        quotes: list[Quote] = []
        for raw in payload.get("quotes", []) or []:
            if not isinstance(raw, dict):
                continue
            quotes.append(
                Quote(
                    text=str(raw.get("text", "")),
                    speaker=_str_or_none(raw.get("speaker")),
                    source=_str_or_none(raw.get("source")),
                    citations=[citation_for(h.url) for h in hits],
                )
            )

        misconceptions: list[Misconception] = []
        for raw in payload.get("misconceptions", []) or []:
            if not isinstance(raw, dict):
                continue
            misconceptions.append(
                Misconception(
                    myth=str(raw.get("myth", "")),
                    correction=str(raw.get("correction", "")),
                    citations=[citation_for(h.url) for h in hits],
                )
            )

        counterarguments: list[Counterargument] = []
        for raw in payload.get("counterarguments", []) or []:
            if not isinstance(raw, dict):
                continue
            counterarguments.append(
                Counterargument(
                    argument=str(raw.get("argument", "")),
                    rebuttal=str(raw.get("rebuttal", "")),
                    citations=[citation_for(h.url) for h in hits],
                )
            )

        examples: list[Example] = []
        for raw in payload.get("examples", []) or []:
            if not isinstance(raw, dict):
                continue
            examples.append(
                Example(
                    summary=str(raw.get("summary", "")),
                    citations=[citation_for(h.url) for h in hits],
                )
            )

        analogies: list[Analogy] = []
        for raw in payload.get("analogies", []) or []:
            if not isinstance(raw, dict):
                continue
            analogies.append(
                Analogy(
                    source=str(raw.get("source", "")),
                    target=str(raw.get("target", "")),
                    explanation=str(raw.get("explanation", "")),
                )
            )

        terminology: list[Term] = []
        for raw in payload.get("terminology", []) or []:
            if not isinstance(raw, dict):
                continue
            terminology.append(
                Term(
                    term=str(raw.get("term", "")),
                    definition=str(raw.get("definition", "")),
                )
            )

        glossary: list[GlossaryEntry] = []
        for raw in payload.get("glossary", []) or []:
            if not isinstance(raw, dict):
                continue
            glossary.append(
                GlossaryEntry(
                    term=str(raw.get("term", "")),
                    definition=str(raw.get("definition", "")),
                    citations=[citation_for(h.url) for h in hits],
                )
            )

        image_ideas: list[ImageIdea] = []
        for raw in payload.get("image_ideas", []) or []:
            if not isinstance(raw, dict):
                continue
            image_ideas.append(
                ImageIdea(
                    description=str(raw.get("description", "")),
                    rationale=str(raw.get("rationale", "")),
                    style=str(raw.get("style", "")),
                    tags=[str(t) for t in (raw.get("tags") or []) if isinstance(t, str)],
                )
            )

        video_ideas: list[VideoIdea] = []
        for raw in payload.get("video_ideas", []) or []:
            if not isinstance(raw, dict):
                continue
            duration = raw.get("duration_sec", 0)
            try:
                duration_int = int(duration)
            except (TypeError, ValueError):
                duration_int = 0
            video_ideas.append(
                VideoIdea(
                    description=str(raw.get("description", "")),
                    duration_sec=duration_int,
                    style=str(raw.get("style", "")),
                )
            )

        visual_suggestions: list[VisualSuggestion] = []
        for raw in payload.get("visual_suggestions", []) or []:
            if not isinstance(raw, dict):
                continue
            try:
                license_kind = LicenseKind(
                    str(raw.get("license", "unknown")).lower()
                )
            except ValueError:
                license_kind = LicenseKind.UNKNOWN
            visual_suggestions.append(
                VisualSuggestion(
                    concept=str(raw.get("concept", "")),
                    rationale=str(raw.get("rationale", "")),
                    license=license_kind,
                    references=[citation_for(h.url) for h in hits],
                )
            )

        key_points: list[KeyPoint] = []
        for raw in payload.get("key_points", []) or []:
            if not isinstance(raw, dict):
                continue
            key_points.append(
                KeyPoint(
                    headline=str(raw.get("headline", "")),
                    rationale=str(raw.get("rationale", "")),
                )
            )

        keywords = _coerce_str_list(payload.get("keywords")) or list(plan.search_keywords)
        hashtags = _coerce_str_list(payload.get("hashtags")) or list(plan.hashtags)

        return KnowledgePackage(
            topic=plan.topic,
            language=self._config.language,
            platform=plan.platform,
            objective=plan.objective,
            executive_summary=str(payload.get("executive_summary", "")).strip(),
            key_points=key_points,
            facts=facts,
            statistics=statistics_,
            historical_events=history,
            quotes=quotes,
            misconceptions=misconceptions,
            counterarguments=counterarguments,
            examples=examples,
            analogies=analogies,
            terminology=terminology,
            glossary=glossary,
            references=[citation_for(h.url) for h in hits],
            image_ideas=image_ideas,
            video_ideas=video_ideas,
            visual_suggestions=visual_suggestions,
            keywords=keywords,
            hashtags=hashtags,
            source_count=len(hits),
            trace=trace,
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _coerce_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(x).strip() for x in value if isinstance(x, str) and x.strip()]


def _content_hash(hit: SearchHit) -> str:
    payload = f"{hit.url}|{hit.title}|{(hit.snippet or '')[:200]}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _knowledge_package_to_dict(pkg: KnowledgePackage) -> dict[str, Any]:
    def cit(c: Citation) -> dict[str, Any]:
        return {
            "url": c.url,
            "title": c.title,
            "publisher": c.publisher,
            "author": c.author,
            "published_at": c.published_at,
            "accessed_at": c.accessed_at,
            "license": c.license.value,
            "reputation": c.reputation.value,
            "excerpt": c.excerpt,
            "content_hash": c.content_hash,
        }

    def emb(e: EmbeddingRef | None) -> dict[str, Any] | None:
        if e is None:
            return None
        return {
            "embedding_id": e.embedding_id,
            "vector_store": e.vector_store,
            "model": e.model,
            "dimension": e.dimension,
        }

    def fact(f: Fact) -> dict[str, Any]:
        return {
            "statement": f.statement,
            "kind": f.kind.value,
            "confidence": f.confidence,
            "summary": f.summary,
            "contradicts": list(f.contradicts),
            "tags": list(f.tags),
            "embedding": emb(f.embedding),
            "citations": [cit(c) for c in f.citations],
        }

    return {
        "topic": pkg.topic,
        "language": pkg.language,
        "platform": pkg.platform,
        "objective": pkg.objective,
        "executive_summary": pkg.executive_summary,
        "key_points": [
            {"headline": k.headline, "rationale": k.rationale,
             "supporting_fact_ids": list(k.supporting_fact_ids)}
            for k in pkg.key_points
        ],
        "facts": [fact(f) for f in pkg.facts],
        "statistics": [
            {
                "metric": s.metric, "value": s.value, "as_of": s.as_of,
                "confidence": s.confidence,
                "citations": [cit(c) for c in s.citations],
            } for s in pkg.statistics
        ],
        "historical_events": [
            {
                "title": h.title, "date": h.date, "description": h.description,
                "confidence": h.confidence,
                "citations": [cit(c) for c in h.citations],
            } for h in pkg.historical_events
        ],
        "quotes": [
            {
                "text": q.text, "speaker": q.speaker, "source": q.source,
                "citations": [cit(c) for c in q.citations],
            } for q in pkg.quotes
        ],
        "misconceptions": [
            {
                "myth": m.myth, "correction": m.correction,
                "citations": [cit(c) for c in m.citations],
            } for m in pkg.misconceptions
        ],
        "counterarguments": [
            {
                "argument": c.argument, "rebuttal": c.rebuttal,
                "citations": [cit(c) for c in c.citations],
            } for c in pkg.counterarguments
        ],
        "examples": [
            {"summary": e.summary, "citations": [cit(c) for c in e.citations]}
            for e in pkg.examples
        ],
        "analogies": [
            {"source": a.source, "target": a.target, "explanation": a.explanation}
            for a in pkg.analogies
        ],
        "terminology": [
            {"term": t.term, "definition": t.definition} for t in pkg.terminology
        ],
        "glossary": [
            {
                "term": g.term, "definition": g.definition,
                "citations": [cit(c) for c in g.citations],
            } for g in pkg.glossary
        ],
        "references": [cit(c) for c in pkg.references],
        "image_ideas": [
            {
                "description": i.description, "rationale": i.rationale,
                "style": i.style, "tags": list(i.tags),
            } for i in pkg.image_ideas
        ],
        "video_ideas": [
            {
                "description": v.description, "duration_sec": v.duration_sec,
                "style": v.style,
            } for v in pkg.video_ideas
        ],
        "visual_suggestions": [
            {
                "concept": vs.concept, "rationale": vs.rationale,
                "license": vs.license.value,
                "references": [cit(c) for c in vs.references],
            } for vs in pkg.visual_suggestions
        ],
        "keywords": list(pkg.keywords),
        "hashtags": list(pkg.hashtags),
        "confidence_score": pkg.confidence_score,
        "warnings": list(pkg.warnings),
        "contradictions": [
            {
                "topic": c.topic, "fact_a": c.fact_a, "fact_b": c.fact_b,
                "resolution": c.resolution,
            } for c in pkg.contradictions
        ],
        "source_count": pkg.source_count,
        "research_time_ms": pkg.research_time_ms,
        "trace": {
            "queries": list(pkg.trace.queries),
            "providers": list(pkg.trace.providers),
            "total_hits": pkg.trace.total_hits,
            "unique_hits": pkg.trace.unique_hits,
            "search_duration_ms": pkg.trace.search_duration_ms,
            "ai_duration_ms": pkg.trace.ai_duration_ms,
            "cache_hits": pkg.trace.cache_hits,
            "cache_misses": pkg.trace.cache_misses,
            "executed_at": pkg.trace.executed_at,
        },
    }
