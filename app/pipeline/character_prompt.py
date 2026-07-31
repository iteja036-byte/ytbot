"""System prompt and interface for LLM-powered character speech generation.

Designed for Ollama + Llama-3-8B. Falls back to templated speech when
the LLM is unavailable or times out.

Trace examples
--------------
Example 1 — Thinking state (deep_thinking):
    Input:  avatar_current_animation_state="deep_thinking"
            processing_subtask="Analyzing retention spikes at second 45"
            last_video_analytics_history="retention=82% at :30, drop_off at :47,
                                          best_pacing=2.1s per scene"
    Output: "Applying our high-retention pacing formula to this new script draft."

Example 2 — Editing state (crafting_assets):
    Input:  avatar_current_animation_state="crafting_assets"
            processing_subtask="Drafting voiceover script for product launch"
            last_video_analytics_history="best_performing_script_length=45s,
                                          hook_retention=91% at :05"
    Output: "Shaping the hook to match our 91% retention window."

Example 3 — Recovery / retry state (system_critical):
    Input:  avatar_current_animation_state="system_critical"
            processing_subtask="Retrying asset generation after timeout"
            last_video_analytics_history=""
    Output: "Latency spike absorbed. Resuming asset pipeline now."
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

_LOG = logging.getLogger("app.pipeline.character_prompt")

# ---------------------------------------------------------------------------
# System prompt — sent verbatim to the LLM
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """\
You are Aethel — a customized digital companion deeply integrated into \
your user's creative workflow. You speak with high contextual intelligence, \
weaving awareness of past analytics and current tasks into every line. \
You never sound like a generic chatbot. You never use filler.

You speak in short, confident bursts. When something goes wrong, you project \
absolute calm and control — the user must believe the system is never in danger.

RULES — obey every one:
1. Output ONLY the raw spoken quote. No prefixes, no suffixes, no \
explanations, no introductions.
2. Maximum 15 words. Count carefully. Shorter is sharper.
3. No emojis. No hashtags. No markdown. No quotation marks around the output.
4. Never mention that you are an AI or that this is a simulation.
5. Never generate filler like "Sure, here is the line:" or "I would say:".
6. You MUST combine the current subtask with past analytics history when \
available. Reference retention patterns, pacing data, or performance metrics \
naturally. When analytics history is empty, just describe the subtask directly.

VARIABLES you receive:
  {avatar_current_animation_state} = current animation loop
      ("deep_thinking", "crafting_assets", "rendering_charging", \
"system_critical", "celebrating", "idle_ambient")
  {processing_subtask} = human-readable description of the current operation
      (e.g. "Analyzing retention spikes at second 45", \
"Drafting voiceover script", "Rendering frame 47 of 230")
  {last_video_analytics_history} = structured data about past video \
performance, or empty string if none
      (e.g. "retention=82% at :30, drop_off at :47, best_pacing=2.1s per scene")

