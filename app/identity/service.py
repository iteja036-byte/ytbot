from __future__ import annotations

from typing import Any

from app.identity.models import CompanionIdentity
from app.identity.repository import IdentityRepository

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class IdentityError(Exception):
    """Base class for all IdentityService-level errors."""


class IdentityNotFoundError(IdentityError, KeyError):
    """The requested identity_id does not exist."""

    def __init__(self, identity_id: str) -> None:
        super().__init__(f"Identity not found: {identity_id}")
        self.identity_id = identity_id


class IdentityAlreadyExistsError(IdentityError, ValueError):
    """An identity with the given identity_id already exists."""

    def __init__(self, identity_id: str) -> None:
        super().__init__(f"Identity already exists: {identity_id}")
        self.identity_id = identity_id


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class IdentityService:
    """Coordinates the :class:`IdentityRepository` for CRUD operations.

    Injected repository is used for all persistence; the service adds
    validation guards on top:
        * ``create`` rejects a duplicate ``identity_id``.
        * ``update`` rejects a missing ``identity_id``.
    """

    def __init__(self, repository: IdentityRepository) -> None:
        if repository is None:
            raise TypeError("IdentityService requires an IdentityRepository")
        self._repo = repository

    async def create(self, identity: CompanionIdentity) -> CompanionIdentity:
        existing = await self._repo.get(identity.identity_id)
        if existing is not None:
            raise IdentityAlreadyExistsError(identity.identity_id)
        await self._repo.save(identity)
        return identity

    async def get(self, identity_id: str) -> CompanionIdentity | None:
        return await self._repo.get(identity_id)

    async def update(self, identity: CompanionIdentity) -> CompanionIdentity:
        existing = await self._repo.get(identity.identity_id)
        if existing is None:
            raise IdentityNotFoundError(identity.identity_id)
        await self._repo.save(identity)
        return identity

    async def delete(self, identity_id: str) -> None:
        await self._repo.delete(identity_id)

    async def list_all(self) -> list[CompanionIdentity]:
        return await self._repo.list_all()
