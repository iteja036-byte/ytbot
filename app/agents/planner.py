"""Production-grade planner agent.

The planner is the first intelligence layer of the video creation
platform. It receives a raw natural language prompt and produces a
strongly-typed :class:`ProductionPlan` that every downstream agent
(Script, Storyboard, Research, Asset Finder, Editor, Reviewer,
Publisher) will consume without modification.

Public surface
--------------
* :class:`Planner`                 - the orchestrator
* :class:`PlannerConfig`           - runtime configuration
* :class:`ProductionPlan`          - the structured output
* :class:`DownstreamRequirements`  - per-agent requirements block
* :class:`HookStrategy`, :class:`StorytellingStructure`,
  :class:`CTAStrategy`, :class:`SuccessMetrics`
* :class:`PlannerError`            - base exception
* :class:`InvalidPromptError`, :class:`PlanSchemaError`,
  :class:`ProviderUnavailableError`, :class:`PlanSerializationError`
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from app.brain.ai_client import (
    AIClient,
    AIClientError,
    AIProvider,
    AIResponseError,
    AITimeoutError,
    AIValidationError,
    GenerationRequest,
    JSONObject,
)

__all__ = [
    "Planner",
    "PlannerConfig",
    "ProductionPlan",
    "DownstreamRequirements",
    "HookStrategy",
    "StorytellingStructure",
    "CTAStrategy",
    "SuccessMetrics",
    "PlannerError",
    "InvalidPromptError",
    "PlanSchemaError",
    "ProviderUnavailableError",
    "PlanSerializationError",
]

_LOG = logging.getLogger("app.agents.planner")

# --- Hard limits ------------------------------------------------------------
MAX_PROMPT_CHARS = 4_000
MIN_PROMPT_CHARS = 5
DEFAULT_PLAN_FILENAME = "plan.json"
PLAN_SCHEMA_VERSION = "1.0.0"

# --- Exceptions -------------------------------------------------------------


class PlannerError(Exception):
    """Base class for all planner-level errors."""


class InvalidPromptError(PlannerError, ValueError):
    """The supplied prompt is empty, too long, or otherwise invalid."""


class PlanSchemaError(PlannerError):
    """The model returned a payload that does not satisfy the plan schema."""


class ProviderUnavailableError(PlannerError):
    """The configured AI provider could not fulfil the request."""


class PlanSerializationError(PlannerError):
    """A plan could not be serialized to / deserialized from JSON."""


# --- Domain types -----------------------------------------------------------


@dataclass(slots=True)
class HookStrategy:
    technique: str
    opening_line: str
    visual_hook: str
    pattern_interrupt: str | None = None

    def to_dict(self) -> JSONObject:
        return {k: v for k, v in asdict(self).items() if v is not None}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HookStrategy":
        return cls(
            technique=str(data.get("technique", "")),
            opening_line=str(data.get("opening_line", "")),
            visual_hook=str(data.get("visual_hook", "")),
            pattern_interrupt=(
                str(data["pattern_interrupt"])
                if data.get("pattern_interrupt") is not None
                else None
            ),
        )


@dataclass(slots=True)
class StorytellingStructure:
    framework: str
    act_breakdown: list[str]
    climax_moment: str
    payoff: str

    def to_dict(self) -> JSONObject:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StorytellingStructure":
        return cls(
            framework=str(data.get("framework", "")),
            act_breakdown=[str(a) for a in data.get("act_breakdown", [])],
            climax_moment=str(data.get("climax_moment", "")),
            payoff=str(data.get("payoff", "")),
        )


@dataclass(slots=True)
class CTAStrategy:
    primary_cta: str
    placement: str
    wording: str
    secondary_cta: str | None = None

    def to_dict(self) -> JSONObject:
        return {k: v for k, v in asdict(self).items() if v is not None}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CTAStrategy":
        return cls(
            primary_cta=str(data.get("primary_cta", "")),
            placement=str(data.get("placement", "")),
            wording=str(data.get("wording", "")),
            secondary_cta=(
                str(data["secondary_cta"])
                if data.get("secondary_cta") is not None
                else None
            ),
        )


@dataclass(slots=True)
class SuccessMetrics:
    target_retention_pct: float
    target_ctr_pct: float | None
    target_watch_time_sec: float | None
    primary_kpi: str
    secondary_kpis: list[str] = field(default_factory=list)

    def to_dict(self) -> JSONObject:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SuccessMetrics":
        return cls(
            target_retention_pct=float(data.get("target_retention_pct", 0.0)),
            target_ctr_pct=(
                float(data["target_ctr_pct"])
                if data.get("target_ctr_pct") is not None
                else None
            ),
            target_watch_time_sec=(
                float(data["target_watch_time_sec"])
                if data.get("target_watch_time_sec") is not None
                else None
            ),
            primary_kpi=str(data.get("primary_kpi", "")),
            secondary_kpis=[str(s) for s in data.get("secondary_kpis", [])],
        )


@dataclass(slots=True)
class DownstreamRequirements:
    """Per-agent requirements consumed by downstream modules.

    Each entry is a free-form dict whose keys are stable contracts
    the owning agent agrees to. Keeping this loose lets us evolve
    per-agent contracts independently of the planner's public schema.
    """

    script: dict[str, Any] = field(default_factory=dict)
    storyboard: dict[str, Any] = field(default_factory=dict)
    asset_finder: dict[str, Any] = field(default_factory=dict)
    editor: dict[str, Any] = field(default_factory=dict)
    reviewer: dict[str, Any] = field(default_factory=dict)
    research: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> JSONObject:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DownstreamRequirements":
        return cls(
            script=dict(data.get("script", {}) or {}),
            storyboard=dict(data.get("storyboard", {}) or {}),
            asset_finder=dict(data.get("asset_finder", {}) or {}),
            editor=dict(data.get("editor", {}) or {}),
            reviewer=dict(data.get("reviewer", {}) or {}),
            research=dict(data.get("research", {}) or {}),
        )


@dataclass(slots=True)
class ProductionPlan:
    """The full structured production plan."""

    schema_version: str
    plan_id: str
    created_at: str
    source_prompt: str

    topic: str
    objective: str
    target_audience: str
    platform: str
    language: str
    duration_sec: int
    content_style: str
    emotional_tone: str

    hook: HookStrategy
    storytelling: StorytellingStructure
    cta: CTAStrategy
    visual_style: str
    editing_style: str
    pacing: str

    search_keywords: list[str]
    hashtags: list[str]
    music_style: str
    thumbnail_concept: str

    success_metrics: SuccessMetrics
    downstream: DownstreamRequirements

    provider: str
    model: str
    generation_ms: int

    def to_dict(self) -> JSONObject:
        return {
            "schema_version": self.schema_version,
            "plan_id": self.plan_id,
            "created_at": self.created_at,
            "source_prompt": self.source_prompt,
            "topic": self.topic,
            "objective": self.objective,
            "target_audience": self.target_audience,
            "platform": self.platform,
            "language": self.language,
            "duration_sec": self.duration_sec,
            "content_style": self.content_style,
            "emotional_tone": self.emotional_tone,
            "hook": self.hook.to_dict(),
            "storytelling": self.storytelling.to_dict(),
            "cta": self.cta.to_dict(),
            "visual_style": self.visual_style,
            "editing_style": self.editing_style,
            "pacing": self.pacing,
            "search_keywords": list(self.search_keywords),
            "hashtags": list(self.hashtags),
            "music_style": self.music_style,
            "thumbnail_concept": self.thumbnail_concept,
            "success_metrics": self.success_metrics.to_dict(),
            "downstream": self.downstream.to_dict(),
            "provider": self.provider,
            "model": self.model,
            "generation_ms": self.generation_ms,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ProductionPlan":
        try:
            return cls(
                schema_version=str(data.get("schema_version", PLAN_SCHEMA_VERSION)),
                plan_id=str(data.get("plan_id", "")),
                created_at=str(data.get("created_at", "")),
                source_prompt=str(data.get("source_prompt", "")),
                topic=str(data.get("topic", "")),
                objective=str(data.get("objective", "")),
                target_audience=str(data.get("target_audience", "")),
                platform=str(data.get("platform", "")),
                language=str(data.get("language", "")),
                duration_sec=int(data.get("duration_sec", 0)),
                content_style=str(data.get("content_style", "")),
                emotional_tone=str(data.get("emotional_tone", "")),
                hook=HookStrategy.from_dict(data.get("hook", {}) or {}),
                storytelling=StorytellingStructure.from_dict(
                    data.get("storytelling", {}) or {}
                ),
                cta=CTAStrategy.from_dict(data.get("cta", {}) or {}),
                visual_style=str(data.get("visual_style", "")),
                editing_style=str(data.get("editing_style", "")),
                pacing=str(data.get("pacing", "")),
                search_keywords=[str(k) for k in data.get("search_keywords", [])],
                hashtags=[str(h) for h in data.get("hashtags", [])],
                music_style=str(data.get("music_style", "")),
                thumbnail_concept=str(data.get("thumbnail_concept", "")),
                success_metrics=SuccessMetrics.from_dict(
                    data.get("success_metrics", {}) or {}
                ),
                downstream=DownstreamRequirements.from_dict(
                    data.get("downstream", {}) or {}
                ),
                provider=str(data.get("provider", "")),
                model=str(data.get("model", "")),
                generation_ms=int(data.get("generation_ms", 0)),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise PlanSerializationError(
                f"Cannot deserialize ProductionPlan: {exc}"
            ) from exc


# --- Configuration ----------------------------------------------------------


@dataclass(slots=True, frozen=True)
class PlannerConfig:
    """Runtime configuration for :class:`Planner`."""

    workspace_dir: Path = field(default_factory=lambda: Path("workspace"))
    plan_filename: str = DEFAULT_PLAN_FILENAME
    provider: AIProvider | None = None
    model: str | None = None
    temperature: float = 0.7
    max_tokens: int = 2_048
    deterministic: bool = False
    max_retries: int = 1
    save_to_disk: bool = True

    def __post_init__(self) -> None:
        if not 0.0 <= self.temperature <= 2.0:
            raise PlannerError(
                f"temperature must be in [0, 2], got {self.temperature}"
            )
        if self.max_tokens <= 0:
            raise PlannerError("max_tokens must be positive")
        if self.max_retries < 0:
            raise PlannerError("max_retries must be >= 0")
        if not self.plan_filename:
            raise PlannerError("plan_filename must be a non-empty string")
        object.__setattr__(
            self, "workspace_dir", Path(self.workspace_dir).expanduser()
        )

    @property
    def plan_path(self) -> Path:
        return self.workspace_dir / self.plan_filename

    def effective_temperature(self) -> float:
        return 0.0 if self.deterministic else self.temperature


# --- Prompt templates -------------------------------------------------------

_SYSTEM_PROMPT = (
    "You are the lead planner of a production-grade AI video creation "
    "platform. Read a creator's prompt and produce a single, complete, "
    "production-ready JSON plan that downstream specialist agents will "
    "execute. Be specific, decisive, and production-aware. Optimize for "
    "audience retention, engagement, storytelling, viral potential, and "
    "feasibility. Never invent copyrighted material. Respond with ONLY the "
    "JSON object - no prose, no markdown fences."
)

_PLAN_JSON_SCHEMA = """
Return a single JSON object with EXACTLY these top-level keys
(no extra keys, no missing keys):

