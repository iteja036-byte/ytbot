"""
ytbot/brain.py — Cinematic Director Agent

DEPRECATED: This legacy script is no longer invoked by the production HTTP
pipeline. It remains in the repo for backwards-compatible CLI use and as
the data source the modular ``app.agents.planner.Planner`` may consult in
the future. Do not call from ``app/main.py``. See ``app/main.py`` for the
new modular execution path.

Transforms an imaginative user prompt (e.g. "Spider-Man killing Iron Man
on Mars while Godzilla watches") into a structured, shot-by-shot story
sequence. Each shot contains:

  1. A hyper-descriptive visual prompt for a text-to-video model
     (camera movement, lighting, character action, physics)
  2. A matching voiceover / narration line
  3. A sound design description

Uses the project's AIClient (multi-provider LLM facade) for reasoning.
Falls back to a template-based generator if no AI provider is configured.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import logger
from config import BASE_DIR
from app.pipeline.domain_models import PipelineJob, SceneContract, SceneStatus, create_scene

BRAIN_OUTPUT = os.path.join(BASE_DIR, "brain_output.json")

_last_pipeline_job: PipelineJob | None = None
"""Holds the most recent PipelineJob built by :func:`run`."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

# ── Constants for the LLM reasoning loop ────────────────────────────────────

SHOT_TYPES = [
    "establishing_wide",
    "aerial_drone",
    "close_up",
    "over_the_shoulder",
    "tracking_dolly",
    "low_angle_hero",
    "birds_eye",
    "pov",
    "crash_zoom",
    "slow_motion",
    "rack_focus",
    "whip_pan",
    "dutch_angle",
    "steady_cam_walk",
]

MOODS = [
    "epic_tragedy",
    "dark_fantasy",
    "sci_fi_noir",
    "action_spectacle",
    "emotional_drama",
    "psychological_thriller",
    "mythic_heroism",
    "cosmic_horror",
    "cyberpunk_rebellion",
    "western_standoff",
    "kaiju_destruction",
    "superhero_melodrama",
]

SYSTEM_PROMPT = """You are a cinematic director agent. Your task is to break a user's imaginative
prompt into a structured, shot-by-shot story sequence suitable for pre-visualization
and text-to-video generation.

CRITICAL RULES:
- Return ONLY valid JSON. No markdown fences, no commentary.
- Every shot MUST have all four outputs: visual_prompt, voiceover, sound_design, shot_type.
- Timing must be realistic: establishings are 6-10s, actions are 3-6s, close-ups 3-5s.
- Total duration must be between 30 and 120 seconds.
- visual_prompt must be self-contained — a T2V model should be able to render from it alone.

VISUAL PROMPT FORMAT (for each shot):
  [Camera movement], [lens/framing], [lighting], [color palette].
  [Subject/character action with precise physical detail].
  [Background/environment detail]. [Atmospheric effects (smoke, particles, lens flare, etc)].
  [Physics notes: gravity, material destruction, fluid dynamics].

VOICEOVER FORMAT:
  Dramatic narration in present tense that matches the visual. One complete sentence
  per shot unless the shot is purely action (then it can be silence marked as "[silence]").

SOUND DESIGN FORMAT:
  Specific, layered diegetic sounds. Include: atmosphere/ambient, character-specific
  sounds (footsteps, breathing, fabric), environmental FX, and music style notes.

SHOT TYPES allowed: """ + ", ".join(SHOT_TYPES) + """

MOODS allowed: """ + ", ".join(MOODS) + """

Output JSON schema:
{
  "title": "string — dramatic working title",
  "logline": "string — one-sentence logline",
  "mood": "string — one of the moods above",
  "total_duration_seconds": "number",
  "prompt": "string — the original user prompt",
  "shots": [
    {
      "shot_id": "integer (1-based)",
      "scene_title": "string",
      "duration_seconds": "number (3-10)",
      "shot_type": "string from allowed list",
      "visual_prompt": "string — 60-120 words",
      "voiceover": "string — one sentence or [silence]",
      "sound_design": "string — 15-40 words",
      "character_action": "string — 10-25 words",
      "lighting": "string",
      "camera": "string"
    }
  ]
}"""


# ── Template fallback (used when no AI provider is configured) ──────────────

