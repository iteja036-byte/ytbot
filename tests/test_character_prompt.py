from __future__ import annotations

import pytest

from app.pipeline.character_prompt import (
    SYSTEM_PROMPT,
    FALLBACKS,
    build_llm_prompt,
    parse_llm_response,
    get_fallback,
    generate_dialogue,
    CharacterDialogue,
)


# ---------------------------------------------------------------------------
# Trace examples  (from the module docstring)
# ---------------------------------------------------------------------------

_TRACE_THINKING = {
    "animation_state": "deep_thinking",
    "processing_subtask": "Analyzing retention spikes at second 45",
    "analytics": "retention=82% at :30, drop_off at :47, best_pacing=2.1s per scene",
    "expected_phrases": ("retention", "pacing"),
}

_TRACE_EDITING = {
    "animation_state": "crafting_assets",
    "processing_subtask": "Drafting voiceover script for product launch",
    "analytics": "best_performing_script_length=45s, hook_retention=91% at :05",
    "expected_phrases": ("hook", "retention"),
}

_TRACE_RECOVERY = {
    "animation_state": "system_critical",
    "processing_subtask": "Retrying asset generation after timeout",
    "analytics": "",
    "expected_phrases": ("latency", "resum", "retry"),
}


# ---------------------------------------------------------------------------
# System prompt tests
# ---------------------------------------------------------------------------


class TestSystemPromptStructure:
    """The prompt itself is valid and complete."""

    def test_system_prompt_is_non_empty(self) -> None:
        assert len(SYSTEM_PROMPT) > 200

    def test_system_prompt_contains_all_variable_names(self) -> None:
        for var in ("{avatar_current_animation_state}", "{processing_subtask}", "{last_video_analytics_history}"):
            assert var in SYSTEM_PROMPT, f"Missing variable {var} in system prompt"

    def test_system_prompt_contains_word_limit(self) -> None:
        assert "15" in SYSTEM_PROMPT

    def test_system_prompt_contains_no_emoji(self) -> None:
        assert "😊" not in SYSTEM_PROMPT
        assert "🔥" not in SYSTEM_PROMPT

    def test_system_prompt_enforces_raw_output(self) -> None:
        assert "Output ONLY" in SYSTEM_PROMPT
        assert "No prefixes" in SYSTEM_PROMPT

    def test_system_prompt_mentions_analytics_awareness(self) -> None:
        assert "analytics history" in SYSTEM_PROMPT or "analytics" in SYSTEM_PROMPT

    def test_system_prompt_forbids_filler(self) -> None:
        assert "filler" in SYSTEM_PROMPT.lower()


# ---------------------------------------------------------------------------
# Build LLM prompt tests
# ---------------------------------------------------------------------------


class TestBuildLlmPrompt:
    """The LLM input template is correctly formed."""

    def test_includes_all_variables(self) -> None:
        prompt = build_llm_prompt("deep_thinking", "Analyzing data", "retention=82%")
        assert "[state=deep_thinking]" in prompt
        assert "[subtask=Analyzing data]" in prompt
        assert "[analytics=retention=82%]" in prompt

    def test_empty_analytics(self) -> None:
        prompt = build_llm_prompt("crafting_assets", "Editing script", "")
        assert "[analytics=]" in prompt

    def test_ends_with_generate_instruction(self) -> None:
        prompt = build_llm_prompt("deep_thinking", "Processing", "data")
        assert prompt.endswith("Generate dialogue:")


# ---------------------------------------------------------------------------
# Parse LLM response tests
# ---------------------------------------------------------------------------