{
  "topic":                 string, 1-2 sentence summary of the video
  "objective":             string, the single primary goal
  "target_audience":       string, specific audience description
  "platform":              string, one of: youtube_shorts, youtube_long, tiktok, instagram_reels, linkedin, x, podcast_clip, other
  "language":              string, ISO 639-1 code (e.g. "en", "es", "hi")
  "duration_sec":          integer, total length in seconds (15-1800)
  "content_style":         string, e.g. "educational", "comedy", "vlog", "review", "storytime", "motivational"
  "emotional_tone":        string, e.g. "inspirational", "tense", "playful", "calm", "outraged"
  "hook": {
    "technique":           string, e.g. "cold open", "shock statement", "question", "visual gag"
    "opening_line":        string, the literal first sentence (10-25 words)
    "visual_hook":         string, description of the first visual
    "pattern_interrupt":   string|null
  },
  "storytelling": {
    "framework":            string, e.g. "PAS", "AIDA", "3-act", "Hero's Journey"
    "act_breakdown":        [string, ...], ordered list of 3-7 acts
    "climax_moment":        string, the peak moment
    "payoff":               string, the resolution / takeaway
  },
  "cta": {
    "primary_cta":          string, e.g. "subscribe", "comment", "visit site"
    "placement":            string, e.g. "end-card", "mid-roll", "pinned comment"
    "wording":              string, the exact CTA sentence
    "secondary_cta":        string|null
  },
  "visual_style":          string, e.g. "cinematic", "talking-head", "screen-recording", "animation", "mixed b-roll"
  "editing_style":         string, e.g. "fast-cut", "documentary", "minimal", "music-driven"
  "pacing":                string, e.g. "fast", "moderate", "slow-burn"
  "search_keywords":       [string, ...], 5-15 SEO / research keywords
  "hashtags":              [string, ...], 3-10 hashtags WITHOUT the leading '#'
  "music_style":           string, e.g. "upbeat electronic", "cinematic orchestral", "lo-fi", "trap", "none"
  "thumbnail_concept":     string, vivid description of the thumbnail
  "success_metrics": {
    "target_retention_pct": number, 0-100
    "target_ctr_pct":       number|null, 0-100
    "target_watch_time_sec":number|null
    "primary_kpi":          string, e.g. "retention", "ctr", "watch_time", "conversions"
    "secondary_kpis":       [string, ...]
  },
  "downstream": {
    "script":       { ...agent-specific instructions... },
    "storyboard":   { ...agent-specific instructions... },
    "research":     { ...agent-specific instructions... },
    "asset_finder": { ...agent-specific instructions... },
    "editor":       { ...agent-specific instructions... },
    "reviewer":     { ...agent-specific instructions... }
  }
}
""".strip()


class PromptBuilder:
    """Builds prompts for the planner. Separates prompt engineering
    from orchestration so prompts can be edited or unit-tested in
    isolation.
    """

    SYSTEM_PROMPT: str = _SYSTEM_PROMPT
    JSON_SCHEMA_DESCRIPTION: str = _PLAN_JSON_SCHEMA

    @classmethod
    def build_user_prompt(cls, user_prompt: str) -> str:
        return (
            f"Creator prompt:\n"
            f"\"\"\"\n{user_prompt.strip()}\n\"\"\"\n\n"
            f"Produce the production plan. Respond with ONLY this JSON "
            f"object:\n\n{cls.JSON_SCHEMA_DESCRIPTION}\n\n"
            f"Rules:\n"
            f"- Every key above is required.\n"
            f"- Be specific. No placeholders. No 'TBD'.\n"
            f"- Tune every field for the given prompt, platform and "
            f"audience; do not return a generic template.\n"
            f"- Output JSON only. No markdown, no commentary."
        )

    @classmethod
    def build_repair_prompt(cls, bad_output: str, error: str) -> str:
        return (
            "Your previous response was rejected. "
            f"Validator error:\n{error}\n\n"
            "Previous response:\n"
            f"\"\"\"\n{bad_output[:2000]}\n\"\"\"\n\n"
            "Return ONLY a valid JSON object that strictly matches the "
            "required schema. No prose, no markdown fences."
        )


# --- Pure validation --------------------------------------------------------


class PlanValidator:
    """Pure validation. No I/O, no AI calls. Trivially unit-testable."""

    REQUIRED_TEXT_FIELDS: tuple[str, ...] = (
        "topic", "objective", "target_audience", "platform", "language",
        "content_style", "emotional_tone", "visual_style", "editing_style",
        "pacing", "music_style", "thumbnail_concept",
    )

    @classmethod
    def validate_prompt(cls, prompt: Any) -> str:
        if prompt is None:
            raise InvalidPromptError("Prompt must not be None")
        if not isinstance(prompt, str):
            raise InvalidPromptError(
                f"Prompt must be a string, got {type(prompt).__name__}"
            )
        cleaned = prompt.strip()
        if len(cleaned) < MIN_PROMPT_CHARS:
            raise InvalidPromptError(
                f"Prompt is too short ({len(cleaned)} chars; min {MIN_PROMPT_CHARS})"
            )
        if len(cleaned) > MAX_PROMPT_CHARS:
            raise InvalidPromptError(
                f"Prompt is too long ({len(cleaned)} chars; max {MAX_PROMPT_CHARS})"
            )
        return cleaned

    @classmethod
    def validate_ai_payload(cls, payload: Any) -> JSONObject:
        if not isinstance(payload, dict):
            raise PlanSchemaError(
                f"AI response must be a JSON object, got {type(payload).__name__}"
            )

        missing = [
            k for k in cls.REQUIRED_TEXT_FIELDS
            if not isinstance(payload.get(k), str)
            or not (payload.get(k) or "").strip()
        ]
        if missing:
            raise PlanSchemaError(
                "AI response is missing required text fields: "
                + ", ".join(missing)
            )

        for nested_key in ("hook", "storytelling", "cta", "success_metrics"):
            if not isinstance(payload.get(nested_key), dict):
                raise PlanSchemaError(
                    f"AI response field {nested_key!r} must be an object"
                )

        if "downstream" in payload and not isinstance(payload["downstream"], dict):
            raise PlanSchemaError("AI response field 'downstream' must be an object")

        duration = payload.get("duration_sec")
        if not isinstance(duration, int) or isinstance(duration, bool):
            raise PlanSchemaError(
                "AI response field 'duration_sec' must be an integer in [15, 1800]"
            )
        # Clamp out-of-range LLM answers (e.g. a "short 5-second clip") into
        # the valid production range instead of failing the whole run.
        payload["duration_sec"] = min(1800, max(15, duration))

        for list_key in ("search_keywords", "hashtags"):
            value = payload.get(list_key)
            if not isinstance(value, list) or not all(
                isinstance(x, str) and x.strip() for x in value
            ):
                raise PlanSchemaError(
                    f"AI response field {list_key!r} must be a list of non-empty strings"
                )

        ret = payload["success_metrics"].get("target_retention_pct")
        if (
            not isinstance(ret, (int, float))
            or isinstance(ret, bool)
            or not 0 <= ret <= 100
        ):
            raise PlanSchemaError(
                "success_metrics.target_retention_pct must be a number in [0, 100]"
            )

        if not isinstance(payload.get("platform"), str):
            raise PlanSchemaError("AI response field 'platform' must be a string")

        return payload

    @classmethod
    def validate_plan(cls, plan: ProductionPlan) -> None:
        if plan.duration_sec <= 0:
            raise PlanSchemaError("plan.duration_sec must be > 0")
        if not plan.search_keywords:
            raise PlanSchemaError("plan.search_keywords must not be empty")
        if not plan.hashtags:
            raise PlanSchemaError("plan.hashtags must not be empty")
        if not plan.hook.opening_line:
            raise PlanSchemaError("plan.hook.opening_line must not be empty")
        if not plan.storytelling.act_breakdown:
            raise PlanSchemaError("plan.storytelling.act_breakdown must not be empty")
        if not 0.0 <= plan.success_metrics.target_retention_pct <= 100.0:
            raise PlanSchemaError(
                "plan.success_metrics.target_retention_pct out of range"
            )


# --- Persistence ------------------------------------------------------------


class PlanPersistence:
    """Stateless read/write helpers for :class:`ProductionPlan`."""

    @classmethod
    def save(cls, plan: ProductionPlan, path: Path) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(plan.to_dict(), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp, path)
        except OSError as exc:
            raise PlanSerializationError(
                f"Failed to write plan to {path}: {exc}"
            ) from exc

    @classmethod
    def load(cls, path: Path) -> ProductionPlan:
        if not path.exists():
            raise PlanSerializationError(f"Plan file does not exist: {path}")
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError) as exc:
            raise PlanSerializationError(
                f"Failed to read plan from {path}: {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise PlanSerializationError(
                f"Plan file at {path} did not contain a JSON object"
            )
        return ProductionPlan.from_dict(data)


# --- Planner orchestrator ---------------------------------------------------


class Planner:
    """The orchestrator. Holds an :class:`AIClient` and a
    :class:`PlannerConfig`, and produces :class:`ProductionPlan` objects.
    """

    def __init__(
        self,
        config: PlannerConfig | None = None,
        *,
        client: AIClient | None = None,
    ) -> None:
        self._config = config or PlannerConfig()
        self._client = client
        self._log = _LOG
        self._log.debug(
            "Planner initialised workspace=%s deterministic=%s",
            self._config.workspace_dir,
            self._config.deterministic,
        )

    @property
    def config(self) -> PlannerConfig:
        return self._config

    @property
    def client(self) -> AIClient:
        if self._client is None:
            self._client = AIClient()
        return self._client

    def create_plan(self, prompt: str) -> ProductionPlan:
        """Generate a :class:`ProductionPlan` from a natural language prompt.

        Steps: validate prompt -> call AI -> validate response -> build
        plan -> persist (unless disabled).

        Raises
        ------
        InvalidPromptError
            Empty or too-long prompt.
        PlanSchemaError
            Model returned malformed JSON.
        ProviderUnavailableError
            AI provider unreachable or timed out.
        """
        cleaned = PlanValidator.validate_prompt(prompt)
        self._log.info(
            "planner.start prompt_len=%d workspace=%s",
            len(cleaned), self._config.workspace_dir,
        )
        start = time.perf_counter()
        payload = self._call_model_with_retries(cleaned)
        plan = self._build_plan(cleaned, payload, start)
        PlanValidator.validate_plan(plan)
        if self._config.save_to_disk:
            self._save(plan)
        duration_ms = int((time.perf_counter() - start) * 1000)
        self._log.info(
            "planner.complete plan_id=%s duration_ms=%d saved=%s path=%s",
            plan.plan_id, duration_ms,
            self._config.save_to_disk, self._config.plan_path,
        )
        return plan

    def load_plan(self, path: Path | None = None) -> ProductionPlan:
        target = Path(path) if path is not None else self._config.plan_path
        self._log.info("planner.load path=%s", target)
        return PlanPersistence.load(target)

    def regenerate(
        self, prompt: str, *, previous_plan_id: str | None = None
    ) -> ProductionPlan:
        self._log.info("planner.regenerate previous_plan_id=%s", previous_plan_id)
        return self.create_plan(prompt)

    def _call_model_with_retries(self, prompt: str) -> JSONObject:
        request = self._build_request(PromptBuilder.build_user_prompt(prompt))
        provider_label = self._provider_label()
        last_error: Exception | None = None

        for attempt in range(self._config.max_retries + 1):
            try:
                self._log.info(
                    "planner.ai_call attempt=%d provider=%s model=%s",
                    attempt + 1, provider_label, request.model or "default",
                )
                payload = self.client.generate_json(
                    request, provider=self._config.provider
                )
                return PlanValidator.validate_ai_payload(payload)
            except AIResponseError as exc:
                last_error = exc
                self._log.warning(
                    "planner.ai_malformed attempt=%d error=%s",
                    attempt + 1, exc,
                )
                if attempt < self._config.max_retries:
                    request = self._build_request(
                        PromptBuilder.build_repair_prompt(
                            getattr(exc, "body", "") or "<no body>", str(exc)
                        )
                    )
            except AITimeoutError as exc:
                self._log.error("planner.ai_timeout error=%s", exc)
                raise ProviderUnavailableError(
                    f"AI provider timed out: {exc}"
                ) from exc
            except (AIValidationError, AIClientError) as exc:
                self._log.error("planner.ai_provider_error error=%s", exc)
                raise ProviderUnavailableError(
                    f"AI provider error: {exc}"
                ) from exc

        raise PlanSchemaError(
            f"AI returned malformed output after "
            f"{self._config.max_retries + 1} attempts: {last_error}"
        )

    def _build_request(self, user_prompt: str) -> GenerationRequest:
        return GenerationRequest(
            prompt=user_prompt,
            system=PromptBuilder.SYSTEM_PROMPT,
            model=self._config.model,
            temperature=self._config.effective_temperature(),
            max_tokens=self._config.max_tokens,
            top_p=1.0,
        )

    def _build_plan(
        self,
        source_prompt: str,
        payload: JSONObject,
        start_time: float,
    ) -> ProductionPlan:
        duration_ms = int((time.perf_counter() - start_time) * 1000)
        plan = ProductionPlan(
            schema_version=PLAN_SCHEMA_VERSION,
            plan_id=self._new_plan_id(),
            created_at=datetime.now(timezone.utc).isoformat(),
            source_prompt=source_prompt,
            topic=str(payload["topic"]),
            objective=str(payload["objective"]),
            target_audience=str(payload["target_audience"]),
            platform=str(payload["platform"]),
            language=str(payload["language"]),
            duration_sec=int(payload["duration_sec"]),
            content_style=str(payload["content_style"]),
            emotional_tone=str(payload["emotional_tone"]),
            hook=HookStrategy.from_dict(payload["hook"]),
            storytelling=StorytellingStructure.from_dict(payload["storytelling"]),
            cta=CTAStrategy.from_dict(payload["cta"]),
            visual_style=str(payload["visual_style"]),
            editing_style=str(payload["editing_style"]),
            pacing=str(payload["pacing"]),
            search_keywords=[str(k) for k in payload["search_keywords"]],
            hashtags=[str(h) for h in payload["hashtags"]],
            music_style=str(payload["music_style"]),
            thumbnail_concept=str(payload["thumbnail_concept"]),
            success_metrics=SuccessMetrics.from_dict(payload["success_metrics"]),
            downstream=DownstreamRequirements.from_dict(
                payload.get("downstream", {}) or {}
            ),
            provider=self._provider_label(),
            model=self._config.model or "default",
            generation_ms=duration_ms,
        )
        self._log.info(
            "planner.validation_ok plan_id=%s fields=%d",
            plan.plan_id, len(fields(plan)),
        )
        return plan

    def _save(self, plan: ProductionPlan) -> None:
        try:
            PlanPersistence.save(plan, self._config.plan_path)
            self._log.info(
                "planner.save path=%s bytes=%d",
                self._config.plan_path,
                self._config.plan_path.stat().st_size,
            )
        except PlanSerializationError as exc:
            self._log.error("planner.save_failed error=%s", exc)
            raise

    def _provider_label(self) -> str:
        if self._config.provider is None:
            return "default"
        if isinstance(self._config.provider, AIProvider):
            return self._config.provider.value
        return str(self._config.provider)

    @staticmethod
    def _new_plan_id() -> str:
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        us = int(time.time() * 1_000_000) % 1_000_000
        return f"plan_{ts}_{us:06d}"


# --- Module-level convenience -----------------------------------------------


def create_plan(
    prompt: str,
    config: PlannerConfig | None = None,
    *,
    client: AIClient | None = None,
) -> ProductionPlan:
    """Module-level convenience wrapper around :meth:`Planner.create_plan`."""
    return Planner(config=config, client=client).create_plan(prompt)


def load_plan(
    path: str | Path | None = None,
    config: PlannerConfig | None = None,
) -> ProductionPlan:
    """Module-level convenience wrapper around :meth:`Planner.load_plan`."""
    return Planner(config=config).load_plan(Path(path) if path is not None else None)
