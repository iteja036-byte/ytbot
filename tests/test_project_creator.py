from __future__ import annotations

import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.agents.planner import Planner
from app.pipeline.job_manager import JobManager, JobStatus
from app.pipeline.pipeline import Pipeline, PipelineConfig, build_default_stages
from app.pipeline.project_creator import (
    ProjectCreator,
    ProjectCreatorConfig,
    ProjectRecord,
    SqliteProjectStore,
    TargetPlatform,
    WizardInputPayload,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def pipeline() -> Pipeline:
    planner = Planner()
    stages = build_default_stages(planner=planner)
    config = PipelineConfig()
    return Pipeline(stages, config=config)


@pytest.fixture
def job_manager(pipeline: Pipeline) -> JobManager:
    return JobManager(pipeline)


@pytest.fixture
def db_path() -> str:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    yield path
    Path(path).unlink(missing_ok=True)


@pytest.fixture
def project_creator(job_manager: JobManager, db_path: str) -> ProjectCreator:
    config = ProjectCreatorConfig(max_queue_size=10)
    return ProjectCreator(job_manager, config=config, db_path=db_path)


@pytest.fixture
def client(project_creator: ProjectCreator) -> TestClient:
    return TestClient(project_creator.app)


_VALID_PAYLOAD = {
    "prompt": "Create an educational video about quantum computing",
    "title": "Quantum Computing Explained",
    "platform": "youtube",
    "tags": ["education", "science"],
}

# ---------------------------------------------------------------------------
# Pydantic schema tests
# ---------------------------------------------------------------------------


class TestWizardInputPayload:
    def test_valid_payload(self) -> None:
        p = WizardInputPayload(
            prompt="Create a video about AI",
            title="AI Revolution",
            platform=TargetPlatform.YOUTUBE,
        )
        assert p.prompt == "Create a video about AI"
        assert p.title == "AI Revolution"
        assert p.platform == TargetPlatform.YOUTUBE

    def test_empty_prompt_rejected(self) -> None:
        with pytest.raises(Exception):
            WizardInputPayload(prompt="", title="Title", platform=TargetPlatform.YOUTUBE)

    def test_too_long_prompt_rejected(self) -> None:
        with pytest.raises(Exception):
            WizardInputPayload(
                prompt="x" * 2001, title="Title", platform=TargetPlatform.YOUTUBE
            )

    def test_empty_title_rejected(self) -> None:
        with pytest.raises(Exception):
            WizardInputPayload(prompt="Prompt", title="", platform=TargetPlatform.YOUTUBE)

    def test_default_tags_empty(self) -> None:
        p = WizardInputPayload(prompt="A", title="B", platform=TargetPlatform.TIKTOK)
        assert p.tags == []

    def test_too_many_tags_rejected(self) -> None:
        tags = [f"tag{i}" for i in range(21)]
        with pytest.raises(Exception):
            WizardInputPayload(
                prompt="A", title="B", platform=TargetPlatform.YOUTUBE, tags=tags
            )

    def test_accepts_all_platforms(self) -> None:
        for platform in TargetPlatform:
            p = WizardInputPayload(prompt="A", title="B", platform=platform)
            assert p.platform == platform


# ---------------------------------------------------------------------------
# SQLite store tests
# ---------------------------------------------------------------------------


class TestSqliteProjectStore:
    def test_insert_and_retrieve(self, db_path: str) -> None:
        store = SqliteProjectStore(db_path)
        record = ProjectRecord(
            id="test-1",
            title="Test",
            prompt="Test prompt",
            platform="youtube",
            status="INITIALIZED",
            created_at="2026-01-01T00:00:00",
            updated_at="2026-01-01T00:00:00",
            metadata="{}",
        )
        store.insert(record)
        retrieved = store.get("test-1")
        assert retrieved is not None
        assert retrieved.id == "test-1"
        assert retrieved.title == "Test"
        assert retrieved.status == "INITIALIZED"

    def test_get_nonexistent_returns_none(self, db_path: str) -> None:
        store = SqliteProjectStore(db_path)
        assert store.get("nonexistent") is None

    def test_insert_duplicate_id_raises(self, db_path: str) -> None:
        store = SqliteProjectStore(db_path)
        record = ProjectRecord(
            id="dup", title="T", prompt="P", platform="youtube",
            status="I", created_at="now", updated_at="now", metadata="{}",
        )
        store.insert(record)
        with pytest.raises(Exception):
            store.insert(record)

    def test_update_status(self, db_path: str) -> None:
        store = SqliteProjectStore(db_path)
        record = ProjectRecord(
            id="u1", title="Upd", prompt="P", platform="youtube",
            status="INITIALIZED", created_at="now", updated_at="now", metadata="{}",
        )
        store.insert(record)
        store.update_status("u1", "PROCESSING")
        retrieved = store.get("u1")
        assert retrieved is not None
        assert retrieved.status == "PROCESSING"

    def test_get_returns_record_with_correct_fields(self, db_path: str) -> None:
        store = SqliteProjectStore(db_path)
        meta = json.dumps({"tags": ["a"]}, separators=(",", ":"))
        record = ProjectRecord(
            id="f1", title="Full", prompt="P", platform="tiktok",
            status="INITIALIZED", created_at="t1", updated_at="t2",
            metadata=meta,
        )
        store.insert(record)
        r = store.get("f1")
        assert r is not None
        assert r.title == "Full"
        assert r.platform == "tiktok"
        assert r.metadata == meta


# ---------------------------------------------------------------------------
# Endpoint tests
# ---------------------------------------------------------------------------


class TestProjectCreatorEndpoint:
    def test_successful_creation(self, client: TestClient, project_creator: ProjectCreator) -> None:
        resp = client.post("/api/projects/create", json=_VALID_PAYLOAD)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["success"] is True
        assert len(body["project_id"]) == 36

        # Verify persisted in SQLite
        record = project_creator.db.get(body["project_id"])
        assert record is not None
        assert record.title == "Quantum Computing Explained"
        assert record.prompt == "Create an educational video about quantum computing"
        assert record.platform == "youtube"
        assert record.status == "INITIALIZED"

        # Verify job was created and enqueued
        jobs = project_creator._job_manager.list_jobs()
        assert len(jobs) == 1
        assert jobs[0].status == JobStatus.QUEUED
        assert jobs[0].metadata.get("project_id") == body["project_id"]
        assert jobs[0].metadata.get("platform") == "youtube"

    def test_rejects_empty_prompt(self, client: TestClient) -> None:
        payload = {**_VALID_PAYLOAD, "prompt": ""}
        resp = client.post("/api/projects/create", json=payload)
        assert resp.status_code == 422

    def test_rejects_missing_title(self, client: TestClient) -> None:
        payload = {**_VALID_PAYLOAD, "title": ""}
        resp = client.post("/api/projects/create", json=payload)
        assert resp.status_code == 422

    def test_rejects_invalid_platform(self, client: TestClient) -> None:
        payload = {**_VALID_PAYLOAD, "platform": "myspace"}
        resp = client.post("/api/projects/create", json=payload)
        assert resp.status_code == 422

    def test_rejects_too_many_tags(self, client: TestClient) -> None:
        payload = {**_VALID_PAYLOAD, "tags": [f"tag{i}" for i in range(21)]}
        resp = client.post("/api/projects/create", json=payload)
        assert resp.status_code == 422

    def test_queue_full_returns_503(self, job_manager: JobManager, db_path: str) -> None:
        config = ProjectCreatorConfig(max_queue_size=3)
        for i in range(3):
            j = job_manager.create_job(f"filler {i}")
            job_manager.enqueue_job(j.id)
        creator = ProjectCreator(job_manager, config=config, db_path=db_path)
        c = TestClient(creator.app)
        resp = c.post("/api/projects/create", json=_VALID_PAYLOAD)
        assert resp.status_code == 503
        body = resp.json()
        assert body["detail"]["success"] is False
        assert "full" in body["detail"]["message"].lower()

    def test_queue_at_capacity_allows_one_more(self, job_manager: JobManager, db_path: str) -> None:
        config = ProjectCreatorConfig(max_queue_size=5)
        for i in range(4):
            j = job_manager.create_job(f"filler {i}")
            job_manager.enqueue_job(j.id)
        creator = ProjectCreator(job_manager, config=config, db_path=db_path)
        c = TestClient(creator.app)
        resp = c.post("/api/projects/create", json=_VALID_PAYLOAD)
        assert resp.status_code == 200

    def test_mirrors_tags_in_metadata(self, client: TestClient, project_creator: ProjectCreator) -> None:
        payload = {**_VALID_PAYLOAD, "tags": ["ai", "ml", "deep-learning"]}
        resp = client.post("/api/projects/create", json=payload)
        assert resp.status_code == 200
        record = project_creator.db.get(resp.json()["project_id"])
        assert record is not None
        meta = json.loads(record.metadata)
        assert meta["tags"] == ["ai", "ml", "deep-learning"]

    def test_custom_metadata_forwarded(self, client: TestClient, project_creator: ProjectCreator) -> None:
        payload = {
            **_VALID_PAYLOAD,
            "metadata": {"source": "web-ui", "user_id": "u-42"},
        }
        resp = client.post("/api/projects/create", json=payload)
        assert resp.status_code == 200
        record = project_creator.db.get(resp.json()["project_id"])
        assert record is not None
        meta = json.loads(record.metadata)
        assert meta["user_id"] == "u-42"

    def test_creates_unique_project_ids(self, client: TestClient) -> None:
        ids: set[str] = set()
        for _ in range(5):
            resp = client.post("/api/projects/create", json=_VALID_PAYLOAD)
            assert resp.status_code == 200
            ids.add(resp.json()["project_id"])
        assert len(ids) == 5

    def test_accepts_all_platform_values(self, client: TestClient) -> None:
        for platform in ("youtube", "tiktok", "instagram", "twitter", "vimeo"):
            payload = {**_VALID_PAYLOAD, "platform": platform}
            resp = client.post("/api/projects/create", json=payload)
            assert resp.status_code == 200, f"failed for platform={platform}"


# ---------------------------------------------------------------------------
# Error path tests
# ---------------------------------------------------------------------------


class TestErrorPaths:
    def test_db_insert_failure_returns_500(self, job_manager: JobManager, db_path: str) -> None:
        creator = ProjectCreator(job_manager, db_path=db_path)
        creator._db = _BrokenStore()
        client = TestClient(creator.app)
        resp = client.post("/api/projects/create", json=_VALID_PAYLOAD)
        assert resp.status_code == 500
        body = resp.json()
        assert body["detail"]["success"] is False

    def test_job_enqueue_failure_retains_project(self, job_manager: JobManager, db_path: str) -> None:
        creator = ProjectCreator(job_manager, db_path=db_path)
        with patch.object(creator._job_manager, "enqueue_job", side_effect=RuntimeError("mock enqueue failure")):
            client = TestClient(creator.app)
            resp = client.post("/api/projects/create", json=_VALID_PAYLOAD)
            assert resp.status_code == 500
            project_id = resp.json()["detail"]["project_id"]
            assert len(project_id) == 36
            # Project must survive in the DB even though enqueue failed.
            record = creator.db.get(project_id)
            assert record is not None
            assert record.status == "INITIALIZED"
            # The project was persisted, but no job was created for it in the store.
            with pytest.raises(Exception):
                creator._job_manager.get_job(project_id)

    def test_job_creation_failure_returns_500(self, job_manager: JobManager, db_path: str) -> None:
        creator = ProjectCreator(job_manager, db_path=db_path)
        with patch.object(creator._job_manager, "create_job", side_effect=RuntimeError("mock create failure")):
            client = TestClient(creator.app)
            resp = client.post("/api/projects/create", json=_VALID_PAYLOAD)
            assert resp.status_code == 500


class _BrokenStore:
    """Simulates a DB that fails on every operation."""

    def insert(self, project: ProjectRecord) -> None:
        raise RuntimeError("mock DB failure")

    def get(self, project_id: str) -> None:
        return None
