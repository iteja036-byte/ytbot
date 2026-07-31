from __future__ import annotations

import asyncio
import sqlite3
import threading

from app.identity.models import CompanionIdentity


class SqliteIdentityRepository:
    """SQLite-backed implementation of :class:`IdentityRepository`.

    Table ``identities`` is auto-created on first use.  Each public async
    method offloads synchronous sqlite3 work to a thread-pool via
    :func:`asyncio.to_thread`.
    """

    def __init__(self, db_path: str = "identities.db") -> None:
        self._db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    # -- internal helpers ---------------------------------------------------

    def _init_db(self) -> None:
        with self._lock:
            conn = sqlite3.connect(self._db_path)
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS identities (
                        identity_id          TEXT PRIMARY KEY,
                        display_name         TEXT NOT NULL,
                        appearance_preset_id TEXT NOT NULL,
                        voice_config_id      TEXT NOT NULL
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()

    # -- IdentityRepository protocol ----------------------------------------

    async def get(self, identity_id: str) -> CompanionIdentity | None:
        return await asyncio.to_thread(self._get_sync, identity_id)

    async def save(self, identity: CompanionIdentity) -> None:
        await asyncio.to_thread(self._save_sync, identity)

    async def delete(self, identity_id: str) -> None:
        await asyncio.to_thread(self._delete_sync, identity_id)

    async def list_all(self) -> list[CompanionIdentity]:
        return await asyncio.to_thread(self._list_all_sync)

    # -- synchronous operation helpers -------------------------------------

    def _get_sync(self, identity_id: str) -> CompanionIdentity | None:
        with self._lock:
            conn = sqlite3.connect(self._db_path)
            try:
                row = conn.execute(
                    "SELECT identity_id, display_name, appearance_preset_id, voice_config_id "
                    "FROM identities WHERE identity_id = ?",
                    (identity_id,),
                ).fetchone()
                if row is None:
                    return None
                return CompanionIdentity(*row)
            finally:
                conn.close()

    def _save_sync(self, identity: CompanionIdentity) -> None:
        with self._lock:
            conn = sqlite3.connect(self._db_path)
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO identities "
                    "(identity_id, display_name, appearance_preset_id, voice_config_id) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        identity.identity_id,
                        identity.display_name,
                        identity.appearance_preset_id,
                        identity.voice_config_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def _delete_sync(self, identity_id: str) -> None:
        with self._lock:
            conn = sqlite3.connect(self._db_path)
            try:
                conn.execute(
                    "DELETE FROM identities WHERE identity_id = ?",
                    (identity_id,),
                )
                conn.commit()
            finally:
                conn.close()

    def _list_all_sync(self) -> list[CompanionIdentity]:
        with self._lock:
            conn = sqlite3.connect(self._db_path)
            try:
                rows = conn.execute(
                    "SELECT identity_id, display_name, appearance_preset_id, voice_config_id "
                    "FROM identities"
                ).fetchall()
                return [CompanionIdentity(*row) for row in rows]
            finally:
                conn.close()
