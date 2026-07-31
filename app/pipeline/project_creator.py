"""Modular project-creation wizard backend.

Accepts wizard intake payloads, persists to SQLite, and pushes a
:class:`Job` into the :class:`JobManager` queue for worker pickup.

Usage
-----
::

    jm = JobManager(pipeline)
    pc = ProjectCreator(jm, db_path="/data/projects.db")
    uvicorn.run(pc.app, host="0.0.0.0", port=8767)

Or mount the app as a sub-app::

    root.mount("/api", pc.app)
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.pipeline.job_manager import JobManager, JobPriority

_LOG = logging.getLogger("app.pipeline.project_creator")

# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------


class TargetPlatform(str, Enum):
    YOUTUBE = "youtube"
    TIKTOK = "tiktok"
    INSTAGRAM = "instagram"
    TWITTER = "twitter"
    VIMEO = "vimeo"


class WizardInputPayload(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=2000)
    title: str = Field(..., min_length=1, max_length=200)
    platform: TargetPlatform
    tags: list[str] = Field(default_factory=list, max_length=20)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProjectCreateResponse(BaseModel):
    success: bool
    project_id: str
    message: str


# ---------------------------------------------------------------------------
# Project Record
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ProjectRecord:
    id: str
    title: str
    prompt: str
    platform: str
    status: str
    created_at: str
    updated_at: str
    metadata: str  # JSON-encoded extra fields


# ---------------------------------------------------------------------------
# SQLite Project Store
# ---------------------------------------------------------------------------


class SqliteProjectStore:
    """Thread-safe SQLite persistence for project records."""

    def __init__(self, db_path: str = "projects.db") -> None:
        self._db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    # -- internal ----------------------------------------------------------

    def _init_db(self) -> None:
        with self._lock:
            conn = sqlite3.connect(self._db_path)
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS projects (
                        id          TEXT PRIMARY KEY,
                        title       TEXT NOT NULL,
                        prompt      TEXT NOT NULL,
                        platform    TEXT NOT NULL,
                        status      TEXT NOT NULL DEFAULT 'INITIALIZED',
                        created_at  TEXT NOT NULL,
                        updated_at  TEXT NOT NULL,
                        metadata    TEXT DEFAULT '{}'
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()

    # -- public CRUD -------------------------------------------------------

    def insert(self, project: ProjectRecord) -> None:
        with self._lock:
            conn = sqlite3.connect(self._db_path)
            try:
                conn.execute(
                    """
                    INSERT INTO projects
                        (id, title, prompt, platform, status, created_at, updated_at, metadata)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project.id,
                        project.title,
                        project.prompt,
                        project.platform,
                        project.status,
                        project.created_at,
                        project.updated_at,
                        project.metadata,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get(self, project_id: str) -> ProjectRecord | None:
        with self._lock:
            conn = sqlite3.connect(self._db_path)
            try:
                row = conn.execute(
                    "SELECT id, title, prompt, platform, status, created_at, updated_at, metadata "
                    "FROM projects WHERE id = ?",
                    (project_id,),
                ).fetchone()
                if row is None:
                    return None
                return ProjectRecord(*row)
            finally:
                conn.close()

    def update_status(self, project_id: str, status: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = sqlite3.connect(self._db_path)
            try:
                conn.execute(
                    "UPDATE projects SET status = ?, updated_at = ? WHERE id = ?",
                    (status, now, project_id),
                )
                conn.commit()
            finally:
                conn.close()


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ProjectCreatorConfig:
    host: str = "0.0.0.0"
    port: int = 8767
    max_queue_size: int = 1000


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------


class ProjectCreator:
    """FastAPI application that exposes the project creation endpoint.

    Endpoints
    ---------
    ``POST /api/projects/create``
        Accepts a :class:`WizardInputPayload``, persists a project record
        to SQLite, creates and enqueues a :class:`Job`, and returns the
        project id.

    Error handling
    --------------
    * Queue at capacity → 503
    * Validation failure → 400 (automatic, via Pydantic)
    * DB error → 500
    * Job creation error → 500 (project record is kept; no rollback)
    """

    def __init__(
        self,
        job_manager: JobManager,
        *,
        config: ProjectCreatorConfig | None = None,
        db_path: str = "projects.db",
    ) -> None:
        if job_manager is None:
            raise TypeError("ProjectCreator requires a JobManager instance")

        self._job_manager = job_manager
        self._config = config or ProjectCreatorConfig()
        self._db = SqliteProjectStore(db_path)
        self._app = self._build_app()

    # -- public ------------------------------------------------------------

    @property
    def app(self) -> FastAPI:
        return self._app

    @property
    def db(self) -> SqliteProjectStore:
        return self._db

    @property
    def config(self) -> ProjectCreatorConfig:
        return self._config

    async def run(self, *, host: str | None = None, port: int | None = None) -> None:
        """Start uvicorn and block until cancelled."""
        config = uvicorn.Config(
            self._app,
            host=host or self._config.host,
            port=port or self._config.port,
            log_level="info",
        )
        server = uvicorn.Server(config)
        await server.serve()

    # -- FastAPI application -----------------------------------------------

    def _build_app(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(app: FastAPI):
            _LOG.info("project_creator.started db_path=%s", self._db._db_path)
            yield
            _LOG.info("project_creator.stopped")

        app = FastAPI(title="YTBot Project Creator", version="0.1.0", lifespan=lifespan)

        @app.post("/api/projects/create", response_model=ProjectCreateResponse)
        async def create_project(payload: WizardInputPayload) -> dict[str, Any]:
            # 1. Check queue capacity before doing any work.
            queue_size = self._job_manager.queue.size()
            if queue_size >= self._config.max_queue_size:
                _LOG.warning(
                    "project_creator.queue_full size=%d max=%d",
                    queue_size,
                    self._config.max_queue_size,
                )
                raise HTTPException(
                    status_code=503,
                    detail={
                        "success": False,
                        "project_id": "",
                        "message": (
                            f"Queue is full ({queue_size}/{self._config.max_queue_size}). "
                            "Try again later."
                        ),
                    },
                )

            project_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc).isoformat()

            record = ProjectRecord(
                id=project_id,
                title=payload.title,
                prompt=payload.prompt,
                platform=payload.platform.value,
                status="INITIALIZED",
                created_at=now,
                updated_at=now,
                metadata=json.dumps(
                    {
                        "tags": payload.tags,
                        **payload.metadata,
                    },
                    separators=(",", ":"),
                    ensure_ascii=False,
                ),
            )

            # 2. Persist to SQLite.
            try:
                self._db.insert(record)
            except Exception as exc:
                _LOG.exception("project_creator.db_insert_failed id=%s", project_id)
                raise HTTPException(
                    status_code=500,
                    detail={
                        "success": False,
                        "project_id": project_id,
                        "message": f"Database error: {exc}",
                    },
                )

            # 3. Create and enqueue a job in the Job System.
            try:
                job = self._job_manager.create_job(
                    prompt=payload.prompt,
                    priority=JobPriority.NORMAL,
                    metadata={
                        "project_id": project_id,
                        "title": payload.title,
                        "platform": payload.platform.value,
                        "source": "project_creator",
                    },
                )
                self._job_manager.enqueue_job(job.id)
            except Exception as exc:
                _LOG.exception(
                    "project_creator.job_creation_failed project_id=%s",
                    project_id,
                )
                raise HTTPException(
                    status_code=500,
                    detail={
                        "success": False,
                        "project_id": project_id,
                        "message": f"Job creation failed: {exc}",
                    },
                )

            _LOG.info(
                "project_creator.created id=%s title=%s platform=%s job_id=%s",
                project_id,
                payload.title,
                payload.platform.value,
                job.id,
            )

            return {
                "success": True,
                "project_id": project_id,
                "message": f"Project {project_id} initialized and queued.",
            }

        return app
