from __future__ import annotations

from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.identity.models import CompanionIdentity
from app.identity.service import (
    IdentityAlreadyExistsError,
    IdentityNotFoundError,
    IdentityService,
)

# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class _CreateIdentityRequest(BaseModel):
    identity_id: str = Field(..., min_length=1)
    display_name: str = Field(..., min_length=1)
    appearance_preset_id: str = Field(..., min_length=1)
    voice_config_id: str = Field(..., min_length=1)


class _UpdateIdentityRequest(BaseModel):
    display_name: str = Field(..., min_length=1)
    appearance_preset_id: str = Field(..., min_length=1)
    voice_config_id: str = Field(..., min_length=1)


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


class IdentityAPI:
    """FastAPI application exposing :class:`IdentityService` over HTTP.

    Endpoints
    ---------
    ``POST   /api/identities``        — create identity (201)
    ``GET    /api/identities/{id}``    — get identity (200 | 404)
    ``PUT    /api/identities/{id}``    — update identity (200 | 404)
    ``DELETE /api/identities/{id}``    — delete identity (204)
    ``GET    /api/identities``         — list all identities (200)
    """

    def __init__(self, service: IdentityService) -> None:
        if service is None:
            raise TypeError("IdentityAPI requires an IdentityService")
        self._service = service
        self._app = self._build_app()

    @property
    def app(self) -> FastAPI:
        return self._app

    def _build_app(self) -> FastAPI:
        app = FastAPI(title="YTBot Identity API", version="0.1.0")

        app.add_middleware(
            CORSMiddleware,
            allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
            allow_methods=["*"],
            allow_headers=["*"],
        )

        # -- create ---------------------------------------------------------

        @app.post("/api/identities", status_code=201)
        async def create_identity(payload: _CreateIdentityRequest) -> CompanionIdentity:
            identity = CompanionIdentity(
                identity_id=payload.identity_id,
                display_name=payload.display_name,
                appearance_preset_id=payload.appearance_preset_id,
                voice_config_id=payload.voice_config_id,
            )
            try:
                return await self._service.create(identity)
            except IdentityAlreadyExistsError as exc:
                raise HTTPException(status_code=409, detail=str(exc))

        # -- get ------------------------------------------------------------

        @app.get("/api/identities/{identity_id}")
        async def get_identity(identity_id: str) -> CompanionIdentity:
            result = await self._service.get(identity_id)
            if result is None:
                raise HTTPException(status_code=404, detail=f"Identity not found: {identity_id}")
            return result

        # -- update ---------------------------------------------------------

        @app.put("/api/identities/{identity_id}")
        async def update_identity(
            identity_id: str, payload: _UpdateIdentityRequest
        ) -> CompanionIdentity:
            identity = CompanionIdentity(
                identity_id=identity_id,
                display_name=payload.display_name,
                appearance_preset_id=payload.appearance_preset_id,
                voice_config_id=payload.voice_config_id,
            )
            try:
                return await self._service.update(identity)
            except IdentityNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc))

        # -- delete ---------------------------------------------------------

        @app.delete("/api/identities/{identity_id}", status_code=204)
        async def delete_identity(identity_id: str) -> None:
            await self._service.delete(identity_id)

        # -- list -----------------------------------------------------------

        @app.get("/api/identities")
        async def list_identities() -> list[CompanionIdentity]:
            return await self._service.list_all()

        return app
