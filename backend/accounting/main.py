"""The local FastAPI service: startup, request logging and CORS; the endpoints live in accounting.api."""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from accounting import ai_check, observability
from accounting.api import accounts, ai, categories, imports, register, reports, rules, system, transfers, workspace
from accounting.api.common import (
    backup_directory,
    database_path,
    evidence_directory,
    log_directory,
    require_local_token,
)
from accounting.db import connect, migrate
from accounting.imports import (
    recover_interrupted_batches,
)
from accounting.runtime import acquire_instance_lock

__all__ = ["app", "backup_directory", "database_path", "evidence_directory", "log_directory", "require_local_token"]


@asynccontextmanager
async def lifespan(_: FastAPI):
    db_path = database_path()
    observability.configure(log_directory(db_path))
    instance_lock = acquire_instance_lock(db_path.with_name("backend.instance.lock"))
    started = time.perf_counter()
    connection = connect(db_path)
    try:
        migrate(connection, backup_dir=backup_directory(db_path))
        recovered = recover_interrupted_batches(connection)
        stopped = ai_check.stop_interrupted_runs(connection)
        schema = connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
    except Exception:
        observability.failure("startup_failed")
        raise
    finally:
        connection.close()
    observability.event("backend_started", version=app.version, schema=schema, startup_ms=round((time.perf_counter() - started) * 1000),
                        recovered=recovered, stopped_ai_runs=stopped)
    try:
        yield
    finally:
        observability.event("backend_stopped")
        instance_lock.close()


app = FastAPI(
    title="Accounting Intelligence", version="0.5.1", lifespan=lifespan,
    dependencies=[Depends(require_local_token)], docs_url=None, redoc_url=None, openapi_url=None,
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """One log line per request: route template, method, status, duration. Never the path's values or the query."""
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        observability.failure("request_failed", method=request.method, route=_route_template(request))
        raise
    elapsed = round((time.perf_counter() - started) * 1000, 1)
    level = logging.WARNING if response.status_code >= 500 or elapsed > 2000 else logging.INFO
    observability.event("request", level, method=request.method, route=_route_template(request), status=response.status_code, ms=elapsed)
    return response


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", None) or "(no route)"


app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://tauri.localhost", "https://tauri.localhost"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Content-Type", "Authorization"],
)


for _area in (system, imports, register, rules, ai, workspace, reports, transfers, categories, accounts):
    app.include_router(_area.router)
