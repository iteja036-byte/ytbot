from __future__ import annotations

import pytest

from app.identity.in_memory_repository import InMemoryIdentityRepository
from app.identity.models import CompanionIdentity
from app.identity.service import (
    IdentityAlreadyExistsError,
    IdentityNotFoundError,
    IdentityService,
)


@pytest.fixture
def repo() -> InMemoryIdentityRepository:
    return InMemoryIdentityRepository()


@pytest.fixture
def service(repo: InMemoryIdentityRepository) -> IdentityService:
    return IdentityService(repo)


@pytest.fixture
def sample() -> CompanionIdentity:
    return CompanionIdentity(
        identity_id="id-1",
        display_name="Aethel",
        appearance_preset_id="preset_001",
        voice_config_id="voice_002",
    )


@pytest.mark.asyncio
class TestIdentityService:
    async def test_create_saves_and_returns_identity(
        self, service: IdentityService, sample: CompanionIdentity
    ) -> None:
        result = await service.create(sample)
        assert result is sample
        retrieved = await service.get("id-1")
        assert retrieved is not None
        assert retrieved.display_name == "Aethel"

    async def test_create_raises_on_duplicate(
        self, service: IdentityService, sample: CompanionIdentity
    ) -> None:
        await service.create(sample)
        with pytest.raises(IdentityAlreadyExistsError) as exc:
            await service.create(sample)
        assert exc.value.identity_id == "id-1"

    async def test_get_returns_identity(
        self, service: IdentityService, sample: CompanionIdentity
    ) -> None:
        await service.create(sample)
        result = await service.get("id-1")
        assert result is not None
        assert result.identity_id == "id-1"
        assert result.display_name == "Aethel"

    async def test_get_nonexistent_returns_none(
        self, service: IdentityService
    ) -> None:
        result = await service.get("nonexistent")
        assert result is None

    async def test_update_replaces_existing(
        self, service: IdentityService, sample: CompanionIdentity
    ) -> None:
        await service.create(sample)
        updated = CompanionIdentity(
            identity_id="id-1",
            display_name="UpdatedAethel",
            appearance_preset_id="preset_002",
            voice_config_id="voice_003",
        )
        result = await service.update(updated)
        assert result is updated
        retrieved = await service.get("id-1")
        assert retrieved is not None
        assert retrieved.display_name == "UpdatedAethel"
        assert retrieved.appearance_preset_id == "preset_002"

    async def test_update_raises_on_missing(
        self, service: IdentityService
    ) -> None:
        identity = CompanionIdentity(
            identity_id="ghost",
            display_name="Ghost",
            appearance_preset_id="p",
            voice_config_id="v",
        )
        with pytest.raises(IdentityNotFoundError) as exc:
            await service.update(identity)
        assert exc.value.identity_id == "ghost"

    async def test_delete_removes_identity(
        self, service: IdentityService, sample: CompanionIdentity
    ) -> None:
        await service.create(sample)
        await service.delete("id-1")
        assert await service.get("id-1") is None

    async def test_delete_missing_is_noop(
        self, service: IdentityService
    ) -> None:
        await service.delete("nonexistent")

    async def test_list_all_empty_when_empty(
        self, service: IdentityService
    ) -> None:
        assert await service.list_all() == []

    async def test_list_all_returns_all(
        self, service: IdentityService, sample: CompanionIdentity
    ) -> None:
        await service.create(sample)
        others = [
            CompanionIdentity(identity_id="a", display_name="A", appearance_preset_id="p", voice_config_id="v"),
            CompanionIdentity(identity_id="b", display_name="B", appearance_preset_id="p", voice_config_id="v"),
        ]
        for o in others:
            await service.create(o)
        result = await service.list_all()
        assert len(result) == 3
        assert {r.identity_id for r in result} == {"id-1", "a", "b"}

    async def test_injects_repository(
        self, repo: InMemoryIdentityRepository
    ) -> None:
        s = IdentityService(repo)
        assert s._repo is repo

    async def test_rejects_none_repository(self) -> None:
        with pytest.raises(TypeError):
            IdentityService(None)  # type: ignore[arg-type]