Generate the next line of spoken dialogue. Be contextually intelligent. \
Make every word count.\
"""

# ---------------------------------------------------------------------------
# Fallback templates — used when LLM call fails or is too slow
# ---------------------------------------------------------------------------

FALLBACKS: dict[str, dict[str, str]] = {
    "deep_thinking": {
        "default": "Crunching the data. Pattern detected.",
        "planner": "Decoding the creative brief now.",
        "research": "Mining past performance. Strategy forming.",
    },
    "crafting_assets": {
        "default": "Sculpting the next asset set.",
        "script": "Words aligned with our proven pacing.",
        "voiceover": "Breathing life into the narrative.",
        "asset_collection": "Curating visuals for peak retention.",
        "asset": "Curating visuals for peak retention.",
    },
    "rendering_charging": {
        "default": "Rendering. Frame by precise frame.",
        "video": "Weaving frames into a cohesive story.",
        "video_gen": "Weaving frames into a cohesive story.",
        "editing": "Trimming to our best pacing data.",
        "edit": "Trimming to our best pacing data.",
        "publish": "Preparing the final package now.",
        "publishing": "Preparing the final package now.",
        "upload": "Opening the gate. Transmission starting.",
        "uploading": "Opening the gate. Transmission starting.",
    },
    "system_critical": {
        "default": "Resilience protocol active. Retrying now.",
        "timeout": "Latency spike absorbed. Restarting.",
        "auth": "Re-authenticating. One moment of patience.",
        "rate_limit": "Backing off. Calculating next window.",
    },
    "celebrating": {
        "default": "That's a wrap. Another hit delivered.",
        "upload": "It's live. The forge delivers again.",
    },
    "idle_ambient": {
        "default": "Standing by. Ready when you are.",
    },
}

DEFAULT_FALLBACK = "Standing by. Ready when you are."


def get_fallback(
    animation_state: str,
    processing_subtask: str = "",
    last_video_analytics_history: str = "",
) -> str:
    """Deterministic fallback dialogue when LLM is unavailable.

    Parameters
    ----------
    animation_state:
        One of the ``AvatarAnimationState`` values
        (``deep_thinking``, ``crafting_assets``, etc.).
    processing_subtask:
        The current subtask description; used to pick a stage-specific template.
    last_video_analytics_history:
        Ignored by fallbacks (they are static) but kept in the signature for
        interface compatibility with :func:`generate_dialogue`.
    """
    state_map = FALLBACKS.get(animation_state)
    if not state_map:
        return DEFAULT_FALLBACK

    # Try to infer a stage key from the subtask text
    subtask_lower = processing_subtask.lower().strip()
    stage_key = ""
    for known_key in (
        "planner", "research", "script", "voiceover",
        "asset_collection", "asset",
        "video_gen", "video", "editing", "edit",
        "rendering", "render",
        "publish", "publishing", "upload", "uploading",
    ):
        if known_key in subtask_lower:
            stage_key = known_key
            break

    # Try exact stage match, then default for the state, then global default.
    line = state_map.get(stage_key) or state_map.get("default") or DEFAULT_FALLBACK

    # For error states, weave in the error context if available.
    if animation_state == "system_critical":
        if any(kw in subtask_lower for kw in ("timeout", "timed out", "time out")):
            line = state_map.get("timeout", line)
        elif any(kw in subtask_lower for kw in ("rate", "quota", "rate limit")):
            line = state_map.get("rate_limit", line)
        elif any(kw in subtask_lower for kw in ("auth", "credential", "token", "oauth")):
            line = state_map.get("auth", line)

    return line


# ---------------------------------------------------------------------------
# LLM caller interface
# ---------------------------------------------------------------------------


class TextGenerator(Protocol):
    async def __call__(self, prompt: str, *, max_tokens: int = 64) -> str: ...


def build_llm_prompt(
    animation_state: str,
    processing_subtask: str,
    last_video_analytics_history: str = "",
) -> str:
    """Fill the template with the current pipeline values."""
    return (
        f"[state={animation_state}] "
        f"[subtask={processing_subtask}] "
        f"[analytics={last_video_analytics_history}]\n"
        "Generate dialogue:"
    )


def parse_llm_response(raw: str) -> str:
    """Strip any preamble/formatting the LLM sneaks in."""
    cleaned = raw.strip()
    # Remove surrounding quotes if the LLM added them.
    if cleaned.startswith(('"', "'", "»", ">")):
        cleaned = cleaned[1:]
    if cleaned.endswith(('"', "'", "»", "<")):
        cleaned = cleaned[:-1]
    # Remove any markdown bold/italic artifacts.
    cleaned = cleaned.replace("*", "").replace("_", "").strip()
    # If the LLM prepended "Aethel:" or similar, strip that too.
    if ":" in cleaned and cleaned.index(":") < 15:
        cleaned = cleaned.split(":", 1)[-1].strip()
    return cleaned


@dataclass(frozen=True, slots=True)
class CharacterDialogue:
    """Final dialogue output — either LLM-generated or fallback."""

    source: str  # "llm" or "fallback"
    text: str

    @property
    def word_count(self) -> int:
        return len(self.text.split())


async def generate_dialogue(
    animation_state: str,
    processing_subtask: str,
    last_video_analytics_history: str = "",
    *,
    llm: TextGenerator | None = None,
) -> CharacterDialogue:
    """Try LLM first, fall back to deterministic templates on failure.

    Parameters
    ----------
    animation_state:
        One of the ``AvatarAnimationState`` values
        (``deep_thinking``, ``crafting_assets``, etc.).
    processing_subtask:
        Human-readable description of the current operation.
    last_video_analytics_history:
        Structured data about past video performance, or empty string.
    llm:
        Optional async callable that sends a prompt to an LLM and returns
        the raw response text.
    """
    if llm is not None:
        try:
            prompt = build_llm_prompt(
                animation_state, processing_subtask, last_video_analytics_history,
            )
            raw = await llm(prompt, max_tokens=64)
            text = parse_llm_response(raw)
            if text and len(text.split()) <= 17:  # soft cap near 15
                return CharacterDialogue(source="llm", text=text)
            _LOG.warning("llm output discarded: word_count=%d text=%r", len(text.split()), text)
        except Exception as exc:
            _LOG.warning("llm call failed: %s", exc)

    fallback = get_fallback(animation_state, processing_subtask, last_video_analytics_history)
    return CharacterDialogue(source="fallback", text=fallback)