class TestParseLlmResponse:
    """Edge cases in LLM output cleanup."""

    def test_strips_surrounding_quotes(self) -> None:
        assert parse_llm_response('"Crafting the narrative."') == "Crafting the narrative."

    def test_strips_markdown_bold(self) -> None:
        assert parse_llm_response("**Rendering reality.**") == "Rendering reality."

    def test_strips_aethel_prefix(self) -> None:
        assert parse_llm_response("Aethel: Forging the blueprint.") == "Forging the blueprint."

    def test_strips_any_colon_prefix(self) -> None:
        assert parse_llm_response("Nova: Latency spike absorbed.") == "Latency spike absorbed."

    def test_strips_angle_prefix(self) -> None:
        assert parse_llm_response("> Forging the blueprint.") == "Forging the blueprint."

    def test_passes_clean_text_through(self) -> None:
        assert parse_llm_response("Forging the blueprint.") == "Forging the blueprint."

    def test_handles_empty_input(self) -> None:
        assert parse_llm_response("") == ""


# ---------------------------------------------------------------------------
# Fallback template tests
# ---------------------------------------------------------------------------


class TestFallbackTemplates:
    """Deterministic fallback produces correct dialogue per state/subtask."""

    # --- Trace example 1: deep_thinking + subtask matching ---
    def test_trace_thinking(self) -> None:
        line = get_fallback(
            animation_state="deep_thinking",
            processing_subtask="Analyzing retention spikes at second 45",
        )
        assert line == "Crunching the data. Pattern detected."
        assert len(line.split()) <= 15

    # --- Trace example 2: crafting_assets + subtask matching ---
    def test_trace_editing(self) -> None:
        line = get_fallback(
            animation_state="crafting_assets",
            processing_subtask="Drafting voiceover script for product launch",
        )
        # "script" is a known key in the subtask → picks "script" template
        assert line == "Words aligned with our proven pacing."
        assert len(line.split()) <= 15

    # --- Trace example 3: system_critical + timeout routing ---
    def test_trace_recovery(self) -> None:
        line = get_fallback(
            animation_state="system_critical",
            processing_subtask="Retrying asset generation after timeout",
        )
        # "timeout" in subtask → routed to timeout template
        assert line == "Latency spike absorbed. Restarting."
        assert len(line.split()) <= 15

    # --- All deep_thinking fallbacks are <= 15 words ---
    def test_all_deep_thinking_stages_have_fallbacks(self) -> None:
        for subtask in ("planner", "research", "unknown_task"):
            line = get_fallback(animation_state="deep_thinking", processing_subtask=subtask)
            assert line, f"Empty fallback for subtask={subtask}"
            assert len(line.split()) <= 15, f"Fallback too long: {line}"

    # --- All states have at least a default ---
    def test_all_states_have_defaults(self) -> None:
        for anim_state in ("deep_thinking", "crafting_assets", "rendering_charging",
                           "system_critical", "celebrating", "idle_ambient"):
            line = get_fallback(animation_state=anim_state, processing_subtask="unknown")
            assert line, f"Empty fallback for state={anim_state}"

    # --- Error context routing ---
    def test_system_critical_timeout_routing(self) -> None:
        line = get_fallback("system_critical", "request timed out")
        assert "latency" in line.lower() or "restart" in line.lower()

    def test_system_critical_auth_routing(self) -> None:
        line = get_fallback("system_critical", "authentication failed")
        assert "auth" in line.lower() or "re-authenticating" in line.lower() or "patience" in line.lower()

    def test_system_critical_rate_limit_routing(self) -> None:
        line = get_fallback("system_critical", "rate limit hit")
        assert "backing" in line.lower() or "window" in line.lower()

    def test_analytics_param_accepted_but_ignored(self) -> None:
        """The signature accepts the analytics param; fallbacks are static."""
        line = get_fallback(
            "deep_thinking", "planner", last_video_analytics_history="retention=99%",
        )
        assert line  # no crash, returns valid fallback


# ---------------------------------------------------------------------------
# Generate dialogue tests
# ---------------------------------------------------------------------------


