from __future__ import annotations

import pytest

from app.pipeline.character_engine import (
    CharacterEngine,
    CharacterMood,
    CharacterOutput,
)
from app.pipeline.event_payloads import (
    StageStartedPayload,
    StageProgressUpdatePayload,
    StageRecoverableErrorPayload,
    StageCriticalFailurePayload,
    StageCompletedPayload,
)


class TestCharacterEngineIdle:
    """Start idle and respond to the first event."""

    def test_idle_ignores_everything_except_stage_start(self) -> None:
        engine = CharacterEngine()
        assert engine.mood == CharacterMood.IDLE

        # These should all fail assertion because no transition is defined
        # from IDLE for these event types.
        for bad in [
            StageProgressUpdatePayload("planner", 10.0, "init"),
            StageRecoverableErrorPayload("planner", "err", 0, 1.0),
            StageCriticalFailurePayload("planner", "X", "fix it"),
            StageCompletedPayload("planner", 100, "ok"),
        ]:
            with pytest.raises(AssertionError, match="No transition defined"):
                engine.ingest(bad)

    def test_idle_transitions_to_focus_on_stage_start(self) -> None:
        engine = CharacterEngine()
        out = engine.ingest(StageStartedPayload("planner", 2000, "begin"))
        assert isinstance(out, CharacterOutput)
        assert out.mood == CharacterMood.FOCUS_CHARGING
        assert out.animation_token in ("idle_awaken", "idle_ignite")
        assert "planner" in out.speech_text


class TestCharacterEngineFocusCharging:
    """Normal pipeline execution flow."""

    def test_progress_stays_in_focus(self) -> None:
        engine = CharacterEngine(CharacterMood.FOCUS_CHARGING)
        out = engine.ingest(StageProgressUpdatePayload("research", 42.0, "fetching sources"))
        assert out.mood == CharacterMood.FOCUS_CHARGING
        assert out.animation_token in ("focus_intensify", "focus_scan", "focus_process")
        assert "fetching sources" in out.speech_text

    def test_progress_speech_varies_by_percent(self) -> None:
        engine = CharacterEngine(CharacterMood.FOCUS_CHARGING)
        early = engine.ingest(StageProgressUpdatePayload("research", 10.0, "init"))
        assert "Beginning" in early.speech_text

        mid = engine.ingest(StageProgressUpdatePayload("research", 50.0, "processing"))
        assert "Working" in mid.speech_text

        late = engine.ingest(StageProgressUpdatePayload("research", 90.0, "finalizing"))
        assert "Almost there" in late.speech_text

    def test_completed_transitions_to_celebrating(self) -> None:
        engine = CharacterEngine(CharacterMood.FOCUS_CHARGING)
        out = engine.ingest(StageCompletedPayload("script", 3200, "scenes=8, words=1450"))
        assert out.mood == CharacterMood.CELEBRATING
        assert out.animation_token in ("focus_soften", "focus_to_celebrate")
        assert "script" in out.speech_text
        assert "3200ms" in out.speech_text

    def test_recoverable_error_transitions_to_panic(self) -> None:
        engine = CharacterEngine(CharacterMood.FOCUS_CHARGING)
        out = engine.ingest(StageRecoverableErrorPayload("assets", "timeout", 0, 2.0))
        assert out.mood == CharacterMood.PANICKED_REPAIR
        assert "focus" in out.animation_token
        assert "timeout" in out.speech_text
        assert engine.retry_count == 0

    def test_critical_failure_transitions_to_anxious(self) -> None:
        engine = CharacterEngine(CharacterMood.FOCUS_CHARGING)
        out = engine.ingest(StageCriticalFailurePayload("upload", "AUTH_EXPIRED", "Re-auth required"))
        assert out.mood == CharacterMood.ANXIOUS_WAITING
        assert "anxious" in out.animation_token or "focus" in out.animation_token
        assert "AUTH_EXPIRED" in out.speech_text


class TestCharacterEngineCelebrating:
    """What happens after a stage completes successfully."""

    def test_next_stage_starts_from_celebrating(self) -> None:
        engine = CharacterEngine(CharacterMood.CELEBRATING)
        out = engine.ingest(StageStartedPayload("research", 1500, "gathering data"))
        assert out.mood == CharacterMood.FOCUS_CHARGING
        assert "focus" in out.animation_token or "celebrate" in out.animation_token

    def test_progress_from_celebrating_is_graceful(self) -> None:
        engine = CharacterEngine(CharacterMood.CELEBRATING)
        out = engine.ingest(StageProgressUpdatePayload("research", 10.0, "init"))
        assert out.mood == CharacterMood.FOCUS_CHARGING

    def test_another_completion_stays_celebrating(self) -> None:
        engine = CharacterEngine(CharacterMood.CELEBRATING)
        out = engine.ingest(StageCompletedPayload("video", 8400, "output=final.mp4"))
        assert out.mood == CharacterMood.CELEBRATING
        assert "celebrate" in out.animation_token


