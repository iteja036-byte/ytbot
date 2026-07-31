from __future__ import annotations

import pytest

from app.identity.models import CompanionIdentity
from app.identity.repository import IdentityRepository


class InMemoryIdentityRepository:
    """Minimal in-memory test double implementing the IdentityRepository protocol."""

    def __init__(self) -> None:
        self._store: dict[str, CompanionIdentity] = {}

    async def get(self, identity_id: str) -> CompanionIdentity | None:
        return self._store.get(identity_id)

    async def save(self, identity: CompanionIdentity) -> None:
        self._store[identity.identity_id] = identity

    async def delete(self, identity_id: str) -> None:
        self._store.pop(identity_id, None)

    async def list_all(self) -> list[CompanionIdentity]:
        return list(self._store.values())


@pytest.mark.asyncio
class TestIdentityRepository:
    async def test_save_and_get(self) -> None:
        repo = InMemoryIdentityRepository()
        identity = CompanionIdentity(
            identity_id="id-1",
            display_name="Aethel",
            appearance_preset_id="preset_001",
            voice_config_id="voice_002",
        )
        await repo.save(identity)
        retrieved = await repo.get("id-1")
        assert retrieved is not None
        assert retrieved.display_name == "Aethel"
        assert retrieved.appearance_preset_id == "preset_001"
        assert retrieved.voice_config_id == "voice_002"

    async def test_get_nonexistent_returns_none(self) -> None:
        repo = InMemoryIdentityRepository()
        result = await repo.get("nonexistent")
        assert result is None

    async def test_save_overwrites_existing(self) -> None:
        repo = InMemoryIdentityRepository()
        original = CompanionIdentity(
            identity_id="id-1", display_name="original",
            appearance_preset_id="p1", voice_config_id="v1",
        )
        updated = CompanionIdentity(
            identity_id="id-1", display_name="updated",
            appearance_preset_id="p2", voice_config_id="v2",
        )
        await repo.save(original)
        await repo.save(updated)
        retrieved = await repo.get("id-1")
        assert retrieved is not None
        assert retrieved.display_name == "updated"

    async def test_delete_removes_identity(self) -> None:
        repo = InMemoryIdentityRepository()
        identity = CompanionIdentity(
            identity_id="id-2", display_name="N",
            appearance_preset_id="p", voice_config_id="v",
        )
        await repo.save(identity)
        await repo.delete("id-2")
        assert await repo.get("id-2") is None

    async def test_delete_nonexistent_is_noop(self) -> None:
        repo = InMemoryIdentityRepository()
        await repo.delete("nonexistent")  # should not raise

    async def test_list_all_empty(self) -> None:
        repo = InMemoryIdentityRepository()
        assert await repo.list_all() == []

    async def test_list_all_returns_all_saved(self) -> None:
        repo = InMemoryIdentityRepository()
        ids = ["a", "b", "c"]
        for i in ids:
            await repo.save(CompanionIdentity(
                identity_id=i, display_name=f"D{i}",
                appearance_preset_id="p", voice_config_id="v",
            ))
        result = await repo.list_all()
        assert len(result) == 3
        assert {r.identity_id for r in result} == set(ids)

    async def test_runtime_checkable(self) -> None:
        repo = InMemoryIdentityRepository()
        assert isinstance(repo, IdentityRepository)
