from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.identity.api import IdentityAPI
from app.identity.in_memory_repository import InMemoryIdentityRepository
from app.identity.service import IdentityService


@pytest.fixture
def api() -> IdentityAPI:
    repo = InMemoryIdentityRepository()
    service = IdentityService(repo)
    return IdentityAPI(service)


@pytest.fixture
def client(api: IdentityAPI) -> TestClient:
    return TestClient(api.app)


_VALID_BODY = {
    "identity_id": "id-1",
    "display_name": "Aethel",
    "appearance_preset_id": "preset_001",
    "voice_config_id": "voice_002",
}


class TestCreate:
    def test_returns_201_and_identity(self, client: TestClient) -> None:
        resp = client.post("/api/identities", json=_VALID_BODY)
        assert resp.status_code == 201
        body = resp.json()
        assert body["identity_id"] == "id-1"
        assert body["display_name"] == "Aethel"
        assert body["appearance_preset_id"] == "preset_001"
        assert body["voice_config_id"] == "voice_002"

    def test_duplicate_returns_409(self, client: TestClient) -> None:
        client.post("/api/identities", json=_VALID_BODY)
        resp = client.post("/api/identities", json=_VALID_BODY)
        assert resp.status_code == 409
        assert "already exists" in resp.json()["detail"].lower()

    def test_missing_field_returns_422(self, client: TestClient) -> None:
        resp = client.post("/api/identities", json={"identity_id": "x"})
        assert resp.status_code == 422

    def test_empty_string_returns_422(self, client: TestClient) -> None:
        resp = client.post(
            "/api/identities",
            json={**_VALID_BODY, "display_name": ""},
        )
        assert resp.status_code == 422


class TestGet:
    def test_returns_200_and_identity(self, client: TestClient) -> None:
        client.post("/api/identities", json=_VALID_BODY)
        resp = client.get("/api/identities/id-1")
        assert resp.status_code == 200
        body = resp.json()
        assert body["identity_id"] == "id-1"
        assert body["display_name"] == "Aethel"

    def test_missing_returns_404(self, client: TestClient) -> None:
        resp = client.get("/api/identities/nonexistent")
        assert resp.status_code == 404


class TestUpdate:
    def test_returns_200_and_updated(self, client: TestClient) -> None:
        client.post("/api/identities", json=_VALID_BODY)
        resp = client.put(
            "/api/identities/id-1",
            json={
                "display_name": "UpdatedAethel",
                "appearance_preset_id": "preset_002",
                "voice_config_id": "voice_003",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["display_name"] == "UpdatedAethel"
        assert body["appearance_preset_id"] == "preset_002"
        assert body["voice_config_id"] == "voice_003"

    def test_missing_returns_404(self, client: TestClient) -> None:
        resp = client.put(
            "/api/identities/ghost",
            json={
                "display_name": "N",
                "appearance_preset_id": "p",
                "voice_config_id": "v",
            },
        )
        assert resp.status_code == 404

    def test_empty_field_returns_422(self, client: TestClient) -> None:
        client.post("/api/identities", json=_VALID_BODY)
        resp = client.put(
            "/api/identities/id-1",
            json={
                "display_name": "",
                "appearance_preset_id": "p",
                "voice_config_id": "v",
            },
        )
        assert resp.status_code == 422


class TestDelete:
    def test_returns_204(self, client: TestClient) -> None:
        client.post("/api/identities", json=_VALID_BODY)
        resp = client.delete("/api/identities/id-1")
        assert resp.status_code == 204

    def test_missing_returns_204(self, client: TestClient) -> None:
        resp = client.delete("/api/identities/nonexistent")
        assert resp.status_code == 204

    def test_actually_removes(self, client: TestClient) -> None:
        client.post("/api/identities", json=_VALID_BODY)
        client.delete("/api/identities/id-1")
        resp = client.get("/api/identities/id-1")
        assert resp.status_code == 404


class TestList:
    def test_returns_empty_list(self, client: TestClient) -> None:
        resp = client.get("/api/identities")
        assert resp.status_code == 200
        assert resp.json() == []

    def test_returns_all_identities(self, client: TestClient) -> None:
        client.post("/api/identities", json=_VALID_BODY)
        client.post(
            "/api/identities",
            json={
                "identity_id": "id-2",
                "display_name": "Second",
                "appearance_preset_id": "p2",
                "voice_config_id": "v2",
            },
        )
        resp = client.get("/api/identities")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body) == 2
        assert {i["identity_id"] for i in body} == {"id-1", "id-2"}
