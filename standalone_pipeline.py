"""
Standalone three-stage video pipeline with Pydantic models and mock AI.
Runs immediately — no API keys, no dependencies beyond pydantic.

Stages:
  1. Planner    — break a prompt into SceneIdea objects
  2. Research   — attach visual‑keyword queries to each scene
  3. ScriptWriter — produce a short voiceover paragraph per scene

Usage:
  python standalone_pipeline.py "deep learning for beginners"
"""

from __future__ import annotations

import json
import logging
import random
import textwrap
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

try:
    from pydantic import BaseModel, Field
except ImportError:
    # inline a minimal BaseModel so the script truly runs standalone
    import warnings

    warnings.warn("pydantic not installed — using plain dataclasses")

    class BaseModel:  # type: ignore[no-redef]
        def __init__(self, **data: Any) -> None:
            for k, v in data.items():
                setattr(self, k, v)

        def model_dump(self) -> dict[str, Any]:
            return {k: v for k, v in self.__dict__.items() if not k.startswith("_")}

        def model_dump_json(self, indent: int = 2) -> str:
            return json.dumps(self.model_dump(), indent=indent, default=str)

    def Field(*args: Any, **kwargs: Any) -> Any:  # noqa: N802
        return kwargs.get("default") if args is None else (args[0] if args else None)


# ── stage 1: Planner ──────────────────────────────────────────────────────────


class SceneIdea(BaseModel):
    number: int
    title: str
    visual_description: str
    emotional_tone: str
    duration_seconds: int = Field(default=20)


class ProductionPlan(BaseModel):
    topic: str
    hook: str
    scenes: list[SceneIdea] = Field(default_factory=list)


# ── stage 2: Research ─────────────────────────────────────────────────────────


class SceneResearch(BaseModel):
    scene_number: int
    keywords: list[str] = Field(default_factory=list)


class ResearchResult(BaseModel):
    topic: str
    scene_queries: list[SceneResearch] = Field(default_factory=list)


# ── stage 3: ScriptWriter ──────────────────────────────────────────────────────


class SceneScript(BaseModel):
    scene_number: int
    voiceover: str
    estimated_duration_seconds: int = 0


class ScriptResult(BaseModel):
    title: str
    scenes: list[SceneScript] = Field(default_factory=list)


# ── mock AI client ─────────────────────────────────────────────────────────────


