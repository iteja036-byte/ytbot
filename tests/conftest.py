from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

import pytest

from app.agents.planner import (
    CTAStrategy,
    DownstreamRequirements,
    HookStrategy,
    Planner,
    PlannerConfig,
    ProductionPlan,
    StorytellingStructure,
    SuccessMetrics,
)


@pytest.fixture
def tmp_workspace() -> Path:
    d = Path(tempfile.mkdtemp())
    (d / "workspace").mkdir(exist_ok=True)
    return d


@pytest.fixture
def sample_plan() -> ProductionPlan:
    return ProductionPlan(
        schema_version="1.0.0",
        plan_id="plan_test_001",
        created_at="2026-01-01T00:00:00",
        source_prompt="Test video about AI",
        topic="Artificial Intelligence",
        objective="Educate viewers about AI",
        target_audience="Tech enthusiasts",
        platform="youtube_long",
        language="en",
        duration_sec=120,
        content_style="educational",
        emotional_tone="inspirational",
        hook=HookStrategy(
            technique="question",
            opening_line="What if machines could think?",
            visual_hook="Futuristic city",
        ),
        storytelling=StorytellingStructure(
            framework="3-act",
            act_breakdown=["Intro", "Body", "Conclusion"],
            climax_moment="AI breakthrough",
            payoff="AI benefits society",
        ),
        cta=CTAStrategy(
            primary_cta="subscribe",
            placement="end-card",
            wording="Subscribe for more",
        ),
        visual_style="cinematic",
        editing_style="documentary",
        pacing="moderate",
        search_keywords=["AI", "machine learning", "deep learning"],
        hashtags=["AI", "technology", "future"],
        music_style="upbeat electronic",
        thumbnail_concept="AI brain graphic",
        success_metrics=SuccessMetrics(
            target_retention_pct=60.0,
            target_ctr_pct=5.0,
            target_watch_time_sec=120.0,
            primary_kpi="retention",
        ),
        downstream=DownstreamRequirements(),
        provider="test",
        model="test-model",
        generation_ms=100,
    )


@pytest.fixture
def sample_script_content() -> str:
    return (
        "Welcome to our video about artificial intelligence. "
        "Today we explore how AI is transforming our world. "
        "First, let's understand what AI really means. "
        "AI refers to machines that can learn and think. "
        "This technology is revolutionizing every industry. "
        "From healthcare to transportation, AI is everywhere. "
        "But with great power comes great responsibility. "
        "We must ensure AI is developed ethically. "
        "The future of AI is bright and full of possibilities. "
        "Thank you for watching and subscribe for more content."
    )


def sample_plan_factory(prompt: str = "test video") -> ProductionPlan:
    return ProductionPlan(
        schema_version="1.0.0",
        plan_id="plan_" + prompt.replace(" ", "_")[:20],
        created_at="2026-01-01T00:00:00",
        source_prompt=prompt,
        topic=prompt,
        objective="Test objective",
        target_audience="Test audience",
        platform="youtube_long",
        language="en",
        duration_sec=120,
        content_style="educational",
        emotional_tone="neutral",
        hook=HookStrategy(
            technique="question",
            opening_line="Hello!",
            visual_hook="Test visual",
        ),
        storytelling=StorytellingStructure(
            framework="3-act",
            act_breakdown=["Intro", "Body", "Conclusion"],
            climax_moment="Climax",
            payoff="Payoff",
        ),
        cta=CTAStrategy(
            primary_cta="subscribe",
            placement="end-card",
            wording="Subscribe",
        ),
        visual_style="modern",
        editing_style="dynamic",
        pacing="moderate",
        search_keywords=["test"],
        hashtags=["test"],
        music_style="ambient",
        thumbnail_concept="Test",
        success_metrics=SuccessMetrics(
            target_retention_pct=50.0,
            target_ctr_pct=3.0,
            target_watch_time_sec=120.0,
            primary_kpi="retention",
        ),
        downstream=DownstreamRequirements(),
        provider="test",
        model="test-model",
        generation_ms=0,
    )


def make_mock_generate(responses: dict[str, str] | None = None):
    def generate(prompt: str) -> str:
        if responses:
            for key, value in responses.items():
                if key in prompt:
                    return value
        return "Mock generated content for testing purposes."
    return generate


@pytest.fixture
def mock_generate():
    return make_mock_generate()


@pytest.fixture
def mock_upload():
    def upload(path: str, metadata: Any) -> str:
        return "test_video_id_12345"
    return upload


@pytest.fixture
def mock_notification():
    messages: list[str] = []

    def send(msg: str) -> None:
        messages.append(msg)

    send.messages = messages
    return send
