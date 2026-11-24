"""Where data lives, the local token check, connections and error mapping shared by the routers."""

from __future__ import annotations

import hmac
import os
from contextlib import contextmanager
from pathlib import Path

from fastapi import Header, HTTPException, Query

from accounting import ai_check
from accounting.categories import (
    CategoryError,
)
from accounting.db import connect
from accounting.duplicates import DuplicateError
from accounting.imports import (
    NOT_FOUND,
    ImportErrorDetail,
)
from accounting.register import RegisterQuery
from accounting.tax import (
    TaxCategoryError,
)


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


def log_directory(db_path: Path) -> Path:
    """Where the backend's structured log goes (see accounting.observability)."""
    if value := os.environ.get("ACCOUNTING_LOG_DIR"):
        return Path(value).expanduser().resolve()
    return db_path.parent / "logs"


def evidence_directory(db_path: Path) -> Path:
    """Where verified copies of imported originals are kept: an app-owned folder beside the database."""
    if value := os.environ.get("ACCOUNTING_EVIDENCE_DIR"):
        return Path(value).expanduser().resolve()
    return db_path.parent / "evidence"


def require_local_token(authorization: str | None = Header(default=None)) -> None:
    expected = os.environ.get("ACCOUNTING_API_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="Local service authorization is not configured")
    supplied = authorization.removeprefix("Bearer ") if authorization else ""
    if not authorization or not authorization.startswith("Bearer ") or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Unauthorized")


def _http_error(exc: ImportErrorDetail, status_code: int) -> HTTPException:
    """Unknown scopes and IDs from other scopes always map to the same 404 body."""
    if str(exc) == NOT_FOUND:
        return HTTPException(status_code=404, detail=NOT_FOUND)
    return HTTPException(status_code=status_code, detail=str(exc))


@contextmanager
def _connection():
    connection = connect(database_path())
    try:
        yield connection
    finally:
        connection.close()


def register_query(
    search: str | None = Query(default=None, max_length=200),
    category: str | None = Query(default=None, max_length=100),
    account: str | None = Query(default=None, max_length=100),
    date_from: str | None = Query(default=None, max_length=10),
    date_to: str | None = Query(default=None, max_length=10),
    direction: str | None = Query(default=None, max_length=3),
    amount_min: int | None = Query(default=None),
    amount_max: int | None = Query(default=None),
    sort: str = Query(default="date", max_length=20),
    dir: str = Query(default="desc", max_length=4),
    flagged: bool = Query(default=False),
    use: str | None = Query(default=None, max_length=10),
    removed: bool = Query(default=False),
) -> RegisterQuery:
    return RegisterQuery(search, category, account, date_from, date_to, direction, amount_min, amount_max, sort, dir, flagged, use, removed)


def _duplicate_call(call, scope_id: str, *args) -> dict:
    try:
        with _connection() as connection:
            return call(connection, scope_id, *args)
    except DuplicateError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


def _ai_call(call, *args) -> dict:
    try:
        with _connection() as connection:
            return call(connection, *args)
    except ai_check.AiError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc




def _category_error(exc: CategoryError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


def _tax_error(exc: TaxCategoryError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))
