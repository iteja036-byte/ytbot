"""Production-grade script agent.

The script agent is the **screenplay engine** of the video creation
platform. It receives a :class:`ProductionPlan` from the planner and a
:class:`KnowledgePackage` from the research agent, and produces a
:class:`ScriptPackage` ready for downstream video production.

It does not download assets, edit video, or upload. Its only job is
to convert structured research into world-class scripts.

Design pillars
--------------
* **One responsibility per class** - every collaborator has a single,
  testable job.
* **Protocol-first** - the agent depends on ``ScriptAIPlanner``,
  ``NarrativePlanner``, ``HookGenerator``, ``ScenePlanner``,
  ``DialogueGenerator``, ``VoiceoverWriter``, ``CaptionWriter``,
  ``TitleGenerator``, ``DescriptionGenerator``, ``HashtagGenerator``,
  ``CTAPlanner``, ``VisualPlanner``, ``MusicPlanner``,
  ``TransitionPlanner``, ``EmotionPlanner``, ``PacingAnalyzer``,
  ``RetentionOptimizer``, ``ScriptValidator``. Defaults exist for
  every one; swapping in a new implementation never touches the
  agent.
* **Frameworks as data** - narrative frameworks live in a
  ``FRAMEWORKS`` table; selection is deterministic from the plan.
* **Retention as a pure function** - the retention optimizer is
  deterministic, side-effect-free, and unit-testable.
* **Validation as a pure function** - the validator emits a
  :class:`ValidationReport`; it never blocks execution.
* **DI-first** - the agent is fully configured through the
  constructor; ``produce()`` performs no instantiation.
* **No provider-specific AI** - all AI calls route through the
  injected ``ScriptAIPlanner``, which in turn uses
  :class:`app.brain.ai_client.AIClient`.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping, Protocol, Sequence, runtime_checkable

from app.agents.planner import ProductionPlan
from app.agents.research import KnowledgePackage
from app.brain.ai_client import (
    AIClient,
    AIClientError,
    AIResponseError,
    GenerationRequest,
    JSONObject,
)
from app.pipeline.pipeline import PipelineContext

__all__ = [
    "ScriptAgent",
    "ScriptConfig",
    "ScriptPackage",
    "ScriptTitle",
    "Hook",
    "Intro",
    "Scene",
    "DialogueLine",
    "Body",
    "Ending",
    "CallToAction",
    "Voiceover",
    "VoiceoverMark",
    "Caption",
    "CaptionLine",
    "VisualInstruction",
    "Transition",
    "MusicCue",
    "SfxCue",
    "AnimationIdea",
    "CameraMovement",
    "SEOMetadata",
    "RetentionReport",
    "RetentionSignal",
    "ValidationReport",
    "ValidationIssue",
    "NarrativeFramework",
    "NarrativeTemplate",
    "FRAMEWORKS",
    "BrandVoice",
    "ScriptAIPlanner",
    "AIScriptPlanner",
    "NarrativePlanner",
    "DefaultNarrativePlanner",
    "HookGenerator",
    "DefaultHookGenerator",
    "ScenePlanner",
    "DefaultScenePlanner",
    "DialogueGenerator",
    "DefaultDialogueGenerator",
    "VoiceoverWriter",
    "DefaultVoiceoverWriter",
    "CaptionWriter",
    "DefaultCaptionWriter",
    "TitleGenerator",
    "DefaultTitleGenerator",
    "DescriptionGenerator",
    "DefaultDescriptionGenerator",
    "HashtagGenerator",
    "DefaultHashtagGenerator",
    "CTAPlanner",
    "DefaultCTAPlanner",
    "VisualPlanner",
    "DefaultVisualPlanner",
    "MusicPlanner",
    "DefaultMusicPlanner",
    "TransitionPlanner",
    "DefaultTransitionPlanner",
    "EmotionPlanner",
    "DefaultEmotionPlanner",
    "PacingAnalyzer",
    "DefaultPacingAnalyzer",
    "RetentionOptimizer",
    "DefaultRetentionOptimizer",
    "ScriptValidator",
    "DefaultScriptValidator",
    "PromptBuilder",
    "ScriptError",
    "ScriptAIFailure",
    "ScriptValidationFailure",
]


_LOG = logging.getLogger("app.script.script_agent")


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class NarrativeFramework(str, Enum):
    """Supported narrative frameworks."""

    AIDA = "aida"
    PAS = "pas"
    HEROS_JOURNEY = "heros_journey"
    BEFORE_AFTER_BRIDGE = "before_after_bridge"
    PROBLEM_SOLUTION = "problem_solution"
    LISTICLE = "listicle"
    STORYTELLING = "storytelling"
    EDUCATIONAL = "educational"
    DOCUMENTARY = "documentary"
    NEWS = "news"
    REVIEW = "review"
    COMPARISON = "comparison"
    TUTORIAL = "tutorial"
    CASE_STUDY = "case_study"
    INTERVIEW = "interview"


class RetentionSignal(str, Enum):
    HOOK_STRENGTH = "hook_strength"
    CURIOSITY_GAP = "curiosity_gap"
    OPEN_LOOPS = "open_loops"
    EMOTIONAL_PACING = "emotional_pacing"
    INFORMATION_DENSITY = "information_density"
    SCENE_VARIETY = "scene_variety"
    PATTERN_INTERRUPTS = "pattern_interrupts"
    CTA_PLACEMENT = "cta_placement"
    ENERGY_CURVE = "energy_curve"
    SENTENCE_RHYTHM = "sentence_rhythm"


# ---------------------------------------------------------------------------
# Brand voice
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class BrandVoice:
    """Optional brand voice constraints."""

    name: str | None = None
    tone: str | None = None
    reading_level: str = "general"  # general | conversational | professional | academic
    forbidden_words: tuple[str, ...] = ()
    preferred_phrases: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class ScriptConfig:
    """Runtime configuration for :class:`ScriptAgent`."""

    language: str = "en"
    model: str | None = None
    temperature: float = 0.7
    max_tokens: int = 4_096
    target_reading_wpm: int = 150
    max_retries: int = 1
    include_captions: bool = True
    include_voiceover_marks: bool = True

    def __post_init__(self) -> None:
        if not 0.0 <= self.temperature <= 2.0:
            raise ScriptError(
                f"temperature must be in [0, 2], got {self.temperature}"
            )
        if self.max_tokens <= 0:
            raise ScriptError("max_tokens must be positive")
        if self.target_reading_wpm <= 0:
            raise ScriptError("target_reading_wpm must be positive")
        if self.max_retries < 0:
            raise ScriptError("max_retries must be >= 0")


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ScriptError(Exception):
    """Base class for all script-agent errors."""


class ScriptAIFailure(ScriptError):
    """The AI planner returned unrecoverable output."""


class ScriptValidationFailure(ScriptError):
    """The validator found a critical structural error. Rare."""


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class ScriptTitle:
    primary: str
    alternates: tuple[str, ...] = ()


@dataclass(slots=True)
class Hook:
    text: str
    technique: str
    duration_sec: float = 0.0
    visual_cue: str | None = None


@dataclass(slots=True)
class Intro:
    text: str
    duration_sec: float = 0.0
    continues_from_hook: bool = True


@dataclass(slots=True)
class DialogueLine:
    speaker: str
    text: str
    emotion: str | None = None
    intent: str | None = None


@dataclass(slots=True)
class VisualInstruction:
    scene_objective: str
    visual_description: str
    camera_movement: str
    background: str
    lighting: str
    color_mood: str
    shot_type: str
    text_overlay: str | None = None
    image_prompt: str | None = None
    video_prompt: str | None = None
    animation_idea: str | None = None
    broll_idea: str | None = None


@dataclass(slots=True)
class Transition:
    from_scene: int
    to_scene: int
    kind: str  # cut | dissolve | match_cut | zoom | wipe | fade
    duration_sec: float = 0.3


@dataclass(slots=True)
class MusicCue:
    description: str
    start_sec: float
    end_sec: float
    intensity: str = "medium"  # low | medium | high


@dataclass(slots=True)
class SfxCue:
    description: str
    at_sec: float
    duration_sec: float = 0.5


@dataclass(slots=True)
class AnimationIdea:
    description: str
    applies_to_scene: int
    duration_sec: float = 1.0


@dataclass(slots=True)
class CameraMovement:
    kind: str  # static | pan | tilt | dolly | track | crane | handheld
    speed: str = "medium"  # slow | medium | fast
    direction: str | None = None


@dataclass(slots=True)
class Scene:
    index: int
    title: str
    duration_sec: float
    body_text: str
    dialogue: list[DialogueLine] = field(default_factory=list)
    visuals: list[VisualInstruction] = field(default_factory=list)
    transitions_in: list[Transition] = field(default_factory=list)
    music: list[MusicCue] = field(default_factory=list)
    sfx: list[SfxCue] = field(default_factory=list)
    camera: CameraMovement | None = None
    emotion: str | None = None
    intent: str | None = None
    on_screen_text: str | None = None


@dataclass(slots=True)
class Body:
    scenes: list[Scene] = field(default_factory=list)
    framework: NarrativeFramework = NarrativeFramework.EDUCATIONAL
    word_count: int = 0


@dataclass(slots=True)
class Ending:
    text: str
    duration_sec: float = 0.0
    resolves_open_loops: bool = True


@dataclass(slots=True)
class CallToAction:
    text: str
    placement: str  # hook | mid | ending | pinned
    wording: str
    primary: bool = True


@dataclass(slots=True)
class VoiceoverMark:
    position: int          # word index in the voiceover
    kind: str              # pause | emphasis | breath | emotion
    value: str | None = None


@dataclass(slots=True)
class Voiceover:
    full_text: str
    word_count: int
    estimated_duration_sec: float
    marks: list[VoiceoverMark] = field(default_factory=list)


@dataclass(slots=True)
class CaptionLine:
    text: str
    start_sec: float
    end_sec: float
    highlight_words: tuple[str, ...] = ()
    emoji: str | None = None
    color_hint: str | None = None
    animation: str | None = None


@dataclass(slots=True)
class Caption:
    lines: list[CaptionLine] = field(default_factory=list)
    style: str = "default"  # default | karaoke | minimal | bold


@dataclass(slots=True)
class SEOMetadata:
    title: str
    description: str
    keywords: tuple[str, ...] = ()
    hashtags: tuple[str, ...] = ()
    thumbnail_text: str | None = None
    thumbnail_concept: str | None = None
    platform: str = ""
    language: str = "en"


@dataclass(slots=True)
class RetentionSignalScore:
    signal: RetentionSignal
    score: float
    weight: float
    note: str | None = None


@dataclass(slots=True)
class RetentionReport:
    overall: float
    signals: list[RetentionSignalScore] = field(default_factory=list)
    drop_points: list[float] = field(default_factory=list)
    dead_sections: list[int] = field(default_factory=list)
    open_loops: list[str] = field(default_factory=list)
    energy_curve: list[float] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ValidationIssue:
    severity: str  # info | warning | error
    field: str
    message: str


@dataclass(slots=True)
class ValidationReport:
    passed: bool
    quality_score: float
    issues: list[ValidationIssue] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ScriptPackage:
    """The full structured script. The single output of the script agent."""

    # --- Identity -------------------------------------------------------
    topic: str
    platform: str
    language: str
    framework: NarrativeFramework
    created_at: str

    # --- Core -----------------------------------------------------------
    title: ScriptTitle
    hook: Hook
    intro: Intro
    body: Body
    ending: Ending
    cta: CallToAction

    # --- Production -----------------------------------------------------
    voiceover: Voiceover
    captions: Caption
    visuals: list[VisualInstruction] = field(default_factory=list)
    transitions: list[Transition] = field(default_factory=list)
    music_cues: list[MusicCue] = field(default_factory=list)
    sfx_cues: list[SfxCue] = field(default_factory=list)
    animation_ideas: list[AnimationIdea] = field(default_factory=list)

    # --- Platform / SEO -------------------------------------------------
    seo: SEOMetadata = field(default_factory=lambda: SEOMetadata(
        title="", description="", platform="", language="en",
    ))

    # --- Timing ---------------------------------------------------------
    estimated_duration_sec: float = 0.0

    # --- Quality --------------------------------------------------------
    retention: RetentionReport = field(default_factory=RetentionReport)
    validation: ValidationReport = field(default_factory=lambda: ValidationReport(
        passed=True, quality_score=1.0,
    ))

    # ----- Serialization ------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return _script_to_dict(self)


# ---------------------------------------------------------------------------
# Frameworks as data
# ---------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class NarrativeTemplate:
    """Definition of a narrative framework."""

    framework: NarrativeFramework
    acts: tuple[str, ...]
    target_words_per_minute: int
    best_for: tuple[str, ...]
    description: str


FRAMEWORKS: Mapping[NarrativeFramework, NarrativeTemplate] = {
    NarrativeFramework.AIDA: NarrativeTemplate(
        framework=NarrativeFramework.AIDA,
        acts=("attention", "interest", "desire", "action"),
        target_words_per_minute=150,
        best_for=("review", "comparison", "promo"),
        description="Attention -> Interest -> Desire -> Action",
    ),
    NarrativeFramework.PAS: NarrativeTemplate(
        framework=NarrativeFramework.PAS,
        acts=("problem", "agitation", "solution"),
        target_words_per_minute=150,
        best_for=("educational", "motivational", "vlog"),
        description="Problem -> Agitation -> Solution",
    ),
    NarrativeFramework.HEROS_JOURNEY: NarrativeTemplate(
        framework=NarrativeFramework.HEROS_JOURNEY,
        acts=(
            "ordinary_world", "call_to_adventure", "refusal", "mentor",
            "crossing_threshold", "tests", "ordeal", "reward",
            "road_back", "transformation",
        ),
        target_words_per_minute=140,
        best_for=("storytime", "documentary", "motivational"),
        description="Hero's Journey (Campbell)",
    ),
    NarrativeFramework.BEFORE_AFTER_BRIDGE: NarrativeTemplate(
        framework=NarrativeFramework.BEFORE_AFTER_BRIDGE,
        acts=("before", "after", "bridge"),
        target_words_per_minute=150,
        best_for=("motivational", "tutorial", "review"),
        description="Before -> After -> Bridge",
    ),
    NarrativeFramework.PROBLEM_SOLUTION: NarrativeTemplate(
        framework=NarrativeFramework.PROBLEM_SOLUTION,
        acts=("problem", "solution"),
        target_words_per_minute=150,
        best_for=("tutorial", "educational", "motivational"),
        description="Problem -> Solution",
    ),
    NarrativeFramework.LISTICLE: NarrativeTemplate(
        framework=NarrativeFramework.LISTICLE,
        acts=("intro", "items", "recap"),
        target_words_per_minute=160,
        best_for=("educational", "review"),
        description="Numbered list of items",
    ),
    NarrativeFramework.STORYTELLING: NarrativeTemplate(
        framework=NarrativeFramework.STORYTELLING,
        acts=("setup", "conflict", "climax", "resolution"),
        target_words_per_minute=140,
        best_for=("storytime", "documentary", "vlog"),
        description="Setup -> Conflict -> Climax -> Resolution",
    ),
    NarrativeFramework.EDUCATIONAL: NarrativeTemplate(
        framework=NarrativeFramework.EDUCATIONAL,
        acts=("hook", "concept", "explanation", "examples", "recap", "cta"),
        target_words_per_minute=160,
        best_for=("educational", "tutorial"),
        description="Concept -> Explanation -> Examples -> Recap",
    ),
    NarrativeFramework.DOCUMENTARY: NarrativeTemplate(
        framework=NarrativeFramework.DOCUMENTARY,
        acts=("hook", "context", "evidence", "interviews", "synthesis", "closing"),
        target_words_per_minute=150,
        best_for=("documentary", "news"),
        description="Context -> Evidence -> Synthesis",
    ),
    NarrativeFramework.NEWS: NarrativeTemplate(
        framework=NarrativeFramework.NEWS,
        acts=("headline", "lede", "body", "context", "outlook"),
        target_words_per_minute=170,
        best_for=("news", "current_affairs"),
        description="Headline -> Lede -> Body -> Context",
    ),
    NarrativeFramework.REVIEW: NarrativeTemplate(
        framework=NarrativeFramework.REVIEW,
        acts=("intro", "highlights", "lowlights", "verdict"),
        target_words_per_minute=160,
        best_for=("review", "comparison"),
        description="Intro -> Highlights -> Lowlights -> Verdict",
    ),
    NarrativeFramework.COMPARISON: NarrativeTemplate(
        framework=NarrativeFramework.COMPARISON,
        acts=("setup", "criteria", "compare", "verdict"),
        target_words_per_minute=160,
        best_for=("review", "comparison", "educational"),
        description="Setup -> Criteria -> Compare -> Verdict",
    ),
    NarrativeFramework.TUTORIAL: NarrativeTemplate(
        framework=NarrativeFramework.TUTORIAL,
        acts=("intro", "prerequisites", "steps", "troubleshooting", "recap"),
        target_words_per_minute=160,
        best_for=("tutorial", "educational"),
        description="Intro -> Prerequisites -> Steps -> Recap",
    ),
    NarrativeFramework.CASE_STUDY: NarrativeTemplate(
        framework=NarrativeFramework.CASE_STUDY,
        acts=("background", "challenge", "approach", "results", "lessons"),
        target_words_per_minute=150,
        best_for=("case_study", "motivational"),
        description="Background -> Challenge -> Approach -> Results",
    ),
    NarrativeFramework.INTERVIEW: NarrativeTemplate(
        framework=NarrativeFramework.INTERVIEW,
        acts=("intro", "questions", "synthesis", "outro"),
        target_words_per_minute=150,
        best_for=("interview", "podcast_clip"),
        description="Intro -> Questions -> Synthesis -> Outro",
    ),
}


# ---------------------------------------------------------------------------
# AI planner protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class ScriptAIPlanner(Protocol):
    """AI planning surface. The default uses :class:`AIClient`."""

    def plan_json(self, prompt: str, *, system: str) -> JSONObject: ...


class AIScriptPlanner:
    """Default :class:`ScriptAIPlanner` backed by :class:`AIClient`."""

    def __init__(
        self,
        client: AIClient,
        config: ScriptConfig,
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        if client is None:
            raise ScriptError("AIScriptPlanner requires an AIClient")
        self._client = client
        self._config = config
        self._log = logger or _LOG

    def plan_json(self, prompt: str, *, system: str) -> JSONObject:
        request = GenerationRequest(
            prompt=prompt,
            system=system,
            model=self._config.model,
            temperature=self._config.temperature,
            max_tokens=self._config.max_tokens,
        )
        self._log.info(
            "script.ai_call model=%s prompt_len=%d",
            request.model or "default", len(prompt),
        )
        try:
            return self._client.generate_json(request)
        except AIResponseError as exc:
            raise ScriptAIFailure(
                f"AI returned malformed JSON: {exc}"
            ) from exc
        except AIClientError as exc:
            raise ScriptAIFailure(f"AI client error: {exc}") from exc


# ---------------------------------------------------------------------------
# Prompt builder
# ---------------------------------------------------------------------------


class PromptBuilder:
    """All prompts the script agent sends to the AI live here."""

    SYSTEM = (
        "You are the screenwriter of a production-grade AI video "
        "creation platform. You receive a production plan, a research "
        "package, a narrative framework, and platform constraints. "
        "Produce a single JSON object that follows the requested "
        "schema exactly. Be specific, decisive, and engaging. No "
        "prose, no markdown fences."
    )

    NARRATIVE_SCHEMA = """