TEMPLATE_SHOTS = [
    {
        "shot_id": 1,
        "scene_title": "The World Unfolds",
        "duration_seconds": 8,
        "shot_type": "establishing_wide",
        "camera": "Crane shot starting low, rising to a sweeping bird's-eye view",
        "lighting": "Golden hour — warm directional light, long dramatic shadows",
        "visual_prompt": (
            "Sweeping cinematic crane shot rising over a vast alien landscape. "
            "Two figures face each other on a ridge, backlit by a colossal dying star. "
            "Dust particles float through the warm amber air. The ground is cracked "
            "basalt glowing with neon-blue fissures. Atmospheric haze softens the "
            "horizon. Slow, deliberate camera movement with a 35mm anamorphic lens."
        ),
        "character_action": "Two humanoid silhouettes stand motionless, fifty metres apart, facing each other.",
        "voiceover": "In the dying light of a forgotten world, two destinies were about to collide.",
        "sound_design": (
            "Low rumbling bass drone of distant geological activity. "
            "Wind howling across rocky spires. Occasional sharp crack of "
            "cooling rock. Minimalist ambient underscore, slow strings."
        ),
    },
    {
        "shot_id": 2,
        "scene_title": "The Approach",
        "duration_seconds": 6,
        "shot_type": "tracking_dolly",
        "camera": "Low dolly track, wide lens, following the first figure's advance",
        "lighting": "Side-lit by neon-blue ground fissures, face half in shadow",
        "visual_prompt": (
            "Low-angle dolly shot tracking alongside the first figure as they walk "
            "forward with purpose. Their boots crush the cracked basalt, sending small "
            "pebbles tumbling into glowing fissures. The neon-blue light from the ground "
            "illuminates their waist and arms from below, leaving the face in dramatic "
            "shadow. Slow-motion footsteps. Realistic dust kick-up physics on each step."
        ),
        "character_action": "The first figure strides forward confidently, cape or coat billowing in the wind.",
        "voiceover": "He had crossed galaxies for this moment. He would not turn back now.",
        "sound_design": (
            "Heavy boot steps on stone with realistic reverb. Fabric rustling in wind. "
            "Low electrical hum from the fissures. Tension-building percussion heartbeat."
        ),
    },
    {
        "shot_id": 3,
        "scene_title": "The Confrontation",
        "duration_seconds": 5,
        "shot_type": "over_the_shoulder",
        "camera": "Over-the-shoulder, shallow depth of field, 85mm prime",
        "lighting": "Hard rim light on both figures, deep shadows in the valley between them",
        "visual_prompt": (
            "Over-the-shoulder shot from behind the first figure, focusing on the second "
            "figure fifty metres ahead. Shallow depth of field blurs the foreground shoulder. "
            "The second figure glows faintly with internal energy, heat shimmer distorting the "
            "air around them. Dust motes dance in the rim light. Tension is palpable in the stillness."
        ),
        "character_action": "The second figure stands still, hands at sides, energy visibly crackling around their form.",
        "voiceover": "There was no talking now. There was only the gravity of what came next.",
        "sound_design": (
            "Crackling energy discharge, rising in pitch. Wind dropping to utter silence. "
            "High-pitched tinnitus-ring building tension. Orchestra swells from silence."
        ),
    },
    {
        "shot_id": 4,
        "scene_title": "The Strike",
        "duration_seconds": 4,
        "shot_type": "crash_zoom",
        "camera": "Crash zoom from medium to extreme close-up on the first figure's eyes",
        "lighting": "Split lighting — half warm golden, half cool neon-blue",
        "visual_prompt": (
            "Rapid crash zoom from a medium shot to an extreme close-up of the first "
            "figure's eyes. Their pupils dilate as a surge of power ignites within. "
            "Reflected light from the distant star and the ground fissures dances in the "
            "irises. Skin texture visible — pores, micro-expressions of grim determination. "
            "One eye shines gold, the other blue. Fast motion with motion blur on the zoom."
        ),
        "character_action": "The first figure's eyes flare with power as they launch forward at superhuman speed.",
        "voiceover": "[silence — action beat]",
        "sound_design": (
            "Sharp WHOOSH of displaced air. Deep sub-bass impact thud. "
            "Orchestra hits a single staccato stinger. Sound of fabric tearing at supersonic speed."
        ),
    },
]


# ── LLM-powered generation ──────────────────────────────────────────────────

def _has_ai_credentials() -> bool:
    """Check if any AI provider credentials are available."""
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
                 "OPENROUTER_API_KEY", "AI_DEFAULT_PROVIDER"):
        if os.environ.get(key):
            return True
    return False


