"""Health, scopes, settings and the internal shutdown call."""

from __future__ import annotations

from fastapi import APIRouter, Request

from accounting.api.common import (
    _connection,
)
from accounting.api.schemas import (
    SettingsUpdate,
)
from accounting.imports import (
    scopes,
)
from accounting.settings import get_settings, set_default_currency

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/scopes")
def list_scopes() -> list[dict[str, str]]:
    with _connection() as connection:
        return scopes(connection)


@router.get("/settings")
def read_settings() -> dict:
    with _connection() as connection:
        return get_settings(connection)


@router.patch("/settings")
def change_settings(request: SettingsUpdate) -> dict:
    with _connection() as connection:
        return set_default_currency(connection, request.default_currency)


@router.post("/_internal/shutdown")
def request_shutdown(http: Request) -> dict[str, str]:
    server = getattr(http.app.state, "uvicorn_server", None)
    if server is not None:
        server.should_exit = True
    return {"status": "shutting_down"}
