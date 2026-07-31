"""SQLite-backed :class:`JobStore`.

The store serialises every :class:`Job` to JSON and writes it into a
single ``jobs`` table.  A denormalised ``status`` column allows
status-based listing without deserialising every row.

Thread safety
-------------
The store guards all SQLite access with a :class:`threading.RLock` so it
is safe to share across threads within a single process.  WAL journal
mode is enabled at connection time so concurrent readers do not block.

Persistence guarantees
----------------------
Every mutating operation calls :meth:`sqlite3.Connection.commit`
synchronously.  On a crash, committed data survives; data that was in
the middle of a ``save()`` call does not.

Limitations (Phase 1)
---------------------
* The ``pipeline_context`` field of a :class:`Job` is stored as a plain
  ``dict``.  When a job is reloaded, ``pipeline_context`` will be a
  ``dict`` (or ``None``), not a ``PipelineContext`` instance.
  This is acceptable because ``JobManager`` only reads the context for
  reporting and never mutates it.
* No schema migration support.  The schema is created with
  ``CREATE TABLE IF NOT EXISTS`` and is expected to be stable.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any

from app.pipeline.job_manager import (
    Job,
    JobNotFoundError,
    JobPriority,
    JobProgress,
    JobStatus,
    JobStore,
)


class SqliteJobStore:
    """SQLite-backed :class:`JobStore` implementation.

    Parameters
    ----------
    path
        Filesystem path for the SQLite database.  Use ``":memory:"``
        for a disposable in-memory database (useful in tests).
    busy_timeout
        Milliseconds SQLite should wait before raising
        ``database is locked``.  Defaults to 5000 ms.
    """

    __slots__ = ("_path", "_lock", "_conn")

    def __init__(
        self,
        path: str = ":memory:",
        *,
        busy_timeout: int = 5000,
    ) -> None:
        if not path:
            raise ValueError("SqliteJobStore path must be a non-empty string")

        self._path = path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(f"PRAGMA busy_timeout={busy_timeout}")
        self._init_schema()

    # ---- Schema ----------------------------------------------------------

    def _init_schema(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
                id      TEXT PRIMARY KEY,
                data    TEXT NOT NULL,
                status  TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_jobs_status
                ON jobs(status);
        """)

    # ---- JobStore protocol -----------------------------------------------

    def save(self, job: Job) -> None:
        data = _job_to_json(job)
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO jobs (id, data, status) VALUES (?, ?, ?)",
                (job.id, data, job.status.value),
            )
            self._conn.commit()

    def get(self, job_id: str) -> Job:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM jobs WHERE id = ?", (job_id,),
            ).fetchone()
        if row is None:
            raise JobNotFoundError(job_id)
        return _job_from_json(row["data"])

    def try_get(self, job_id: str) -> Job | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM jobs WHERE id = ?", (job_id,),
            ).fetchone()
        if row is None:
            return None
        return _job_from_json(row["data"])

    def list(
        self,
        *,
        status: JobStatus | None = None,
        limit: int | None = None,
    ) -> list[Job]:
        query = "SELECT data FROM jobs"
        params: list[Any] = []
        if status is not None:
            query += " WHERE status = ?"
            params.append(status.value)
        query += " ORDER BY rowid DESC"
        if limit is not None:
            if limit < 0:
                raise ValueError("limit must be >= 0")
            query += " LIMIT ?"
            params.append(limit)
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_job_from_json(r["data"]) for r in rows]

    def delete(self, job_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM jobs WHERE id = ?", (job_id,),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __repr__(self) -> str:
        return f"SqliteJobStore(path={self._path!r})"


# ---------------------------------------------------------------------------
# Serialisation helpers
# ---------------------------------------------------------------------------


def _job_to_json(job: Job) -> str:
    """Serialize a ``Job`` to a JSON-safe string."""
    data = job.to_dict()
    return json.dumps(data, ensure_ascii=False, default=_json_fallback)


def _json_fallback(obj: Any) -> str:
    """Last-resort serialiser for non-JSON-safe types."""
    return f"<{type(obj).__name__}>"


def _job_from_json(raw: str) -> Job:
    """Deserialize a ``Job`` from the JSON string produced by
    :func:`_job_to_json`.
    """
    data: dict[str, Any] = json.loads(raw)

    progress_data = data.get("progress") or {}
    progress = JobProgress(
        current_stage=progress_data.get("current_stage"),
        completed_stages=tuple(
            progress_data.get("completed_stages") or [],
        ),
        total_stages=progress_data.get("total_stages"),
    )

    pipeline_context: Any = data.get("pipeline_context")

    return Job(
        id=str(data["id"]),
        prompt=str(data.get("prompt", "")),
        priority=JobPriority(int(data.get("priority", 1))),
        status=JobStatus(str(data.get("status", "created"))),
        created_at=str(data.get("created_at", "")),
        updated_at=str(data.get("updated_at", "")),
        queued_at=_maybe_str(data.get("queued_at")),
        started_at=_maybe_str(data.get("started_at")),
        paused_at=_maybe_str(data.get("paused_at")),
        finished_at=_maybe_str(data.get("finished_at")),
        progress=progress,
        current_stage=_maybe_str(data.get("current_stage")),
        retry_count=int(data.get("retry_count", 0)),
        max_retries=int(data.get("max_retries", 0)),
        last_error=_maybe_str(data.get("last_error")),
        errors=list(data.get("errors") or []),
        warnings=list(data.get("warnings") or []),
        pipeline_context=pipeline_context,
        metadata=dict(data.get("metadata") or {}),
    )


def _maybe_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)