class TestCharacterEnginePanickedRepair:
    """Recovery flows — the critical edge case."""

    def test_recovery_via_progress_returns_to_focus(self) -> None:
        """The stated edge case: recovery event in PANICKED_REPAIR → FOCUS_CHARGING."""
        engine = CharacterEngine(CharacterMood.PANICKED_REPAIR)
        out = engine.ingest(StageProgressUpdatePayload("assets", 60.0, "retrying download"))
        assert out.mood == CharacterMood.FOCUS_CHARGING, (
            f"Expected FOCUS_CHARGING on recovery, got {out.mood.value}"
        )
        assert out.animation_token == "repair_to_focus"
        assert "Stabilized" in out.speech_text

    def test_recovery_via_stage_start_returns_to_focus(self) -> None:
        engine = CharacterEngine(CharacterMood.PANICKED_REPAIR)
        out = engine.ingest(StageStartedPayload("assets", 3000, "restarting asset search"))
        assert out.mood == CharacterMood.FOCUS_CHARGING
        assert out.animation_token == "repair_to_focus"

    def test_successful_retry_goes_to_celebrating(self) -> None:
        engine = CharacterEngine(CharacterMood.PANICKED_REPAIR)
        out = engine.ingest(StageCompletedPayload("assets", 4500, "images=24, clips=6"))
        assert out.mood == CharacterMood.CELEBRATING
        assert out.animation_token == "repair_to_celebrate"

    def test_another_error_stays_in_panic(self) -> None:
        engine = CharacterEngine(CharacterMood.PANICKED_REPAIR)
        out = engine.ingest(StageRecoverableErrorPayload("assets", "timeout again", 2, 4.0))
        assert out.mood == CharacterMood.PANICKED_REPAIR
        assert "panic" in out.animation_token
        assert engine.retry_count == 2

    def test_escalation_to_anxious(self) -> None:
        engine = CharacterEngine(CharacterMood.PANICKED_REPAIR)
        out = engine.ingest(StageCriticalFailurePayload("assets", "NO_ASSETS_FOUND", "Add keywords"))
        assert out.mood == CharacterMood.ANXIOUS_WAITING
        assert out.animation_token == "panic_to_anxious"


class TestCharacterEngineAnxiousWaiting:
    """Waiting for user intervention."""

    def test_user_resolves_via_stage_start(self) -> None:
        engine = CharacterEngine(CharacterMood.ANXIOUS_WAITING)
        out = engine.ingest(StageStartedPayload("upload", 2000, "retrying upload"))
        assert out.mood == CharacterMood.FOCUS_CHARGING
        assert out.animation_token == "anxious_to_focus"

    def test_user_resolves_via_progress(self) -> None:
        engine = CharacterEngine(CharacterMood.ANXIOUS_WAITING)
        out = engine.ingest(StageProgressUpdatePayload("upload", 30.0, "re-authenticating"))
        assert out.mood == CharacterMood.FOCUS_CHARGING
        assert "Resuming" in out.speech_text

    def test_user_resolves_with_completion(self) -> None:
        engine = CharacterEngine(CharacterMood.ANXIOUS_WAITING)
        out = engine.ingest(StageCompletedPayload("upload", 5000, "uploaded"))
        assert out.mood == CharacterMood.CELEBRATING

    def test_another_critical_stays_anxious(self) -> None:
        engine = CharacterEngine(CharacterMood.ANXIOUS_WAITING)
        out = engine.ingest(StageCriticalFailurePayload("upload", "AUTH_EXPIRED", "Re-auth"))
        assert out.mood == CharacterMood.ANXIOUS_WAITING
        assert "anxious" in out.animation_token


class TestCharacterEngineMetadata:
    """Verify the engine tracks stage name and retry count correctly."""

    def test_stage_name_updates(self) -> None:
        engine = CharacterEngine()
        engine.ingest(StageStartedPayload("planner", 1000, "go"))
        assert engine.stage_name == "planner"
        engine.ingest(StageStartedPayload("research", 2000, "dig"))
        assert engine.stage_name == "research"

    def test_retry_count_tracked(self) -> None:
        engine = CharacterEngine(CharacterMood.FOCUS_CHARGING)
        engine.ingest(StageRecoverableErrorPayload("script", "err", 0, 2.0))
        assert engine.retry_count == 0
        engine.ingest(StageRecoverableErrorPayload("script", "err2", 1, 4.0))
        assert engine.retry_count == 1

    def test_retry_reset_on_fresh_start(self) -> None:
        engine = CharacterEngine(CharacterMood.FOCUS_CHARGING)
        engine.ingest(StageRecoverableErrorPayload("script", "err", 2, 4.0))
        assert engine.retry_count == 2
        engine.ingest(StageStartedPayload("script", 1000, "retry"))
        assert engine.retry_count == 0


class TestCharacterEngineOutputContract:
    """Every ingest() call returns a valid CharacterOutput."""

    @staticmethod
    def _all_payloads():
        return [
            StageStartedPayload("st", 100, "ctx"),
            StageProgressUpdatePayload("st", 50.0, "work"),
            StageRecoverableErrorPayload("st", "err", 1, 2.0),
            StageCriticalFailurePayload("st", "ERR", "fix"),
            StageCompletedPayload("st", 500, "done"),
        ]

    def test_output_is_immutable_dataclass(self) -> None:
        engine = CharacterEngine(CharacterMood.FOCUS_CHARGING)
        out = engine.ingest(StageCompletedPayload("st", 100, "done"))
        assert isinstance(out, CharacterOutput)
        # Frozen — should raise on setattr
        with pytest.raises(AttributeError):
            out.mood = CharacterMood.IDLE  # type: ignore[misc]

    def test_every_event_produces_non_empty_output(self) -> None:
        engine = CharacterEngine(CharacterMood.FOCUS_CHARGING)
        for p in self._all_payloads():
            out = engine.ingest(p)
            assert isinstance(out.mood, CharacterMood)
            assert isinstance(out.animation_token, str) and len(out.animation_token) > 0
            assert isinstance(out.speech_text, str) and len(out.speech_text) > 0

    def test_animation_token_never_contains_spaces(self) -> None:
        engine = CharacterEngine(CharacterMood.FOCUS_CHARGING)
        for p in self._all_payloads():
            out = engine.ingest(p)
            assert " " not in out.animation_token, (
                f"animation_token must be a single token: {out.animation_token!r}"
            )