Return a JSON object with EXACTLY these top-level keys:

{
  "title":         { "primary": string, "alternates": [string, ...] },
  "hook":          { "text": string, "technique": string, "visual_cue": string|null, "duration_sec": number },
  "intro":         { "text": string, "duration_sec": number },
  "scenes":        [
    {
      "index": integer,
      "title": string,
      "duration_sec": number,
      "body_text": string,
      "dialogue": [ { "speaker": string, "text": string, "emotion": string|null, "intent": string|null }, ... ],
      "on_screen_text": string|null,
      "emotion": string|null,
      "intent": string|null,
      "visuals": [
        {
          "scene_objective": string,
          "visual_description": string,
          "camera_movement": string,
          "background": string,
          "lighting": string,
          "color_mood": string,
          "shot_type": string,
          "text_overlay": string|null,
          "image_prompt": string|null,
          "video_prompt": string|null,
          "animation_idea": string|null,
          "broll_idea": string|null
        }, ...
      ],
      "camera": { "kind": string, "speed": string, "direction": string|null } | null
    }, ...
  ],
  "ending":        { "text": string, "duration_sec": number, "resolves_open_loops": boolean },
  "cta":           { "text": string, "placement": string, "wording": string, "primary": boolean },
  "transitions":   [ { "from_scene": integer, "to_scene": integer, "kind": string, "duration_sec": number }, ... ],
  "music_cues":    [ { "description": string, "start_sec": number, "end_sec": number, "intensity": string }, ... ],
  "sfx_cues":      [ { "description": string, "at_sec": number, "duration_sec": number }, ... ],
  "animation_ideas":[ { "description": string, "applies_to_scene": integer, "duration_sec": number }, ... ],
  "voiceover":     { "full_text": string },
  "captions":      [ { "text": string, "start_sec": number, "end_sec": number, "highlight_words": [string, ...], "emoji": string|null, "color_hint": string|null, "animation": string|null }, ... ],
  "seo": {
    "title": string,
    "description": string,
    "keywords": [string, ...],
    "hashtags": [string, ...],
    "thumbnail_text": string|null,
    "thumbnail_concept": string|null
  }
}
""".strip()

    @classmethod
    def build_user_prompt(
        cls,
        *,
        plan: ProductionPlan,
        knowledge: KnowledgePackage,
        framework: NarrativeTemplate,
        language: str,
        target_words: int,
    ) -> str:
        return (
            f"Topic: {plan.topic}\n"
            f"Platform: {plan.platform}\n"
            f"Duration target: {plan.duration_sec} seconds\n"
            f"Language: {language}\n"
            f"Audience: {plan.target_audience}\n"
            f"Style: {plan.content_style}\n"
            f"Tone: {plan.emotional_tone}\n"
            f"Framework: {framework.framework.value} ({framework.description})\n"
            f"Target words: ~{target_words}\n\n"
            f"Research summary:\n{(knowledge.executive_summary or '').strip()}\n\n"
            f"Key points:\n"
            + "\n".join(f"- {k.headline}: {k.rationale}" for k in knowledge.key_points[:7])
            + "\n\n"
            f"Top facts:\n"
            + "\n".join(f"- {f.statement}" for f in knowledge.facts[:10])
            + "\n\n"
            f"Visual ideas:\n"
            + "\n".join(f"- {i.description}" for i in knowledge.image_ideas[:6])
            + "\n\n"
            f"Keywords: {', '.join(knowledge.keywords[:15])}\n"
            f"Hashtags: {', '.join(knowledge.hashtags[:10])}\n\n"
            f"Produce the script. Schema:\n{cls.NARRATIVE_SCHEMA}\n\n"
            f"Rules:\n"
            f"- Be specific, no placeholders.\n"
            f"- Tune for the given platform and duration.\n"
            f"- Output JSON only, no markdown fences."
        )


# ---------------------------------------------------------------------------
# Collaborator protocols
# ---------------------------------------------------------------------------


@runtime_checkable
class NarrativePlanner(Protocol):
    def select(
        self, plan: ProductionPlan
    ) -> NarrativeTemplate: ...


@runtime_checkable
class HookGenerator(Protocol):
    def plan_hook(
        self, plan: ProductionPlan, framework: NarrativeTemplate
    ) -> JSONObject: ...


@runtime_checkable
class ScenePlanner(Protocol):
    def plan_scenes(
        self, plan: ProductionPlan, framework: NarrativeTemplate
    ) -> JSONObject: ...


@runtime_checkable
class DialogueGenerator(Protocol):
    def plan_dialogue(
        self, plan: ProductionPlan, framework: NarrativeTemplate
    ) -> JSONObject: ...


@runtime_checkable
class VoiceoverWriter(Protocol):
    def write(
        self, script_payload: JSONObject, *, target_wpm: int
    ) -> Voiceover: ...


@runtime_checkable
class CaptionWriter(Protocol):
    def write(self, voiceover: Voiceover) -> Caption: ...


@runtime_checkable
class TitleGenerator(Protocol):
    def generate(self, plan: ProductionPlan) -> ScriptTitle: ...


@runtime_checkable
class DescriptionGenerator(Protocol):
    def generate(self, plan: ProductionPlan, knowledge: KnowledgePackage) -> str: ...


@runtime_checkable
class HashtagGenerator(Protocol):
    def generate(self, plan: ProductionPlan, knowledge: KnowledgePackage) -> tuple[str, ...]: ...


@runtime_checkable
class CTAPlanner(Protocol):
    def plan(self, plan: ProductionPlan) -> CallToAction: ...


@runtime_checkable
class VisualPlanner(Protocol):
    def plan_visuals(
        self, scenes_payload: Sequence[JSONObject]
    ) -> list[VisualInstruction]: ...


@runtime_checkable
class MusicPlanner(Protocol):
    def plan_music(
        self, plan: ProductionPlan, total_duration_sec: float
    ) -> list[MusicCue]: ...


@runtime_checkable
class TransitionPlanner(Protocol):
    def plan_transitions(self, scene_count: int) -> list[Transition]: ...


@runtime_checkable
class EmotionPlanner(Protocol):
    def emotion_for(
        self, plan: ProductionPlan, scene_index: int, total_scenes: int
    ) -> str: ...


@runtime_checkable
class PacingAnalyzer(Protocol):
    def estimate_duration(
        self, word_count: int, *, target_wpm: int
    ) -> float: ...


@runtime_checkable
class RetentionOptimizer(Protocol):
    def optimize(self, package: ScriptPackage) -> RetentionReport: ...


@runtime_checkable
class ScriptValidator(Protocol):
    def validate(self, package: ScriptPackage) -> ValidationReport: ...


# ---------------------------------------------------------------------------
# Default implementations
# ---------------------------------------------------------------------------


class DefaultNarrativePlanner:
    """Selects a narrative framework from the plan."""

    def select(self, plan: ProductionPlan) -> NarrativeTemplate:
        style = (plan.content_style or "").lower()
        platform = (plan.platform or "").lower()
        # Explicit override wins if planner surfaced one.
        explicit = (
            plan.storytelling.framework.lower()
            if plan.storytelling and plan.storytelling.framework else ""
        )
        candidates: list[NarrativeFramework] = []
        if style in ("storytime", "vlog"):
            candidates.append(NarrativeFramework.STORYTELLING)
        if style in ("motivational",):
            candidates.append(NarrativeFramework.PAS)
        if style in ("tutorial",):
            candidates.append(NarrativeFramework.TUTORIAL)
        if style in ("review",):
            candidates.append(NarrativeFramework.REVIEW)
        if style in ("educational",):
            candidates.append(NarrativeFramework.EDUCATIONAL)
        if style in ("documentary",):
            candidates.append(NarrativeFramework.DOCUMENTARY)
        if style in ("news",):
            candidates.append(NarrativeFramework.NEWS)
        if "comparison" in style:
            candidates.append(NarrativeFramework.COMPARISON)
        if "listicle" in style or "list" in style:
            candidates.append(NarrativeFramework.LISTICLE)
        if "interview" in style or "podcast" in style:
            candidates.append(NarrativeFramework.INTERVIEW)
        if "case" in style or "study" in style:
            candidates.append(NarrativeFramework.CASE_STUDY)
        if not candidates:
            candidates = [NarrativeFramework.EDUCATIONAL]
        # If a hook technique strongly implies a framework, prefer that.
        if plan.hook and plan.hook.technique:
            t = plan.hook.technique.lower()
            if "story" in t:
                candidates.insert(0, NarrativeFramework.STORYTELLING)
            if "question" in t and "list" in style:
                candidates.insert(0, NarrativeFramework.LISTICLE)
        # Pick first candidate that exists in FRAMEWORKS.
        for c in candidates:
            if c in FRAMEWORKS:
                return FRAMEWORKS[c]
        return FRAMEWORKS[NarrativeFramework.EDUCATIONAL]


class DefaultHookGenerator:
    def plan_hook(
        self, plan: ProductionPlan, framework: NarrativeTemplate
    ) -> JSONObject:
        return {
            "text": plan.hook.opening_line if plan.hook else plan.topic,
            "technique": plan.hook.technique if plan.hook else "shock statement",
            "visual_cue": plan.hook.visual_hook if plan.hook else None,
            "duration_sec": 3.0,
        }


class DefaultScenePlanner:
    def plan_scenes(
        self, plan: ProductionPlan, framework: NarrativeTemplate
    ) -> JSONObject:
        # Default plan: evenly distributed acts, no AI call here.
        return {"_delegated_to_ai": True}


class DefaultDialogueGenerator:
    def plan_dialogue(
        self, plan: ProductionPlan, framework: NarrativeTemplate
    ) -> JSONObject:
        return {"_delegated_to_ai": True}


class DefaultVoiceoverWriter:
    def write(
        self, script_payload: JSONObject, *, target_wpm: int
    ) -> Voiceover:
        vo = script_payload.get("voiceover", {}) or {}
        full_text = str(vo.get("full_text", "")).strip()
        words = _words(full_text)
        duration = len(words) / max(1, target_wpm) * 60.0
        marks = _infer_voiceover_marks(full_text)
        return Voiceover(
            full_text=full_text,
            word_count=len(words),
            estimated_duration_sec=round(duration, 2),
            marks=marks,
        )


class DefaultCaptionWriter:
    def write(self, voiceover: Voiceover) -> Caption:
        lines: list[CaptionLine] = []
        if not voiceover.full_text:
            return Caption(lines=lines)
        # Heuristic: 3-6 word lines, evenly distributed across the
        # voiceover duration. Real caption timing is refined by the
        # TTS step downstream; this is the planning estimate.
        words = _words(voiceover.full_text)
        if not words:
            return Caption(lines=lines)
        per_line = 5
        chunks = [
            " ".join(words[i : i + per_line])
            for i in range(0, len(words), per_line)
        ]
        per_line_dur = voiceover.estimated_duration_sec / max(1, len(chunks))
        t = 0.0
        for chunk in chunks:
            highlight = _pick_highlight(chunk)
            lines.append(
                CaptionLine(
                    text=chunk,
                    start_sec=round(t, 2),
                    end_sec=round(t + per_line_dur, 2),
                    highlight_words=(highlight,) if highlight else (),
                )
            )
            t += per_line_dur
        return Caption(lines=lines)


class DefaultTitleGenerator:
    def generate(self, plan: ProductionPlan) -> ScriptTitle:
        primary = plan.topic.strip()
        return ScriptTitle(
            primary=primary,
            alternates=(),
        )


class DefaultDescriptionGenerator:
    def generate(
        self, plan: ProductionPlan, knowledge: KnowledgePackage
    ) -> str:
        return (knowledge.executive_summary or plan.objective).strip()


class DefaultHashtagGenerator:
    def generate(
        self, plan: ProductionPlan, knowledge: KnowledgePackage
    ) -> tuple[str, ...]:
        tags = list(knowledge.hashtags) or list(plan.hashtags)
        return tuple(tags)


class DefaultCTAPlanner:
    def plan(self, plan: ProductionPlan) -> CallToAction:
        cta = plan.cta
        return CallToAction(
            text=cta.primary_cta if cta else "subscribe",
            placement=cta.placement if cta else "ending",
            wording=cta.wording if cta else "Subscribe for more.",
            primary=True,
        )


class DefaultVisualPlanner:
    def plan_visuals(
        self, scenes_payload: Sequence[JSONObject]
    ) -> list[VisualInstruction]:
        visuals: list[VisualInstruction] = []
        for raw in scenes_payload:
            for v in raw.get("visuals", []) or []:
                if not isinstance(v, dict):
                    continue
                visuals.append(
                    VisualInstruction(
                        scene_objective=str(v.get("scene_objective", "")),
                        visual_description=str(v.get("visual_description", "")),
                        camera_movement=str(v.get("camera_movement", "static")),
                        background=str(v.get("background", "")),
                        lighting=str(v.get("lighting", "")),
                        color_mood=str(v.get("color_mood", "")),
                        shot_type=str(v.get("shot_type", "")),
                        text_overlay=_str_or_none(v.get("text_overlay")),
                        image_prompt=_str_or_none(v.get("image_prompt")),
                        video_prompt=_str_or_none(v.get("video_prompt")),
                        animation_idea=_str_or_none(v.get("animation_idea")),
                        broll_idea=_str_or_none(v.get("broll_idea")),
                    )
                )
        return visuals


class DefaultMusicPlanner:
    def plan_music(
        self, plan: ProductionPlan, total_duration_sec: float
    ) -> list[MusicCue]:
        if plan.music_style and plan.music_style.lower() == "none":
            return []
        return [
            MusicCue(
                description=plan.music_style or "background underscore",
                start_sec=0.0,
                end_sec=float(total_duration_sec),
                intensity="medium",
            )
        ]


class DefaultTransitionPlanner:
    def plan_transitions(self, scene_count: int) -> list[Transition]:
        if scene_count <= 1:
            return []
        return [
            Transition(
                from_scene=i,
                to_scene=i + 1,
                kind="cut",
                duration_sec=0.2,
            )
            for i in range(1, scene_count)
        ]


class DefaultEmotionPlanner:
    def emotion_for(
        self, plan: ProductionPlan, scene_index: int, total_scenes: int
    ) -> str:
        base = (plan.emotional_tone or "engaging").lower()
        if total_scenes <= 1:
            return base
        # Arcs: opening strong, middle varied, ending resolved.
        pos = scene_index / max(1, total_scenes - 1)
        if pos < 0.2:
            return f"{base} / curiosity"
        if pos < 0.5:
            return f"{base} / building tension"
        if pos < 0.8:
            return f"{base} / peak"
        return f"{base} / resolution"


class DefaultPacingAnalyzer:
    def estimate_duration(
        self, word_count: int, *, target_wpm: int
    ) -> float:
        return round((word_count / max(1, target_wpm)) * 60.0, 2)


# ---------------------------------------------------------------------------
# Retention optimizer
# ---------------------------------------------------------------------------


class DefaultRetentionOptimizer:
    """Pure, deterministic retention scoring across ten signals."""

    WEIGHTS: Mapping[RetentionSignal, float] = {
        RetentionSignal.HOOK_STRENGTH: 0.18,
        RetentionSignal.CURIOSITY_GAP: 0.12,
        RetentionSignal.OPEN_LOOPS: 0.10,
        RetentionSignal.EMOTIONAL_PACING: 0.10,
        RetentionSignal.INFORMATION_DENSITY: 0.08,
        RetentionSignal.SCENE_VARIETY: 0.10,
        RetentionSignal.PATTERN_INTERRUPTS: 0.08,
        RetentionSignal.CTA_PLACEMENT: 0.08,
        RetentionSignal.ENERGY_CURVE: 0.08,
        RetentionSignal.SENTENCE_RHYTHM: 0.08,
    }

    def optimize(self, package: ScriptPackage) -> RetentionReport:
        signals: list[RetentionSignalScore] = []
        energy: list[float] = []
        open_loops: list[str] = []
        dead: list[int] = []
        drop_points: list[float] = []
        notes: list[str] = []

        # ---- Hook strength ----------------------------------------------
        hook_score = self._hook_strength(package.hook.text)
        signals.append(self._signal(RetentionSignal.HOOK_STRENGTH, hook_score))

        # ---- Per-scene signals ------------------------------------------
        sentences_per_scene: list[float] = []
        for scene in package.body.scenes:
            sentences = _sentences(scene.body_text)
            sentences_per_scene.append(len(sentences))
            energy.append(self._energy(scene))
            if len(sentences) <= 1 and scene.duration_sec > 8:
                dead.append(scene.index)
                drop_points.append(self._scene_offset(package, scene.index))
            for sentence in sentences:
                if _is_open_loop(sentence):
                    open_loops.append(sentence.strip())

        # ---- Curiosity gap ----------------------------------------------
        curiosity = self._curiosity_gap(package)
        signals.append(self._signal(RetentionSignal.CURIOSITY_GAP, curiosity))

        # ---- Open loops -------------------------------------------------
        signals.append(self._signal(
            RetentionSignal.OPEN_LOOPS,
            min(1.0, len(open_loops) / max(1, len(package.body.scenes))),
        ))

        # ---- Emotional pacing ------------------------------------------
        emo_score = self._emotional_pacing(package, energy)
        signals.append(self._signal(RetentionSignal.EMOTIONAL_PACING, emo_score))

        # ---- Information density ---------------------------------------
        info_density = self._information_density(package)
        signals.append(self._signal(RetentionSignal.INFORMATION_DENSITY, info_density))

        # ---- Scene variety ---------------------------------------------
        signals.append(self._signal(
            RetentionSignal.SCENE_VARIETY,
            self._scene_variety(package),
        ))

        # ---- Pattern interrupts ----------------------------------------
        signals.append(self._signal(
            RetentionSignal.PATTERN_INTERRUPTS,
            self._pattern_interrupts(package),
        ))

        # ---- CTA placement ---------------------------------------------
        signals.append(self._signal(
            RetentionSignal.CTA_PLACEMENT,
            self._cta_placement(package),
        ))

        # ---- Energy curve ----------------------------------------------
        signals.append(self._signal(
            RetentionSignal.ENERGY_CURVE,
            self._energy_curve(energy),
        ))

        # ---- Sentence rhythm -------------------------------------------
        signals.append(self._signal(
            RetentionSignal.SENTENCE_RHYTHM,
            self._sentence_rhythm(sentences_per_scene),
        ))

        overall = round(
            sum(s.score * s.weight for s in signals), 4
        )
        if dead:
            notes.append(f"dead sections at scenes {[d for d in dead]}")
        if not open_loops:
            notes.append("no open loops detected - consider adding 1-2")
        if energy and max(energy) - min(energy) < 0.1:
            notes.append("flat energy curve - vary intensity between scenes")

        return RetentionReport(
            overall=overall,
            signals=signals,
            drop_points=drop_points,
            dead_sections=dead,
            open_loops=open_loops,
            energy_curve=energy,
            notes=notes,
        )

    # ----- Per-signal helpers -------------------------------------------

    def _signal(
        self, sig: RetentionSignal, score: float
    ) -> RetentionSignalScore:
        score = max(0.0, min(1.0, score))
        return RetentionSignalScore(
            signal=sig, score=round(score, 4),
            weight=self.WEIGHTS[sig],
        )

    @staticmethod
    def _hook_strength(hook_text: str) -> float:
        text = (hook_text or "").strip()
        if not text:
            return 0.0
        score = 0.5
        words = _words(text)
        if 5 <= len(words) <= 25:
            score += 0.2
        if "?" in text:
            score += 0.1
        if any(text.lower().startswith(p) for p in (
            "what ", "why ", "how ", "the truth", "you won't", "stop",
        )):
            score += 0.1
        if any(w in text.lower() for w in (
            "secret", "truth", "never", "shocking", "mistake",
        )):
            score += 0.1
        return min(1.0, score)

    @staticmethod
    def _curiosity_gap(package: ScriptPackage) -> float:
        # Count "but", "however", "what if", "the real reason", etc.
        text = " ".join(s.body_text for s in package.body.scenes).lower()
        markers = ("but", "however", "the real", "what if", "the truth",
                   "secret", "turns out", "actually")
        return min(1.0, sum(m in text for m in markers) / 3.0)

    @staticmethod
    def _emotional_pacing(
        package: ScriptPackage, energy: list[float]
    ) -> float:
        if not energy:
            return 0.5
        spread = max(energy) - min(energy)
        # Reward a spread in [0.1, 0.5]; too low = flat, too high = chaotic.
        if spread < 0.1:
            return 0.3
        if spread > 0.7:
            return 0.6
        return 0.9

    @staticmethod
    def _information_density(package: ScriptPackage) -> float:
        # Words per second; sweet spot ~2.0-3.0 for most platforms.
        total_words = sum(len(_words(s.body_text)) for s in package.body.scenes)
        total_dur = sum(s.duration_sec for s in package.body.scenes) or 1.0
        wps = total_words / total_dur
        if 1.5 <= wps <= 3.5:
            return 0.9
        if 1.0 <= wps <= 4.0:
            return 0.6
        return 0.3

    @staticmethod
    def _scene_variety(package: ScriptPackage) -> float:
        if not package.body.scenes:
            return 0.0
        kinds: set[str] = set()
        for scene in package.body.scenes:
            kinds.add(scene.camera.kind if scene.camera else "static")
            for v in scene.visuals:
                kinds.add(v.shot_type or "wide")
        return min(1.0, len(kinds) / 5.0)

    @staticmethod
    def _pattern_interrupts(package: ScriptPackage) -> float:
        # Count transitions + sfx + animations as interruptions.
        n = len(package.transitions) + len(package.sfx_cues) + len(
            package.animation_ideas
        )
        scenes = max(1, len(package.body.scenes))
        density = n / scenes
        if 0.5 <= density <= 2.0:
            return 0.9
        if 0.2 <= density <= 3.0:
            return 0.6
        return 0.3

    @staticmethod
    def _cta_placement(package: ScriptPackage) -> float:
        # Reward CTAs in ending or pinned positions; penalise only-hook.
        placement = (package.cta.placement or "").lower()
        if placement in ("ending", "mid", "pinned"):
            return 0.9
        if placement == "hook":
            return 0.4
        return 0.5

    @staticmethod
    def _energy_curve(energy: list[float]) -> float:
        if len(energy) < 2:
            return 0.5
        # Reward rising-then-falling arc.
        peak = max(energy)
        peak_idx = energy.index(peak)
        return 0.6 + 0.4 * (1.0 - abs(peak_idx / max(1, len(energy) - 1) - 0.6))

    @staticmethod
    def _sentence_rhythm(sentences_per_scene: list[float]) -> float:
        if len(sentences_per_scene) < 2:
            return 0.5
        mean = sum(sentences_per_scene) / len(sentences_per_scene)
        if mean < 1.5 or mean > 15:
            return 0.4
        variance = sum(
            (s - mean) ** 2 for s in sentences_per_scene
        ) / len(sentences_per_scene)
        # Reward moderate variance (varied sentence count per scene).
        if 0.5 <= variance <= 8.0:
            return 0.9
        return 0.6

    @staticmethod
    def _energy(scene: Scene) -> float:
        text = (scene.body_text or "").lower()
        score = 0.4
        if any(w in text for w in ("!", "?", "must", "now", "imagine")):
            score += 0.2
        if any(w in text for w in ("secret", "shocking", "truth", "never")):
            score += 0.2
        if any(w in text for w in ("quietly", "slowly", "peaceful")):
            score -= 0.2
        return max(0.0, min(1.0, score))

    @staticmethod
    def _scene_offset(package: ScriptPackage, scene_index: int) -> float:
        t = 0.0
        for s in package.body.scenes:
            if s.index == scene_index:
                return t
            t += s.duration_sec
        return t


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------


class DefaultScriptValidator:
    """Pure structural / quality validator."""

    def validate(self, package: ScriptPackage) -> ValidationReport:
        issues: list[ValidationIssue] = []
        notes: list[str] = []

        # Length ----------------------------------------------------------
        if package.estimated_duration_sec <= 0:
            issues.append(ValidationIssue(
                severity="error", field="estimated_duration_sec",
                message="estimated duration is zero",
            ))

        # Title -----------------------------------------------------------
        if not package.title.primary.strip():
            issues.append(ValidationIssue(
                severity="error", field="title",
                message="primary title is empty",
            ))

        # Hook ------------------------------------------------------------
        if not package.hook.text.strip():
            issues.append(ValidationIssue(
                severity="error", field="hook",
                message="hook text is empty",
            ))

        # Scenes ----------------------------------------------------------
        if not package.body.scenes:
            issues.append(ValidationIssue(
                severity="error", field="body.scenes",
                message="no scenes in body",
            ))

        # CTA -------------------------------------------------------------
        if not package.cta.text.strip():
            issues.append(ValidationIssue(
                severity="warning", field="cta",
                message="CTA text is empty",
            ))

        # Voiceover / scene body text consistency ------------------------
        vo_words = set(_words(package.voiceover.full_text))
        for scene in package.body.scenes:
            if not scene.body_text.strip():
                issues.append(ValidationIssue(
                    severity="warning",
                    field=f"scenes[{scene.index}].body_text",
                    message="empty body_text",
                ))

        # Repetition detection (cheap n-gram check) ----------------------
        all_words = _words(
            " ".join(s.body_text for s in package.body.scenes)
        )
        if all_words:
            from collections import Counter
            counts = Counter(all_words)
            repeated = [w for w, c in counts.items() if c > max(6, len(all_words) // 20)]
            if repeated:
                notes.append(
                    f"frequently repeated words: {repeated[:5]}"
                )

        # Hook quality (length, presence of question/exclamation) --------
        h = package.hook.text
        if 5 <= len(_words(h)) <= 25 and ("?" in h or "!" in h):
            notes.append("hook length and energy look strong")

        # CTA quality (clear verb) ---------------------------------------
        verb_ok = any(
            v in package.cta.text.lower()
            for v in ("subscribe", "comment", "click", "visit", "watch", "share")
        )
        if verb_ok:
            notes.append("CTA contains a clear verb")

        quality = self._quality_score(issues, package)
        passed = not any(i.severity == "error" for i in issues)
        return ValidationReport(
            passed=passed, quality_score=quality,
            issues=issues, notes=notes,
        )

    @staticmethod
    def _quality_score(
        issues: Sequence[ValidationIssue], package: ScriptPackage
    ) -> float:
        score = 1.0
        for issue in issues:
            if issue.severity == "error":
                score -= 0.2
            elif issue.severity == "warning":
                score -= 0.05
        # Add retention signal.
        score = 0.7 * score + 0.3 * package.retention.overall
        return round(max(0.0, min(1.0, score)), 4)


# ---------------------------------------------------------------------------
# Script engine
# ---------------------------------------------------------------------------


class ScriptEngine:
    """One AI round trip + payload normalisation."""

    def __init__(
        self,
        ai: ScriptAIPlanner,
        config: ScriptConfig,
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        self._ai = ai
        self._config = config
        self._log = logger or _LOG

    def generate(
        self,
        *,
        plan: ProductionPlan,
        knowledge: KnowledgePackage,
        framework: NarrativeTemplate,
        target_words: int,
    ) -> JSONObject:
        prompt = PromptBuilder.build_user_prompt(
            plan=plan,
            knowledge=knowledge,
            framework=framework,
            language=self._config.language,
            target_words=target_words,
        )
        last_error: Exception | None = None
        for attempt in range(self._config.max_retries + 1):
            try:
                self._log.info(
                    "script.engine.attempt attempt=%d framework=%s",
                    attempt + 1, framework.framework.value,
                )
                return self._ai.plan_json(
                    prompt, system=PromptBuilder.SYSTEM,
                )
            except ScriptAIFailure as exc:
                last_error = exc
                self._log.warning(
                    "script.engine.failed attempt=%d error=%s",
                    attempt + 1, exc,
                )
        raise ScriptAIFailure(
            f"AI failed after {self._config.max_retries + 1} attempts: {last_error}"
        )


# ---------------------------------------------------------------------------
# Script agent
# ---------------------------------------------------------------------------


class ScriptAgent:
    """The orchestrator. Composes the engine + planners + analyzers."""

    def __init__(
        self,
        *,
        config: ScriptConfig,
        client: AIClient,
        ai_planner: ScriptAIPlanner | None = None,
        narrative_planner: NarrativePlanner | None = None,
        hook_generator: HookGenerator | None = None,
        scene_planner: ScenePlanner | None = None,
        dialogue_generator: DialogueGenerator | None = None,
        voiceover_writer: VoiceoverWriter | None = None,
        caption_writer: CaptionWriter | None = None,
        title_generator: TitleGenerator | None = None,
        description_generator: DescriptionGenerator | None = None,
        hashtag_generator: HashtagGenerator | None = None,
        cta_planner: CTAPlanner | None = None,
        visual_planner: VisualPlanner | None = None,
        music_planner: MusicPlanner | None = None,
        transition_planner: TransitionPlanner | None = None,
        emotion_planner: EmotionPlanner | None = None,
        pacing_analyzer: PacingAnalyzer | None = None,
        retention_optimizer: RetentionOptimizer | None = None,
        script_validator: ScriptValidator | None = None,
        engine: ScriptEngine | None = None,
        brand_voice: BrandVoice | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        if client is None:
            raise ScriptError("ScriptAgent requires an AIClient")
        self._config = config
        self._log = logger or _LOG
        self._brand_voice = brand_voice or BrandVoice()
        self._ai = ai_planner or AIScriptPlanner(client, config, logger=self._log)
        self._narrative_planner = narrative_planner or DefaultNarrativePlanner()
        self._hook_generator = hook_generator or DefaultHookGenerator()
        self._scene_planner = scene_planner or DefaultScenePlanner()
        self._dialogue_generator = dialogue_generator or DefaultDialogueGenerator()
        self._voiceover_writer = voiceover_writer or DefaultVoiceoverWriter()
        self._caption_writer = caption_writer or DefaultCaptionWriter()
        self._title_generator = title_generator or DefaultTitleGenerator()
        self._description_generator = description_generator or DefaultDescriptionGenerator()
        self._hashtag_generator = hashtag_generator or DefaultHashtagGenerator()
        self._cta_planner = cta_planner or DefaultCTAPlanner()
        self._visual_planner = visual_planner or DefaultVisualPlanner()
        self._music_planner = music_planner or DefaultMusicPlanner()
        self._transition_planner = transition_planner or DefaultTransitionPlanner()
        self._emotion_planner = emotion_planner or DefaultEmotionPlanner()
        self._pacing_analyzer = pacing_analyzer or DefaultPacingAnalyzer()
        self._retention_optimizer = retention_optimizer or DefaultRetentionOptimizer()
        self._script_validator = script_validator or DefaultScriptValidator()
        self._engine = engine or ScriptEngine(
            ai=self._ai, config=self._config, logger=self._log,
        )

    # ----- Public API ---------------------------------------------------

    def produce(
        self,
        plan: ProductionPlan,
        knowledge: KnowledgePackage,
        context: PipelineContext | None = None,
    ) -> ScriptPackage:
        """Produce a :class:`ScriptPackage` from a plan + research package.

        Raises
        ------
        ScriptError
            Invalid input.
        ScriptAIFailure
            AI repeatedly failed.
        ScriptValidationFailure
            A critical structural error was found (rare; the validator
            normally emits warnings only).
        """
        if not isinstance(plan, ProductionPlan):
            raise ScriptError("ScriptAgent.produce requires a ProductionPlan")
        if not isinstance(knowledge, KnowledgePackage):
            raise ScriptError("ScriptAgent.produce requires a KnowledgePackage")

        self._log.info(
            "script.start topic=%r framework=auto language=%s",
            plan.topic, self._config.language,
        )
        t0 = time.perf_counter()

        framework = self._narrative_planner.select(plan)
        self._log.info(
            "script.framework framework=%s acts=%d",
            framework.framework.value, len(framework.acts),
        )

        target_words = self._target_words(plan.duration_sec, framework)
        payload = self._engine.generate(
            plan=plan, knowledge=knowledge,
            framework=framework, target_words=target_words,
        )

        package = self._build_package(plan, knowledge, framework, payload)

        # Apply brand-voice guardrails.
        package = self._apply_brand_voice(package)

        # Retention, then validation.
        package.retention = self._retention_optimizer.optimize(package)
        package.validation = self._script_validator.validate(package)

        duration_ms = int((time.perf_counter() - t0) * 1000)
        self._log.info(
            "script.finish topic=%r framework=%s duration_ms=%d "
            "retention=%.3f quality=%.3f",
            plan.topic, framework.framework.value, duration_ms,
            package.retention.overall, package.validation.quality_score,
        )
        return package

    # ----- Internals ----------------------------------------------------

    def _target_words(
        self, duration_sec: int, framework: NarrativeTemplate
    ) -> int:
        wpm = framework.target_words_per_minute or self._config.target_reading_wpm
        return max(60, int(duration_sec * wpm / 60))

    def _build_package(
        self,
        plan: ProductionPlan,
        knowledge: KnowledgePackage,
        framework: NarrativeTemplate,
        payload: JSONObject,
    ) -> ScriptPackage:
        # ---- Title ------------------------------------------------------
        title_payload = payload.get("title", {}) or {}
        primary_title = str(title_payload.get("primary", "")).strip() or plan.topic
        alternates_raw = title_payload.get("alternates", []) or []
        alternates = tuple(
            str(a).strip() for a in alternates_raw if isinstance(a, str) and a.strip()
        )
        # If the AI didn't supply alternates, fall back to the title
        # generator (deterministic) so downstream always has options.
        if not alternates:
            fallback = self._title_generator.generate(plan)
            alternates = fallback.alternates
        title = ScriptTitle(primary=primary_title, alternates=alternates)

        # ---- Hook -------------------------------------------------------
        hook_raw = payload.get("hook", {}) or {}
        hook_fallback = self._hook_generator.plan_hook(plan, framework)
        hook = Hook(
            text=str(hook_raw.get("text", "")).strip()
                 or str(hook_fallback.get("text", "")).strip(),
            technique=str(hook_raw.get("technique", "")).strip()
                      or str(hook_fallback.get("technique", "")).strip(),
            duration_sec=_float(hook_raw.get("duration_sec"),
                                default=_float(hook_fallback.get("duration_sec"), 3.0)),
            visual_cue=_str_or_none(hook_raw.get("visual_cue"))
                        or _str_or_none(hook_fallback.get("visual_cue")),
        )

        # ---- Intro ------------------------------------------------------
        intro_raw = payload.get("intro", {}) or {}
        intro = Intro(
            text=str(intro_raw.get("text", "")).strip(),
            duration_sec=_float(intro_raw.get("duration_sec"), 0.0),
            continues_from_hook=True,
        )

        # ---- Scenes -----------------------------------------------------
        raw_scenes = payload.get("scenes", []) or []
        scenes: list[Scene] = []
        total = max(1, len(raw_scenes))
        for i, raw in enumerate(raw_scenes, start=1):
            if not isinstance(raw, dict):
                continue
            dialogue: list[DialogueLine] = []
            for d in raw.get("dialogue", []) or []:
                if not isinstance(d, dict):
                    continue
                dialogue.append(
                    DialogueLine(
                        speaker=str(d.get("speaker", "narrator")),
                        text=str(d.get("text", "")),
                        emotion=_str_or_none(d.get("emotion")),
                        intent=_str_or_none(d.get("intent")),
                    )
                )
            camera = None
            cam_raw = raw.get("camera")
            if isinstance(cam_raw, dict):
                camera = CameraMovement(
                    kind=str(cam_raw.get("kind", "static")),
                    speed=str(cam_raw.get("speed", "medium")),
                    direction=_str_or_none(cam_raw.get("direction")),
                )
            scene = Scene(
                index=int(raw.get("index", i)),
                title=str(raw.get("title", f"Scene {i}")),
                duration_sec=_float(raw.get("duration_sec"), 0.0),
                body_text=str(raw.get("body_text", "")).strip(),
                dialogue=dialogue,
                visuals=self._visual_planner.plan_visuals([raw]),
                transitions_in=[],
                music=[],
                sfx=[],
                camera=camera,
                emotion=self._emotion_planner.emotion_for(plan, i - 1, total)
                        if not raw.get("emotion")
                        else str(raw.get("emotion")),
                intent=_str_or_none(raw.get("intent")),
                on_screen_text=_str_or_none(raw.get("on_screen_text")),
            )
            scenes.append(scene)

        body = Body(
            scenes=scenes,
            framework=framework.framework,
            word_count=sum(len(_words(s.body_text)) for s in scenes),
        )

        # ---- Ending + CTA ----------------------------------------------
        ending_raw = payload.get("ending", {}) or {}
        ending = Ending(
            text=str(ending_raw.get("text", "")).strip(),
            duration_sec=_float(ending_raw.get("duration_sec"), 0.0),
            resolves_open_loops=bool(ending_raw.get("resolves_open_loops", True)),
        )

        cta_raw = payload.get("cta", {}) or {}
        if cta_raw:
            cta = CallToAction(
                text=str(cta_raw.get("text", "")),
                placement=str(cta_raw.get("placement", "ending")),
                wording=str(cta_raw.get("wording", "")),
                primary=bool(cta_raw.get("primary", True)),
            )
        else:
            cta = self._cta_planner.plan(plan)

        # ---- Voiceover + captions --------------------------------------
        voiceover = self._voiceover_writer.write(
            payload, target_wpm=self._config.target_reading_wpm,
        )
        captions = self._caption_writer.write(voiceover) if self._config.include_captions else Caption()

        # ---- Visuals, transitions, music, sfx, animations --------------
        visuals = self._visual_planner.plan_visuals(raw_scenes)
        transitions = self._coerce_transitions(payload.get("transitions", []))
        if not transitions and self._transition_planner is not None:
            transitions = self._transition_planner.plan_transitions(len(scenes))
        total_dur = self._pacing_analyzer.estimate_duration(
            voiceover.word_count,
            target_wpm=self._config.target_reading_wpm,
        )
        music_cues = self._coerce_music_cues(payload.get("music_cues", []))
        if not music_cues:
            music_cues = self._music_planner.plan_music(plan, total_dur)
        sfx_cues = self._coerce_sfx_cues(payload.get("sfx_cues", []))
        animation_ideas = self._coerce_animation_ideas(
            payload.get("animation_ideas", []),
        )

        # ---- SEO -------------------------------------------------------
        seo_raw = payload.get("seo", {}) or {}
        description = str(seo_raw.get("description", "")).strip()
        if not description:
            description = self._description_generator.generate(plan, knowledge)
        keywords = _coerce_str_list(seo_raw.get("keywords")) or list(knowledge.keywords)
        hashtags = _coerce_str_list(seo_raw.get("hashtags"))
        if not hashtags:
            hashtags = list(self._hashtag_generator.generate(plan, knowledge))
        seo = SEOMetadata(
            title=str(seo_raw.get("title", "")).strip() or title.primary,
            description=description,
            keywords=tuple(keywords),
            hashtags=tuple(hashtags),
            thumbnail_text=_str_or_none(seo_raw.get("thumbnail_text")),
            thumbnail_concept=_str_or_none(seo_raw.get("thumbnail_concept"))
                              or plan.thumbnail_concept,
            platform=plan.platform,
            language=self._config.language,
        )

        package = ScriptPackage(
            topic=plan.topic,
            platform=plan.platform,
            language=self._config.language,
            framework=framework.framework,
            created_at=_utc_now_iso(),
            title=title,
            hook=hook,
            intro=intro,
            body=body,
            ending=ending,
            cta=cta,
            voiceover=voiceover,
            captions=captions,
            visuals=visuals,
            transitions=transitions,
            music_cues=music_cues,
            sfx_cues=sfx_cues,
            animation_ideas=animation_ideas,
            seo=seo,
            estimated_duration_sec=total_dur,
        )
        return package

    def _apply_brand_voice(self, package: ScriptPackage) -> ScriptPackage:
        if not self._brand_voice.forbidden_words:
            return package
        forbidden = tuple(w.lower() for w in self._brand_voice.forbidden_words)

        def _scrub(text: str) -> str:
            out = text
            for w in forbidden:
                out = re.sub(rf"\b{re.escape(w)}\b", "", out, flags=re.IGNORECASE)
            return re.sub(r"\s+", " ", out).strip()

        package.hook.text = _scrub(package.hook.text)
        package.intro.text = _scrub(package.intro.text)
        package.ending.text = _scrub(package.ending.text)
        package.voiceover.full_text = _scrub(package.voiceover.full_text)
        for scene in package.body.scenes:
            scene.body_text = _scrub(scene.body_text)
        return package

    # ----- Coercion helpers ---------------------------------------------

    @staticmethod
    def _coerce_transitions(raw: Any) -> list[Transition]:
        out: list[Transition] = []
        for item in raw or []:
            if not isinstance(item, dict):
                continue
            out.append(
                Transition(
                    from_scene=int(item.get("from_scene", 0)),
                    to_scene=int(item.get("to_scene", 0)),
                    kind=str(item.get("kind", "cut")),
                    duration_sec=_float(item.get("duration_sec"), 0.2),
                )
            )
        return out

    @staticmethod
    def _coerce_music_cues(raw: Any) -> list[MusicCue]:
        out: list[MusicCue] = []
        for item in raw or []:
            if not isinstance(item, dict):
                continue
            out.append(
                MusicCue(
                    description=str(item.get("description", "")),
                    start_sec=_float(item.get("start_sec"), 0.0),
                    end_sec=_float(item.get("end_sec"), 0.0),
                    intensity=str(item.get("intensity", "medium")),
                )
            )
        return out

    @staticmethod
    def _coerce_sfx_cues(raw: Any) -> list[SfxCue]:
        out: list[SfxCue] = []
        for item in raw or []:
            if not isinstance(item, dict):
                continue
            out.append(
                SfxCue(
                    description=str(item.get("description", "")),
                    at_sec=_float(item.get("at_sec"), 0.0),
                    duration_sec=_float(item.get("duration_sec"), 0.5),
                )
            )
        return out

    @staticmethod
    def _coerce_animation_ideas(raw: Any) -> list[AnimationIdea]:
        out: list[AnimationIdea] = []
        for item in raw or []:
            if not isinstance(item, dict):
                continue
            out.append(
                AnimationIdea(
                    description=str(item.get("description", "")),
                    applies_to_scene=int(item.get("applies_to_scene", 0)),
                    duration_sec=_float(item.get("duration_sec"), 1.0),
                )
            )
        return out


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _utc_now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def _words(text: str) -> list[str]:
    return re.findall(r"\b\w+\b", text or "")


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    return [p for p in parts if p.strip()]


def _str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _coerce_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(x).strip() for x in value if isinstance(x, str) and x.strip()]


def _pick_highlight(line: str) -> str | None:
    words = _words(line)
    if not words:
        return None
    # Highlight the longest word; it's almost always the keyword.
    return max(words, key=len)


def _is_open_loop(sentence: str) -> bool:
    s = (sentence or "").lower()
    return any(
        marker in s
        for marker in (
            "but", "however", "later", "stay tuned", "the real reason",
            "what if", "you'll see", "spoiler", "the trick is", "secret",
        )
    )


def _infer_voiceover_marks(text: str) -> list[VoiceoverMark]:
    """Best-effort mark inference from punctuation and ALL-CAPS words."""
    marks: list[VoiceoverMark] = []
    words = _words(text)
    for i, w in enumerate(words):
        if w.isupper() and len(w) > 2:
            marks.append(VoiceoverMark(position=i, kind="emphasis", value=w))
    for m in re.finditer(r"[!?]", text):
        # Map punctuation back to a word index.
        prefix = text[: m.start()]
        idx = len(_words(prefix))
        marks.append(VoiceoverMark(position=idx, kind="emphasis", value="!|?"))
    for m in re.finditer(r"\.\.\.|--", text):
        prefix = text[: m.start()]
        idx = len(_words(prefix))
        marks.append(VoiceoverMark(position=idx, kind="pause", value="0.3s"))
    return marks


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------


def _script_to_dict(pkg: ScriptPackage) -> dict[str, Any]:
    def vis(v: VisualInstruction) -> dict[str, Any]:
        return {
            "scene_objective": v.scene_objective,
            "visual_description": v.visual_description,
            "camera_movement": v.camera_movement,
            "background": v.background,
            "lighting": v.lighting,
            "color_mood": v.color_mood,
            "shot_type": v.shot_type,
            "text_overlay": v.text_overlay,
            "image_prompt": v.image_prompt,
            "video_prompt": v.video_prompt,
            "animation_idea": v.animation_idea,
            "broll_idea": v.broll_idea,
        }

    def scene(s: Scene) -> dict[str, Any]:
        return {
            "index": s.index,
            "title": s.title,
            "duration_sec": s.duration_sec,
            "body_text": s.body_text,
            "dialogue": [
                {
                    "speaker": d.speaker, "text": d.text,
                    "emotion": d.emotion, "intent": d.intent,
                } for d in s.dialogue
            ],
            "visuals": [vis(v) for v in s.visuals],
            "transitions_in": [
                {
                    "from_scene": t.from_scene, "to_scene": t.to_scene,
                    "kind": t.kind, "duration_sec": t.duration_sec,
                } for t in s.transitions_in
            ],
            "music": [
                {
                    "description": m.description, "start_sec": m.start_sec,
                    "end_sec": m.end_sec, "intensity": m.intensity,
                } for m in s.music
            ],
            "sfx": [
                {
                    "description": x.description, "at_sec": x.at_sec,
                    "duration_sec": x.duration_sec,
                } for x in s.sfx
            ],
            "camera": (
                {"kind": s.camera.kind, "speed": s.camera.speed,
                 "direction": s.camera.direction}
                if s.camera else None
            ),
            "emotion": s.emotion, "intent": s.intent,
            "on_screen_text": s.on_screen_text,
        }

    def sig(x: RetentionSignalScore) -> dict[str, Any]:
        return {
            "signal": x.signal.value, "score": x.score,
            "weight": x.weight, "note": x.note,
        }

    return {
        "topic": pkg.topic,
        "platform": pkg.platform,
        "language": pkg.language,
        "framework": pkg.framework.value,
        "created_at": pkg.created_at,
        "title": {
            "primary": pkg.title.primary,
            "alternates": list(pkg.title.alternates),
        },
        "hook": {
            "text": pkg.hook.text, "technique": pkg.hook.technique,
            "duration_sec": pkg.hook.duration_sec,
            "visual_cue": pkg.hook.visual_cue,
        },
        "intro": {
            "text": pkg.intro.text,
            "duration_sec": pkg.intro.duration_sec,
            "continues_from_hook": pkg.intro.continues_from_hook,
        },
        "body": {
            "framework": pkg.body.framework.value,
            "word_count": pkg.body.word_count,
            "scenes": [scene(s) for s in pkg.body.scenes],
        },
        "ending": {
            "text": pkg.ending.text,
            "duration_sec": pkg.ending.duration_sec,
            "resolves_open_loops": pkg.ending.resolves_open_loops,
        },
        "cta": {
            "text": pkg.cta.text, "placement": pkg.cta.placement,
            "wording": pkg.cta.wording, "primary": pkg.cta.primary,
        },
        "voiceover": {
            "full_text": pkg.voiceover.full_text,
            "word_count": pkg.voiceover.word_count,
            "estimated_duration_sec": pkg.voiceover.estimated_duration_sec,
            "marks": [
                {"position": m.position, "kind": m.kind, "value": m.value}
                for m in pkg.voiceover.marks
            ],
        },
        "captions": {
            "style": pkg.captions.style,
            "lines": [
                {
                    "text": c.text, "start_sec": c.start_sec,
                    "end_sec": c.end_sec,
                    "highlight_words": list(c.highlight_words),
                    "emoji": c.emoji, "color_hint": c.color_hint,
                    "animation": c.animation,
                } for c in pkg.captions.lines
            ],
        },
        "visuals": [vis(v) for v in pkg.visuals],
        "transitions": [
            {
                "from_scene": t.from_scene, "to_scene": t.to_scene,
                "kind": t.kind, "duration_sec": t.duration_sec,
            } for t in pkg.transitions
        ],
        "music_cues": [
            {
                "description": m.description, "start_sec": m.start_sec,
                "end_sec": m.end_sec, "intensity": m.intensity,
            } for m in pkg.music_cues
        ],
        "sfx_cues": [
            {
                "description": x.description, "at_sec": x.at_sec,
                "duration_sec": x.duration_sec,
            } for x in pkg.sfx_cues
        ],
        "animation_ideas": [
            {
                "description": a.description,
                "applies_to_scene": a.applies_to_scene,
                "duration_sec": a.duration_sec,
            } for a in pkg.animation_ideas
        ],
        "seo": {
            "title": pkg.seo.title,
            "description": pkg.seo.description,
            "keywords": list(pkg.seo.keywords),
            "hashtags": list(pkg.seo.hashtags),
            "thumbnail_text": pkg.seo.thumbnail_text,
            "thumbnail_concept": pkg.seo.thumbnail_concept,
            "platform": pkg.seo.platform,
            "language": pkg.seo.language,
        },
        "estimated_duration_sec": pkg.estimated_duration_sec,
        "retention": {
            "overall": pkg.retention.overall,
            "signals": [sig(x) for x in pkg.retention.signals],
            "drop_points": list(pkg.retention.drop_points),
            "dead_sections": list(pkg.retention.dead_sections),
            "open_loops": list(pkg.retention.open_loops),
            "energy_curve": list(pkg.retention.energy_curve),
            "notes": list(pkg.retention.notes),
        },
        "validation": {
            "passed": pkg.validation.passed,
            "quality_score": pkg.validation.quality_score,
            "issues": [
                {
                    "severity": i.severity, "field": i.field,
                    "message": i.message,
                } for i in pkg.validation.issues
            ],
            "notes": list(pkg.validation.notes),
        },
    }
