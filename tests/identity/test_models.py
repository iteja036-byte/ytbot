from __future__ import annotations

import pytest

from app.identity.models import CompanionIdentity


class TestCompanionIdentity:
    def test_initializes_successfully(self) -> None:
        identity = CompanionIdentity(
            identity_id="550e8400-e29b-41d4-a716-446655440000",
            display_name="Aethel",
            appearance_preset_id="preset_001",
            voice_config_id="voice_002",
        )
        assert identity.identity_id == "550e8400-e29b-41d4-a716-446655440000"
        assert identity.display_name == "Aethel"
        assert identity.appearance_preset_id == "preset_001"
        assert identity.voice_config_id == "voice_002"

    def test_immutable(self) -> None:
        identity = CompanionIdentity(
            identity_id="id1",
            display_name="test",
            appearance_preset_id="a1",
            voice_config_id="v1",
        )
        with pytest.raises(AttributeError):
            identity.display_name = "other"  # type: ignore[misc]
