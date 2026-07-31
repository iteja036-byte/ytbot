from __future__ import annotations

import pytest

from app.pipeline.presence_protocol import (
    ProductionStage,
    OperationalStatus,
    SystemCognitiveState,
    GranularTelemetryMetrics,
    SystemVibeVector,
    cognitive_state_to_dict,
    cognitive_state_from_dict,
    telemetry_to_dict,
    telemetry_from_dict,
    vibe_vector_to_dict,
    vibe_vector_from_dict,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def cognitive() -> SystemCognitiveState:
    return SystemCognitiveState(
        current_stage=ProductionStage.GENERATING,
        operational_status=OperationalStatus.PROCESSING,
        urgency_index=0.75,
        confidence_score=0.62,
    )


@pytest.fixture
def telemetry() -> GranularTelemetryMetrics:
    return GranularTelemetryMetrics(
        items_processed=142,
        items_rejected=7,
        items_accepted=18,
        activity_log_string="Synthesizing script paragraph 4 based on high-retention parameters",
        estimated_remaining_seconds=320.5,
    )


@pytest.fixture
def vibe() -> SystemVibeVector:
    return SystemVibeVector(
        energy=0.85,
        focus_density=0.65,
        health=0.98,
    )


# ---------------------------------------------------------------------------
# SystemCognitiveState
# ---------------------------------------------------------------------------


class TestSystemCognitiveState:
    def test_valid(self, cognitive: SystemCognitiveState) -> None:
        assert cognitive.current_stage == ProductionStage.GENERATING
        assert cognitive.operational_status == OperationalStatus.PROCESSING
        assert cognitive.urgency_index == 0.75
        assert cognitive.confidence_score == 0.62

    def test_stages_enum_values(self) -> None:
        assert ProductionStage.RESEARCH.value == "research"
        assert ProductionStage.PLANNING.value == "planning"
        assert ProductionStage.SCRIPTING.value == "scripting"
        assert ProductionStage.GENERATING.value == "generating"
        assert ProductionStage.EDITING.value == "editing"
        assert ProductionStage.PUBLISHING.value == "publishing"

    def test_statuses_enum_values(self) -> None:
        assert OperationalStatus.IDLE.value == "idle"
        assert OperationalStatus.PROCESSING.value == "processing"
        assert OperationalStatus.PAUSED_FOR_REVIEW.value == "paused_for_review"
        assert OperationalStatus.RECOVERING_FROM_ERROR.value == "recovering_from_error"

    def test_urgency_below_zero(self) -> None:
        with pytest.raises(ValueError, match="urgency_index"):
            SystemCognitiveState(
                current_stage=ProductionStage.RESEARCH,
                operational_status=OperationalStatus.IDLE,
                urgency_index=-0.1,
                confidence_score=0.5,
            )

    def test_urgency_above_one(self) -> None:
        with pytest.raises(ValueError, match="urgency_index"):
            SystemCognitiveState(
                current_stage=ProductionStage.RESEARCH,
                operational_status=OperationalStatus.IDLE,
                urgency_index=1.1,
                confidence_score=0.5,
            )

    def test_confidence_below_zero(self) -> None:
        with pytest.raises(ValueError, match="confidence_score"):
            SystemCognitiveState(
                current_stage=ProductionStage.RESEARCH,
                operational_status=OperationalStatus.IDLE,
                urgency_index=0.5,
                confidence_score=-0.01,
            )

    def test_confidence_above_one(self) -> None:
        with pytest.raises(ValueError, match="confidence_score"):
            SystemCognitiveState(
                current_stage=ProductionStage.RESEARCH,
                operational_status=OperationalStatus.IDLE,
                urgency_index=0.5,
                confidence_score=1.01,
            )

    def test_boundaries(self) -> None:
        state = SystemCognitiveState(
            current_stage=ProductionStage.EDITING,
            operational_status=OperationalStatus.PAUSED_FOR_REVIEW,
            urgency_index=0.0,
            confidence_score=1.0,
        )
        assert state.urgency_index == 0.0
        assert state.confidence_score == 1.0

    def test_immutable(self, cognitive: SystemCognitiveState) -> None:
        with pytest.raises(AttributeError):
            cognitive.urgency_index = 0.5  # type: ignore[misc]


# ---------------------------------------------------------------------------
# GranularTelemetryMetrics
# ---------------------------------------------------------------------------


class TestGranularTelemetryMetrics:
    def test_valid(self, telemetry: GranularTelemetryMetrics) -> None:
        assert telemetry.items_processed == 142
        assert telemetry.items_rejected == 7
        assert telemetry.items_accepted == 18
        assert "paragraph 4" in telemetry.activity_log_string
        assert telemetry.estimated_remaining_seconds == 320.5

    def test_negative_processed(self) -> None:
        with pytest.raises(ValueError, match="items_processed"):
            GranularTelemetryMetrics(
                items_processed=-1,
                items_rejected=0,
                items_accepted=0,
                activity_log_string="starting",
                estimated_remaining_seconds=100.0,
            )

    def test_negative_rejected(self) -> None:
        with pytest.raises(ValueError, match="items_rejected"):
            GranularTelemetryMetrics(
                items_processed=10,
                items_rejected=-5,
                items_accepted=0,
                activity_log_string="starting",
                estimated_remaining_seconds=100.0,
            )

    def test_negative_accepted(self) -> None:
        with pytest.raises(ValueError, match="items_accepted"):
            GranularTelemetryMetrics(
                items_processed=10,
                items_rejected=0,
                items_accepted=-1,
                activity_log_string="starting",
                estimated_remaining_seconds=100.0,
            )

    def test_empty_activity_string(self) -> None:
        with pytest.raises(ValueError, match="activity_log_string"):
            GranularTelemetryMetrics(
                items_processed=0,
                items_rejected=0,
                items_accepted=0,
                activity_log_string="   ",
                estimated_remaining_seconds=0.0,
            )

    def test_negative_remaining_seconds(self) -> None:
        with pytest.raises(ValueError, match="estimated_remaining_seconds"):
            GranularTelemetryMetrics(
                items_processed=0,
                items_rejected=0,
                items_accepted=0,
                activity_log_string="done",
                estimated_remaining_seconds=-1.0,
            )

    def test_zero_remaining_seconds(self) -> None:
        m = GranularTelemetryMetrics(
            items_processed=10,
            items_rejected=1,
            items_accepted=9,
            activity_log_string="complete",
            estimated_remaining_seconds=0.0,
        )
        assert m.estimated_remaining_seconds == 0.0

    def test_zero_items_accepted(self) -> None:
        m = GranularTelemetryMetrics(
            items_processed=5,
            items_rejected=5,
            items_accepted=0,
            activity_log_string="all rejected",
            estimated_remaining_seconds=10.0,
        )
        assert m.items_accepted == 0

    def test_immutable(self, telemetry: GranularTelemetryMetrics) -> None:
        with pytest.raises(AttributeError):
            telemetry.items_processed = 200  # type: ignore[misc]


# ---------------------------------------------------------------------------
# SystemVibeVector
# ---------------------------------------------------------------------------


class TestSystemVibeVector:
    def test_valid(self, vibe: SystemVibeVector) -> None:
        assert vibe.energy == 0.85
        assert vibe.focus_density == 0.65
        assert vibe.health == 0.98

    def test_energy_below_zero(self) -> None:
        with pytest.raises(ValueError, match="energy"):
            SystemVibeVector(energy=-0.01, focus_density=0.5, health=0.5)

    def test_energy_above_one(self) -> None:
        with pytest.raises(ValueError, match="energy"):
            SystemVibeVector(energy=1.1, focus_density=0.5, health=0.5)

    def test_focus_density_below_zero(self) -> None:
        with pytest.raises(ValueError, match="focus_density"):
            SystemVibeVector(energy=0.5, focus_density=-0.5, health=0.5)

    def test_focus_density_above_one(self) -> None:
        with pytest.raises(ValueError, match="focus_density"):
            SystemVibeVector(energy=0.5, focus_density=1.5, health=0.5)

    def test_health_below_zero(self) -> None:
        with pytest.raises(ValueError, match="health"):
            SystemVibeVector(energy=0.5, focus_density=0.5, health=-0.1)

    def test_health_above_one(self) -> None:
        with pytest.raises(ValueError, match="health"):
            SystemVibeVector(energy=0.5, focus_density=0.5, health=1.01)

    def test_zero_state(self) -> None:
        v = SystemVibeVector(energy=0.0, focus_density=0.0, health=0.0)
        assert v.energy == 0.0
        assert v.focus_density == 0.0
        assert v.health == 0.0

    def test_full_state(self) -> None:
        v = SystemVibeVector(energy=1.0, focus_density=1.0, health=1.0)
        assert v.energy == 1.0
        assert v.focus_density == 1.0
        assert v.health == 1.0

    def test_immutable(self, vibe: SystemVibeVector) -> None:
        with pytest.raises(AttributeError):
            vibe.energy = 0.0  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Serialisation round-trips
# ---------------------------------------------------------------------------


class TestCognitiveSerialisation:
    def test_round_trip(self, cognitive: SystemCognitiveState) -> None:
        data = cognitive_state_to_dict(cognitive)
        recovered = cognitive_state_from_dict(data)
        assert recovered == cognitive
        assert recovered.current_stage == ProductionStage.GENERATING
        assert recovered.urgency_index == 0.75

    def test_payload_type_discriminator(self, cognitive: SystemCognitiveState) -> None:
        data = cognitive_state_to_dict(cognitive)
        assert data["_payload_type"] == "SystemCognitiveState"

    def test_from_dict_maps_enums(self) -> None:
        state = cognitive_state_from_dict({
            "current_stage": "publishing",
            "operational_status": "idle",
            "urgency_index": 0.3,
            "confidence_score": 0.9,
            "_payload_type": "SystemCognitiveState",
        })
        assert state.current_stage == ProductionStage.PUBLISHING
        assert state.operational_status == OperationalStatus.IDLE
        assert state.confidence_score == 0.9


class TestTelemetrySerialisation:
    def test_round_trip(self, telemetry: GranularTelemetryMetrics) -> None:
        data = telemetry_to_dict(telemetry)
        recovered = telemetry_from_dict(data)
        assert recovered == telemetry
        assert recovered.items_processed == 142
        assert recovered.estimated_remaining_seconds == 320.5

    def test_payload_type_discriminator(self, telemetry: GranularTelemetryMetrics) -> None:
        data = telemetry_to_dict(telemetry)
        assert data["_payload_type"] == "GranularTelemetryMetrics"

    def test_from_dict(self) -> None:
        m = telemetry_from_dict({
            "items_processed": 5,
            "items_rejected": 0,
            "items_accepted": 3,
            "activity_log_string": "testing",
            "estimated_remaining_seconds": 10.0,
            "_payload_type": "GranularTelemetryMetrics",
        })
        assert m.items_processed == 5
        assert m.items_accepted == 3
        assert m.activity_log_string == "testing"


class TestVibeSerialisation:
    def test_round_trip(self, vibe: SystemVibeVector) -> None:
        data = vibe_vector_to_dict(vibe)
        recovered = vibe_vector_from_dict(data)
        assert recovered == vibe
        assert recovered.energy == 0.85
        assert recovered.focus_density == 0.65

    def test_payload_type_discriminator(self, vibe: SystemVibeVector) -> None:
        data = vibe_vector_to_dict(vibe)
        assert data["_payload_type"] == "SystemVibeVector"

    def test_from_dict(self) -> None:
        v = vibe_vector_from_dict({
            "energy": 0.1,
            "focus_density": 0.2,
            "health": 0.3,
            "_payload_type": "SystemVibeVector",
        })
        assert v.energy == 0.1
        assert v.focus_density == 0.2
        assert v.health == 0.3