class TestGenerateDialogue:
    """End-to-end: LLM path (simulated) and fallback path."""

    @pytest.mark.asyncio
    async def test_trace_thinking_uses_llm(self) -> None:
        """LLM returns a quote that references analytics (trace example 1)."""
        async def mock_llm(prompt: str, *, max_tokens: int = 64) -> str:
            return "Applying our high-retention pacing formula to this new script draft."

        result = await generate_dialogue(
            animation_state="deep_thinking",
            processing_subtask="Analyzing retention spikes at second 45",
            last_video_analytics_history="retention=82% at :30, drop_off at :47",
            llm=mock_llm,
        )
        assert result.source == "llm"
        assert len(result.text) > 0
        assert result.word_count <= 17

    @pytest.mark.asyncio
    async def test_trace_editing_uses_llm(self) -> None:
        """LLM returns a quote that references analytics (trace example 2)."""
        async def mock_llm(prompt: str, *, max_tokens: int = 64) -> str:
            return "Shaping the hook to match our 91% retention window."

        result = await generate_dialogue(
            animation_state="crafting_assets",
            processing_subtask="Drafting voiceover script for product launch",
            last_video_analytics_history="hook_retention=91% at :05",
            llm=mock_llm,
        )
        assert result.source == "llm"
        assert result.word_count <= 17

    @pytest.mark.asyncio
    async def test_trace_recovery_uses_fallback(self) -> None:
        """When LLM is None, system_critical falls back to deterministic template."""
        result = await generate_dialogue(
            animation_state="system_critical",
            processing_subtask="Retrying asset generation after timeout",
            last_video_analytics_history="",
            llm=None,
        )
        assert result.source == "fallback"
        assert result.word_count <= 15
        assert len(result.text) > 0

    @pytest.mark.asyncio
    async def test_uses_llm_when_available(self) -> None:
        async def mock_llm(prompt: str, *, max_tokens: int = 64) -> str:
            return "Crafting the narrative. Every word precise."

        result = await generate_dialogue(
            animation_state="deep_thinking",
            processing_subtask="script",
            last_video_analytics_history="",
            llm=mock_llm,
        )
        assert isinstance(result, CharacterDialogue)
        assert result.source == "llm"
        assert len(result.text) > 0
        assert result.word_count <= 17

    @pytest.mark.asyncio
    async def test_falls_back_when_llm_returns_garbage(self) -> None:
        async def bad_llm(prompt: str, *, max_tokens: int = 64) -> str:
            return "Sure thing my friend here is some dialogue that is way too long and rambling without any sharp energy at all so it gets discarded entirely."

        result = await generate_dialogue(
            animation_state="deep_thinking",
            processing_subtask="script",
            last_video_analytics_history="",
            llm=bad_llm,
        )
        # 23+ words → exceeds soft cap of 17 → triggers fallback
        assert result.source == "fallback"
        assert result.word_count <= 15

    @pytest.mark.asyncio
    async def test_falls_back_when_llm_raises(self) -> None:
        async def broken_llm(prompt: str, *, max_tokens: int = 64) -> str:
            raise RuntimeError("Ollama not reachable")

        result = await generate_dialogue(
            animation_state="deep_thinking",
            processing_subtask="planner",
            last_video_analytics_history="",
            llm=broken_llm,
        )
        assert result.source == "fallback"
        assert len(result.text) > 0

    @pytest.mark.asyncio
    async def test_no_llm_always_uses_fallback(self) -> None:
        result = await generate_dialogue(
            animation_state="celebrating",
            processing_subtask="upload",
            last_video_analytics_history="",
            llm=None,
        )
        assert result.source == "fallback"
        assert result.text


# ---------------------------------------------------------------------------
# CharacterDialogue contract tests
# ---------------------------------------------------------------------------


class TestCharacterDialogueContract:
    """CharacterDialogue output shape."""

    def test_word_count_property(self) -> None:
        d = CharacterDialogue(source="llm", text="Rendering reality. Frame by frame.")
        assert d.word_count == 5

    def test_empty_dialogue_has_zero_words(self) -> None:
        d = CharacterDialogue(source="fallback", text="")
        assert d.word_count == 0

    def test_max_word_count_under_15(self) -> None:
        """Every fallback template in the dict must be <= 15 words."""
        for state, stage_map in FALLBACKS.items():
            for stage_key, line in stage_map.items():
                wc = len(line.split())
                assert wc <= 15, (
                    f"Fallback too long: state={state!r} key={stage_key!r} "
                    f"words={wc} text={line!r}"
                )
