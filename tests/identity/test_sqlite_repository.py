from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from app.identity.in_memory_repository import InMemoryIdentityRepository
from app.identity.models import CompanionIdentity
from app.identity.repository import IdentityRepository
from app.identity.sqlite_repository import SqliteIdentityRepository


@pytest.fixture
def db_path() -> str:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    yield path
    Path(path).unlink(missing_ok=True)


@pytest.fixture
def repo(db_path: str) -> SqliteIdentityRepository:
    return SqliteIdentityRepository(db_path=db_path)


@pytest.fixture
def sample() -> CompanionIdentity:
    return CompanionIdentity(
        identity_id="id-1",
        display_name="Aethel",
        appearance_preset_id="preset_001",
        voice_config_id="voice_002",
    )


@pytest.mark.asyncio
class TestSqliteIdentityRepository:
    async def test_save_and_get(self, repo: SqliteIdentityRepository, sample: CompanionIdentity) -> None:
        await repo.save(sample)
        retrieved = await repo.get("id-1")
        assert retrieved is not None
        assert retrieved.identity_id == "id-1"
        assert retrieved.display_name == "Aethel"
        assert retrieved.appearance_preset_id == "preset_001"
        assert retrieved.voice_config_id == "voice_002"

    async def test_get_nonexistent_returns_none(self, repo: SqliteIdentityRepository) -> None:
        result = await repo.get("nonexistent")
        assert result is None

    async def test_save_overwrites_existing(self, repo: SqliteIdentityRepository) -> None:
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

    async def test_delete_removes_identity(self, repo: SqliteIdentityRepository, sample: CompanionIdentity) -> None:
        await repo.save(sample)
        await repo.delete("id-1")
        assert await repo.get("id-1") is None

    async def test_delete_nonexistent_is_noop(self, repo: SqliteIdentityRepository) -> None:
        await repo.delete("nonexistent")

    async def test_list_all_empty(self, repo: SqliteIdentityRepository) -> None:
        assert await repo.list_all() == []

    async def test_list_all_returns_all_saved(self, repo: SqliteIdentityRepository) -> None:
        ids = ["a", "b", "c"]
        for i in ids:
            await repo.save(CompanionIdentity(
                identity_id=i, display_name=f"D{i}",
                appearance_preset_id="p", voice_config_id="v",
            ))
        result = await repo.list_all()
        assert len(result) == 3
        assert {r.identity_id for r in result} == set(ids)

    async def test_satisfies_protocol(self, repo: SqliteIdentityRepository) -> None:
        assert isinstance(repo, IdentityRepository)

    async def test_table_auto_created(self, db_path: str) -> None:
        _ = SqliteIdentityRepository(db_path=db_path)
        import sqlite3
        conn = sqlite3.connect(db_path)
        try:
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='identities'"
            ).fetchall()
            assert len(tables) == 1
            assert tables[0][0] == "identities"
        finally:
            conn.close()

    async def test_persistence_across_instances(self, db_path: str) -> None:
        repo1 = SqliteIdentityRepository(db_path=db_path)
        identity = CompanionIdentity(
            identity_id="persist-1", display_name="Persist",
            appearance_preset_id="p", voice_config_id="v",
        )
        await repo1.save(identity)
        repo2 = SqliteIdentityRepository(db_path=db_path)
        retrieved = await repo2.get("persist-1")
        assert retrieved is not None
        assert retrieved.display_name == "Persist"

    async def test_returns_fresh_object_not_cached(self, repo: SqliteIdentityRepository, sample: CompanionIdentity) -> None:
        await repo.save(sample)
        first = await repo.get("id-1")
        second = await repo.get("id-1")
        assert first is not None
        assert second is not None
        assert first is not second
