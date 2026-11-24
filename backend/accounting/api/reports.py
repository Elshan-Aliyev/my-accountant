"""Reports and register exports."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from accounting.api.common import (
    _connection,
    backup_directory,
    database_path,
    evidence_directory,
)
from accounting.api.schemas import (
    RegisterExport,
)
from accounting.exports import ExportError, check_destination, write_register_csv
from accounting.exports import preview as export_preview
from accounting.reports import ReportError, category_summary, period_summary, year_comparison

router = APIRouter()


@router.get("/scopes/{scope_id}/reports/category-summary")
def get_category_summary(scope_id: str, date_from: str | None = None, date_to: str | None = None) -> dict:
    """Read-only posted-ledger totals by currency and expense category; known and undetermined tax are kept apart."""
    try:
        with _connection() as connection:
            return category_summary(connection, scope_id, date_from, date_to)
    except ReportError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/scopes/{scope_id}/exports/register/preview")
def get_export_preview(scope_id: str, date_from: str | None = None, date_to: str | None = None) -> dict:
    """How many posted transactions an export of this selection would hold, per currency. Read-only."""
    try:
        with _connection() as connection:
            return export_preview(connection, scope_id, date_from, date_to)
    except ExportError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/scopes/{scope_id}/exports/register", status_code=201)
def export_register(scope_id: str, request: RegisterExport) -> dict:
    """Write the posted register (12 columns, one currency) as CSV to the path the user chose."""
    db_path = database_path()
    try:
        destination = check_destination(request.path, db_path, [evidence_directory(db_path), backup_directory(db_path)])
        with _connection() as connection:
            return write_register_csv(connection, scope_id, destination, request.date_from, request.date_to, request.currency)
    except ExportError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/scopes/{scope_id}/reports/period-summary")
def get_period_summary(scope_id: str, period: str = "month", date_from: str | None = None, date_to: str | None = None) -> dict:
    """Read-only posted-ledger totals by calendar month or year; confirmed transfers and unknown tax kept apart."""
    try:
        with _connection() as connection:
            return period_summary(connection, scope_id, period, date_from, date_to)
    except ReportError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc



@router.get("/scopes/{scope_id}/reports/year-comparison")
def get_year_comparison(scope_id: str, year: int | None = None, currency: str | None = None) -> dict:
    """Read-only: money out and in by month and category for a year and the year before, over the same span of dates."""
    try:
        with _connection() as connection:
            return year_comparison(connection, scope_id, year, currency)
    except ReportError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
