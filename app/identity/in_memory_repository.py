from __future__ import annotations

from typing import Any

from app.identity.models import CompanionIdentity


class InMemoryIdentityRepository:
    """In-memory implementation of :class:`IdentityRepository`.

    Stores :class:`CompanionIdentity` objects in an internal dict keyed by
    ``identity_id``.  All stored objects are frozen dataclasses so they
    can never be mutated after insertion.
    """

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
