"""Local FastAPI service for safe document discovery and import history."""

from __future__ import annotations

import hmac
import os
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from accounting.db import connect, migrate
from accounting.imports import (
    ImportErrorDetail,
    batch_detail,
    get_scoped_record,
    import_history,
    list_batch_documents,
    list_batch_records,
    list_overlap_candidates,
    process_batch,
    recover_interrupted_batches,
    scan_folder,
    scopes,
)
from accounting.runtime import acquire_instance_lock


def database_path() -> Path:
    if value := os.environ.get("ACCOUNTING_DB_PATH"):
        path = Path(value).expanduser().resolve()
    elif value := os.environ.get("ACCOUNTING_APP_DATA_DIR"):
        directory = Path(value).expanduser().resolve()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "accounting.sqlite3"
    else:
        path = Path("accounting.sqlite3").resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def backup_directory(db_path: Path) -> Path:
    """Where pre-migration backups go: outside the app-data folder when the platform allows it."""
    if value := os.environ.get("ACCOUNTING_BACKUP_DIR"):
        return Path(value).expanduser().resolve()
    if local_app_data := os.environ.get("LOCALAPPDATA"):
        return Path(local_app_data) / "Accounting Intelligence Backups" / "pre-migration"
    return db_path.parent / "backups"


def require_local_token(authorization: str | None = Header(default=None)) -> None:
    expected = os.environ.get("ACCOUNTING_API_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="Local service authorization is not configured")
    supplied = authorization.removeprefix("Bearer ") if authorization else ""
    if not authorization or not authorization.startswith("Bearer ") or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Unauthorized")


@asynccontextmanager
async def lifespan(_: FastAPI):
    db_path = database_path()
    instance_lock = acquire_instance_lock(db_path.with_name("backend.instance.lock"))
    connection = connect(db_path)
    try:
        migrate(connection, backup_dir=backup_directory(db_path))
        recover_interrupted_batches(connection)
    finally:
        connection.close()
    try:
        yield
    finally:
        instance_lock.close()


app = FastAPI(
    title="Accounting Intelligence", version="0.3.0", lifespan=lifespan,
    dependencies=[Depends(require_local_token)], docs_url=None, redoc_url=None, openapi_url=None,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://tauri.localhost", "https://tauri.localhost"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
)


class ScanRequest(BaseModel):
    selected_folder: str = Field(min_length=1, max_length=32767)
    scope_id: str = Field(min_length=1, max_length=100)


@contextmanager
def _connection():
    connection = connect(database_path())
    try:
        yield connection
    finally:
        connection.close()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/scopes")
def list_scopes() -> list[dict[str, str]]:
    with _connection() as connection:
        return scopes(connection)


@app.get("/imports")
def list_imports() -> list[dict]:
    with _connection() as connection:
        return import_history(connection)


@app.get("/imports/{batch_id}")
def get_import(batch_id: str) -> dict:
    try:
        with _connection() as connection:
            return batch_detail(connection, batch_id)
    except ImportErrorDetail as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/scopes/{scope_id}/imports/{batch_id}/documents")
def get_batch_documents(scope_id: str, batch_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_batch_documents(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/scopes/{scope_id}/imports/{batch_id}/records")
def get_batch_records(
    scope_id: str,
    batch_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    review_status: str = Query(default="all", pattern="^(all|needs_review|clear)$"),
    review_reason: str | None = Query(default=None, min_length=1, max_length=100),
) -> dict:
    try:
        with _connection() as connection:
            return list_batch_records(connection, scope_id, batch_id, page, page_size, review_status, review_reason)
    except ImportErrorDetail as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/scopes/{scope_id}/imports/records/{record_id}")
def get_record_evidence(scope_id: str, record_id: str) -> dict:
    try:
        with _connection() as connection:
            return get_scoped_record(connection, scope_id, record_id)
    except ImportErrorDetail as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/scopes/{scope_id}/imports/{batch_id}/overlaps")
def get_batch_overlaps(scope_id: str, batch_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_overlap_candidates(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/imports/scan")
def scan_import(request: ScanRequest) -> dict:
    try:
        with _connection() as connection:
            return scan_folder(connection, request.selected_folder, request.scope_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Selected folder was not found") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Selected folder cannot be read") from exc
    except ImportErrorDetail as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/imports/{batch_id}/process")
def process_import(batch_id: str) -> dict:
    try:
        with _connection() as connection:
            return process_batch(connection, batch_id)
    except ImportErrorDetail as exc:
        status = 404 if "not found" in str(exc).lower() else 409
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@app.post("/_internal/shutdown")
def request_shutdown() -> dict[str, str]:
    server = getattr(app.state, "uvicorn_server", None)
    if server is not None:
        server.should_exit = True
    return {"status": "shutting_down"}

