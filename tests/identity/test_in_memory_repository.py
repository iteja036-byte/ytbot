from __future__ import annotations

import pytest

from app.identity.in_memory_repository import InMemoryIdentityRepository
from app.identity.models import CompanionIdentity
from app.identity.repository import IdentityRepository


@pytest.fixture
def empty_repo() -> InMemoryIdentityRepository:
    return InMemoryIdentityRepository()


@pytest.fixture
def sample_identity() -> CompanionIdentity:
    return CompanionIdentity(
        identity_id="id-1",
        display_name="Aethel",
        appearance_preset_id="preset_001",
        voice_config_id="voice_002",
    )


@pytest.mark.asyncio
class TestInMemoryIdentityRepository:
    async def test_save_and_get(self, empty_repo: InMemoryIdentityRepository, sample_identity: CompanionIdentity) -> None:
        await empty_repo.save(sample_identity)
        retrieved = await empty_repo.get("id-1")
        assert retrieved is not None
        assert retrieved.identity_id == "id-1"
        assert retrieved.display_name == "Aethel"
        assert retrieved.appearance_preset_id == "preset_001"
        assert retrieved.voice_config_id == "voice_002"

    async def test_get_nonexistent_returns_none(self, empty_repo: InMemoryIdentityRepository) -> None:
        result = await empty_repo.get("nonexistent")
        assert result is None

    async def test_save_overwrites_existing(self, empty_repo: InMemoryIdentityRepository) -> None:
        original = CompanionIdentity(
            identity_id="id-1", display_name="original",
            appearance_preset_id="p1", voice_config_id="v1",
        )
        updated = CompanionIdentity(
            identity_id="id-1", display_name="updated",
            appearance_preset_id="p2", voice_config_id="v2",
        )
        await empty_repo.save(original)
        await empty_repo.save(updated)
        retrieved = await empty_repo.get("id-1")
        assert retrieved is not None
        assert retrieved.display_name == "updated"

    async def test_delete_removes_identity(self, empty_repo: InMemoryIdentityRepository, sample_identity: CompanionIdentity) -> None:
        await empty_repo.save(sample_identity)
        await empty_repo.delete("id-1")
        assert await empty_repo.get("id-1") is None

    async def test_delete_nonexistent_is_noop(self, empty_repo: InMemoryIdentityRepository) -> None:
        await empty_repo.delete("nonexistent")

    async def test_list_all_empty_when_nothing_saved(self, empty_repo: InMemoryIdentityRepository) -> None:
        assert await empty_repo.list_all() == []

    async def test_list_all_returns_all_saved(self, empty_repo: InMemoryIdentityRepository) -> None:
        ids = ["a", "b", "c"]
        for i in ids:
            await empty_repo.save(CompanionIdentity(
                identity_id=i, display_name=f"D{i}",
                appearance_preset_id="p", voice_config_id="v",
            ))
        result = await empty_repo.list_all()
        assert len(result) == 3
        assert {r.identity_id for r in result} == set(ids)

    async def test_list_all_returns_detached_copy(self, empty_repo: InMemoryIdentityRepository, sample_identity: CompanionIdentity) -> None:
        await empty_repo.save(sample_identity)
        result = await empty_repo.list_all()
        result.clear()
        assert await empty_repo.get("id-1") is not None

    async def test_keyed_by_identity_id_not_display_name(self, empty_repo: InMemoryIdentityRepository) -> None:
        a = CompanionIdentity(
            identity_id="id-1", display_name="Alice",
            appearance_preset_id="p", voice_config_id="v",
        )
        b = CompanionIdentity(
            identity_id="id-2", display_name="Bob",
            appearance_preset_id="p", voice_config_id="v",
        )
        await empty_repo.save(a)
        await empty_repo.save(b)
        assert await empty_repo.get("id-1") is a
        assert await empty_repo.get("id-2") is b

    async def test_preserves_object_identity(self, empty_repo: InMemoryIdentityRepository, sample_identity: CompanionIdentity) -> None:
        await empty_repo.save(sample_identity)
        retrieved = await empty_repo.get("id-1")
        assert retrieved is sample_identity

    async def test_satisfies_protocol(self, empty_repo: InMemoryIdentityRepository) -> None:
        assert isinstance(empty_repo, IdentityRepository)