@dataclass
class MockAIClient:
    """Deterministic mock that returns hardcoded plans / keywords / scripts."""

    _seed: int = 42

    # ── canned plan templates ──────────────────────────────────────────────

    PLAN_TEMPLATES: dict[str, tuple[str, list[dict[str, Any]]]] = field(
        default_factory=lambda: {
        "default": (
            "Have you ever wondered how machines learn without being explicitly programmed?",
            [
                {
                    "title": "What Is Deep Learning?",
                    "visual_description": "Animated neural network with glowing nodes passing signals layer by layer.",
                    "emotional_tone": "curious",
                    "duration_seconds": 25,
                },
                {
                    "title": "How Neural Networks Learn",
                    "visual_description": "Weights being adjusted on a simple network diagram, with error values bouncing back.",
                    "emotional_tone": "explanatory",
                    "duration_seconds": 30,
                },
                {
                    "title": "Real‑World Applications",
                    "visual_description": "Montage of self‑driving car, medical scan analysis, and voice assistant interfaces.",
                    "emotional_tone": "inspired",
                    "duration_seconds": 20,
                },
            ],
        ),
    })

    KEYWORD_POOL: list[str] = field(default_factory=lambda: [
        "neural network animation",
        "deep learning diagram",
        "machine learning code",
        "AI brain concept",
        "data flow visualization",
        "robot learning",
        "tech circuit board",
        "futuristic technology",
    ])

    SCRIPT_TEMPLATES: dict[str, str] = field(default_factory=lambda: {
        "What Is Deep Learning?": (
            "Deep learning is a subset of machine learning where artificial neural networks — "
            "algorithms inspired by the human brain — learn from large amounts of data. "
            "Instead of following static rules, these networks discover patterns on their own."
        ),
        "How Neural Networks Learn": (
            "During training, the network makes a prediction, compares it to the expected output, "
            "and adjusts its internal weights to reduce the error. This feedback loop, called "
            "backpropagation, repeats thousands of times until the model becomes accurate."
        ),
            "Real‑World Applications": (
                "From diagnosing diseases in medical scans to powering voice assistants and "
                "self‑driving cars, deep learning is transforming every industry it touches."
            ),
        })

    def generate_plan(self, prompt: str) -> ProductionPlan:
        hook, scenes_data = self.PLAN_TEMPLATES.get("default")
        scenes = [
            SceneIdea(number=i + 1, **s) for i, s in enumerate(scenes_data)
        ]
        return ProductionPlan(topic=prompt, hook=hook, scenes=scenes)

    def generate_research(self, plan: ProductionPlan) -> ResearchResult:
        queries = [
            SceneResearch(
                scene_number=s.number,
                keywords=random.sample(self.KEYWORD_POOL, k=min(3, len(self.KEYWORD_POOL))),
            )
            for s in plan.scenes
        ]
        return ResearchResult(topic=plan.topic, scene_queries=queries)

    def generate_script(self, plan: ProductionPlan) -> ScriptResult:
        scenes = []
        for s in plan.scenes:
            vo = self.SCRIPT_TEMPLATES.get(s.title, f"Description of {s.title}.")
            scenes.append(
                SceneScript(
                    scene_number=s.number,
                    voiceover=vo,
                    estimated_duration_seconds=max(15, len(vo) // 15),
                )
            )
        return ScriptResult(title=plan.topic, scenes=scenes)


# ── stage implementations ──────────────────────────────────────────────────────


class Stage(ABC):
    @abstractmethod
    def execute(self, context: dict[str, Any]) -> dict[str, Any]:
        ...


class PlannerStage(Stage):
    def __init__(self, client: MockAIClient) -> None:
        self._client = client

    def execute(self, context: dict[str, Any]) -> dict[str, Any]:
        prompt: str = context["prompt"]
        log.info("PlannerStage — analysing prompt: %r", prompt[:60])
        time.sleep(0.3)  # simulate AI call

        plan = self._client.generate_plan(prompt)
        context["plan"] = plan
        context["scenes"] = plan.scenes
        log.info("PlannerStage — %d scenes produced", len(plan.scenes))
        return context


class ResearchStage(Stage):
    def __init__(self, client: MockAIClient) -> None:
        self._client = client

    def execute(self, context: dict[str, Any]) -> dict[str, Any]:
        plan: ProductionPlan = context["plan"]
        log.info("ResearchStage — gathering keywords for %d scenes", len(plan.scenes))
        time.sleep(0.4)

        research = self._client.generate_research(plan)
        context["research"] = research
        log.info(
            "ResearchStage — keywords: %s",
            [q.keywords for q in research.scene_queries],
        )
        return context


class ScriptWriterStage(Stage):
    def __init__(self, client: MockAIClient) -> None:
        self._client = client

    def execute(self, context: dict[str, Any]) -> dict[str, Any]:
        plan: ProductionPlan = context["plan"]
        log.info("ScriptWriterStage — writing %d voiceover paragraphs", len(plan.scenes))
        time.sleep(0.5)

        script = self._client.generate_script(plan)
        context["script"] = script
        total_sec = sum(s.estimated_duration_seconds for s in script.scenes)
        log.info("ScriptWriterStage — estimated total: %ds", total_sec)
        return context


# ── runner ─────────────────────────────────────────────────────────────────────


def run_pipeline(prompt: str) -> dict[str, Any]:
    log.info("=" * 55)
    log.info("Pipeline start — prompt: %s", prompt)
    log.info("=" * 55)

    client = MockAIClient()
    context: dict[str, Any] = {"prompt": prompt}

    for StageCls in (PlannerStage, ResearchStage, ScriptWriterStage):
        stage = StageCls(client)
        t0 = time.perf_counter()
        context = stage.execute(context)
        elapsed = (time.perf_counter() - t0) * 1000
        log.info("  ✓ finished in %d ms", int(elapsed))

    log.info("=" * 55)
    log.info("Pipeline complete")
    log.info("=" * 55)
    return context


# ── CLI ────────────────────────────────────────────────────────────────────────


def pretty_print(context: dict[str, Any]) -> None:
    plan: ProductionPlan = context["plan"]
    research: ResearchResult = context["research"]
    script: ScriptResult = context["script"]

    print("\n" + "=" * 70)
    print(f"  PRODUCTION PLAN: {plan.topic}")
    print("=" * 70)
    print(f'  Hook: "{plan.hook}"\n')
    for sc in plan.scenes:
        print(f"  Scene {sc.number}: {sc.title}")
        print(f"    Visual    : {sc.visual_description}")
        print(f"    Tone      : {sc.emotional_tone}")
        print(f"    Duration  : {sc.duration_seconds}s")

    print("\n" + "-" * 70)
    print("  RESEARCH — visual keywords")
    print("-" * 70)
    for q in research.scene_queries:
        print(f"  Scene {q.scene_number}: {', '.join(q.keywords)}")

    print("\n" + "-" * 70)
    print("  SCRIPT — voiceover paragraphs")
    print("-" * 70)
    for sc in script.scenes:
        print(f"\n  [{sc.scene_number}] (~{sc.estimated_duration_seconds}s)")
        print(textwrap.indent(sc.voiceover, "    "))

    total_sec = sum(s.estimated_duration_seconds for s in script.scenes)
    print("\n" + "=" * 70)
    print(f"  Estimated total duration: {total_sec}s ({total_sec // 60}m {total_sec % 60}s)")
    print("=" * 70)


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="Standalone three‑stage video pipeline (mock AI)"
    )
    parser.add_argument("prompt", nargs="?", default="deep learning for beginners")
    parser.add_argument("--json", action="store_true", help="Output final state as JSON")
    args = parser.parse_args()

    context = run_pipeline(args.prompt)

    if args.json:
        # serialise all three Pydantic models
        output = {
            "plan": context["plan"].model_dump(),
            "research": context["research"].model_dump(),
            "script": context["script"].model_dump(),
        }
        print(json.dumps(output, indent=2, default=str))
    else:
        pretty_print(context)


logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("pipeline")

if __name__ == "__main__":
    main()
