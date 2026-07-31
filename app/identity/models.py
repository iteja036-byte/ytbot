from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CompanionIdentity:
    identity_id: str
    display_name: str
    appearance_preset_id: str
    voice_config_id: str