def _generate_via_llm(prompt: str) -> dict[str, Any]:
    """Use the AIClient to generate the full story JSON in one structured call."""
    from app.brain.ai_client import AIClient, GenerationRequest

    client = AIClient()
    user_prompt = (
        f"User prompt: {prompt}\n\n"
        f"Break this into a cinematic story sequence following the JSON schema "
        f"in the system instructions. Generate 4-12 shots. Be creative and specific. "
        f"Every visual_prompt must be self-contained for a text-to-video model."
    )

    result: dict[str, Any] = client.generate_json(
        GenerationRequest(
            prompt=user_prompt,
            system=SYSTEM_PROMPT,
            temperature=0.85,
            max_tokens=4096,
        )
    )

    result["_generated_by"] = "llm"
    result["prompt"] = prompt
    return result


# ── Template fallback generation ────────────────────────────────────────────

def _generate_template(prompt: str) -> dict[str, Any]:
    """Build a story from the template when no AI provider is available."""
    logger.info("No AI credentials found — using template story")

    shot_count = len(TEMPLATE_SHOTS)
    total_dur = sum(s["duration_seconds"] for s in TEMPLATE_SHOTS)

    return {
        "title": "Convergence at Dusk",
        "logline": (
            f"In a world born from the imagination of '{prompt}', two forces "
            f"converge for a confrontation that will reshape reality."
        ),
        "mood": "sci_fi_noir",
        "total_duration_seconds": total_dur,
        "prompt": prompt,
        "_generated_by": "template",
        "shots": list(TEMPLATE_SHOTS),
    }


# ── Adapter: dict → PipelineJob ───────────────────────────────────────────

def _build_pipeline_job(prompt: str, result: dict[str, Any]) -> PipelineJob:
    """Convert the raw brain output dict into a typed PipelineJob.

    This is the evolutionary adapter — callers that read the dict from
    ``brain_output.json`` continue to work unchanged.
    """
    now = _utc_now_iso()
    job_id = uuid.uuid4().hex[:12]
    scenes: list[SceneContract] = []

    for shot in result.get("shots", []):
        scene = create_scene(
            job_id=job_id,
            prompt=shot.get("scene_title", ""),
            visual_prompt=shot.get("visual_prompt", ""),
            voiceover=shot.get("voiceover", ""),
            sound_design=shot.get("sound_design", ""),
        )
        scenes.append(scene)

    return PipelineJob(
        job_id=job_id,
        prompt=prompt,
        current_stage=None,
        status="generated",
        created_at=now,
        updated_at=now,
        scenes=tuple(scenes),
    )


# ── Public API ──────────────────────────────────────────────────────────────

def run(prompt: str | None = None) -> dict[str, Any]:
    """Cinematic director agent entry point.

    Parameters
    ----------
    prompt
        The imaginative user prompt. When ``None``, reads from
        ``lines.json``.

    Returns
    -------
    dict
        Full story breakdown with shots.
    """
    if not prompt:
        from config import LINES_JSON
        if os.path.exists(LINES_JSON):
            try:
                with open(LINES_JSON, encoding="utf-8") as f:
                    lines = json.load(f)
                prompt = (
                    lines.get("query")
                    or lines.get("search")
                    or lines.get("topic")
                    or lines.get("prompt")
                )
            except Exception:
                pass

    if not prompt:
        prompt = "A lone hero faces an impossible enemy in a surreal landscape at twilight"

    logger.info(f"Director prompt: {prompt}")

    if _has_ai_credentials():
        try:
            t0 = time.perf_counter()
            result = _generate_via_llm(prompt)
            elapsed = time.perf_counter() - t0
            shot_count = len(result.get("shots", []))
            logger.info(f"LLM generated {shot_count} shots in {elapsed:.1f}s")
        except Exception as exc:
            logger.warn(f"LLM generation failed: {exc}")
            logger.info("Falling back to template story")
            result = _generate_template(prompt)
    else:
        result = _generate_template(prompt)

    global _last_pipeline_job
    _last_pipeline_job = _build_pipeline_job(prompt, result)
    return result


def main() -> None:
    """CLI entry point — reads prompt, runs director, writes output."""
    logger.step("Running brain (cinematic director)…")

    # Prefer sys.argv, then lines.json
    prompt = None
    if len(sys.argv) > 1:
        prompt = " ".join(sys.argv[1:])
        logger.info(f"Prompt from command line")

    result = run(prompt)

    with open(BRAIN_OUTPUT, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    job = _last_pipeline_job
    shot_count = len(job.scenes) if job else len(result.get("shots", []))
    total_dur = result.get("total_duration_seconds", 0)
    logger.ok(f"Saved: brain_output.json — {shot_count} shots, {total_dur}s total")
    if job:
        logger.info(f"PipelineJob {job.job_id} — {len(job.scenes)} SceneContract(s)")
    logger.ok("brain.py — DONE")


if __name__ == "__main__":
    main()
