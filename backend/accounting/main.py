"""Local FastAPI service for safe document discovery and import history."""

from __future__ import annotations

import hmac
import logging
import os
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator, model_validator

from accounting import ai_check, observability
from accounting.accounts import (
    AccountError,
    create_account,
    deactivate_account,
    delete_account,
    get_account,
    list_accounts,
    update_account,
)
from accounting.categories import (
    CategoryError,
    add_starter_categories,
    create_category,
    create_rule,
    deactivate_category,
    deactivate_rule,
    list_categories,
    list_rules,
    rename_category,
    stop_covered_rules,
    update_rule,
)
from accounting.db import connect, migrate
from accounting.duplicates import DuplicateError, dismiss_group, find_duplicates, remove_transactions, restore_transactions
from accounting.exports import ExportError, check_destination, write_register_csv
from accounting.exports import preview as export_preview
from accounting.imports import (
    NOT_FOUND,
    STALE_PREVIEW,
    ImportErrorDetail,
    get_scoped_record,
    import_history,
    list_batch_documents,
    list_batch_records,
    list_overlap_candidates,
    preview_folder,
    process_scoped_batch,
    recover_interrupted_batches,
    reread_scoped_batch,
    scan_folder,
    scoped_batch_detail,
    scopes,
)
from accounting.ledger_categories import rule_matches, save_transaction_categories
from accounting.merchant_list import list_state, remove_entry, save_entry, set_enabled, set_excluded
from accounting.posting import PostingError, post_batch
from accounting.register import MAX_MATCHING_IDS, MAX_PAGE_SIZE, RegisterError, RegisterQuery, list_transactions, matching_ids
from accounting.reports import ReportError, category_summary, period_summary, year_comparison
from accounting.rule_quality import check_rules, tidy_rules
from accounting.runtime import acquire_instance_lock
from accounting.settings import get_settings, set_default_currency
from accounting.staging import (
    ReviewError,
    apply_review,
    assign_file_account,
    bulk_exclude_records,
    decorate_records,
    exclude_duplicate_rows,
    exclude_non_transactions,
    validate_batch,
)
from accounting.tax import (
    TaxCategoryError,
    create_tax_category,
    deactivate_tax_category,
    list_tax_categories,
    rename_tax_category,
)
from accounting.todo import TodoError, todo
from accounting.transaction_edits import EditError, edit_transaction
from accounting.transfers import TransferError, decide, list_transfers, undo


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
    title="Accounting Intelligence", version="0.4.9", lifespan=lifespan,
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


class PreviewRequest(BaseModel):
    selected_folder: str = Field(min_length=1, max_length=32767)


class ScanRequest(BaseModel):
    selected_folder: str = Field(min_length=1, max_length=32767)
    # From the preview the user confirmed; the folder and its files must still match it.
    preview_token: str = Field(pattern="^[0-9a-f]{64}$")


AccountType = Literal["chequing", "savings", "credit_card", "cash", "other"]
Currency = Literal["CAD", "USD", "EUR", "GBP", "AUD", "NZD", "JPY"]


def _valid_name(value: str) -> str:
    cleaned = " ".join(value.split())
    if not 1 <= len(cleaned) <= 80 or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("Enter an account name of 1 to 80 characters.")
    return cleaned


def _valid_account_number(value: str | None) -> str | None:
    """As printed on statements: 4-40 characters of letters, digits, spaces, dashes and * (masked digits), with at least 4 digits."""
    if value is None:
        return None
    cleaned = " ".join(value.split())
    if not (4 <= len(cleaned) <= 40 and all(ch.isascii() and (ch.isalnum() or ch in " -*") for ch in value)
            and sum(ch.isdigit() for ch in cleaned) >= 4):
        raise ValueError("Enter the account number as printed on statements: 4 to 40 letters, digits, spaces or dashes, "
                         "with at least 4 digits.")
    return cleaned


class AccountCreate(BaseModel):
    # Unknown fields (scope_id, is_active, legacy identifiers, ...) are rejected, not ignored.
    model_config = ConfigDict(extra="forbid")
    name: str
    account_type: AccountType
    currency: Currency
    account_number: str | None = None

    _name = field_validator("name")(_valid_name)
    _number = field_validator("account_number")(_valid_account_number)


class TransactionCategoryChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transaction_id: str = Field(min_length=1, max_length=100)
    category_id: str | None = Field(max_length=100)


class TransactionCategorySave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: list[TransactionCategoryChange] = Field(min_length=1, max_length=MAX_MATCHING_IDS)
    remember: StrictBool = False
    apply_to_uncategorized: StrictBool = False


class TransactionEdit(BaseModel):
    """Any of: corrected values, the review flag and its note, business or personal use. Omitted fields stay as they are."""

    model_config = ConfigDict(extra="forbid")
    transaction_date: str | None = Field(default=None, max_length=10)
    description: str | None = Field(default=None, max_length=500)
    amount_minor: StrictInt | None = Field(default=None, gt=0)
    direction: Literal["debit", "credit"] | None = None
    flagged: StrictBool | None = None
    flag_note: str | None = Field(default=None, max_length=500)
    use_type: Literal["business", "personal"] | None = None


class TransactionIds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transaction_ids: list[str] = Field(min_length=1, max_length=MAX_MATCHING_IDS)


class RulesTidy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finding_ids: list[str] = Field(min_length=1, max_length=1000)


class AiRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(min_length=1, max_length=200)


class AiSuggestionIds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suggestion_ids: list[str] = Field(min_length=1, max_length=1000)


class RuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    match_text: str = Field(min_length=1, max_length=200)
    category_id: str = Field(min_length=1, max_length=100)


class RuleUpdate(BaseModel):
    """A new category, a new merchant name, or both."""
    model_config = ConfigDict(extra="forbid")
    category_id: str | None = Field(default=None, min_length=1, max_length=100)
    match_text: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def _something(self):
        if self.category_id is None and self.match_text is None:
            raise ValueError("Give a category or a merchant name.")
        return self


class MerchantEntrySave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    merchant: str = Field(min_length=1, max_length=100)
    category_id: str = Field(min_length=1, max_length=100)


class MerchantEntryRemove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    merchant: str = Field(min_length=1, max_length=100)


class MerchantListUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


class MerchantEntryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    merchant_key: str = Field(min_length=1, max_length=100)
    excluded: StrictBool


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_currency: Currency | None



def _valid_category_name(value: str) -> str:
    try:
        return _valid_name(value)
    except ValueError:
        raise ValueError("Enter a category name of 1 to 80 characters.") from None


class CategoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str

    _name = field_validator("name")(_valid_category_name)


def _valid_tax_name(value: str) -> str:
    try:
        return _valid_name(value)
    except ValueError:
        raise ValueError("Enter a tax category name of 1 to 80 characters.") from None


class RegisterExport(BaseModel):
    """A file path the user chose in the save dialog, and the selection to export."""

    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=32767)
    date_from: str | None = None
    date_to: str | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)


class TransferPair(BaseModel):
    """A posted withdrawal (money out) and a posted deposit (money in) in the same scope."""

    model_config = ConfigDict(extra="forbid")
    out_transaction_id: str = Field(min_length=1, max_length=64)
    in_transaction_id: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _two_transactions(self):
        if self.out_transaction_id == self.in_transaction_id:
            raise ValueError("A transfer needs two different transactions.")
        return self


class TaxCategoryCreate(BaseModel):
    """``included`` needs a rate in basis points (1300 = 13.00%); ``zero_rated`` and ``exempt`` must not have one."""

    model_config = ConfigDict(extra="forbid")
    name: str
    treatment: Literal["included", "zero_rated", "exempt"]
    rate_bp: StrictInt | None = Field(default=None, ge=1, le=5000)

    _name = field_validator("name")(_valid_tax_name)

    @model_validator(mode="after")
    def _rate_matches_treatment(self):
        if (self.treatment == "included") != (self.rate_bp is not None):
            raise ValueError("HST included needs a rate; zero-rated and exempt have none.")
        return self


class TaxCategoryRename(BaseModel):
    model_config = ConfigDict(extra="forbid")  # treatment and rate cannot be changed
    name: str

    _name = field_validator("name")(_valid_tax_name)


class AccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    account_type: AccountType | None = None
    currency: Currency | None = None
    # null clears the number; omitted leaves it unchanged
    account_number: str | None = None

    _name = field_validator("name")(lambda value: value if value is None else _valid_name(value))
    _number = field_validator("account_number")(_valid_account_number)

    def changes(self) -> dict:
        changes = self.model_dump(exclude_none=True)
        if "account_number" in self.model_fields_set:
            changes["account_number"] = self.account_number
        if not changes:
            raise ValueError("Nothing to change.")
        return changes


def _valid_iso_date(value: str | None) -> str | None:
    from datetime import date

    if value is None:
        return None
    try:
        if len(value) != 10 or date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError:
        raise ValueError("Enter the date as YYYY-MM-DD.") from None
    return value


def _valid_description(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    if not 1 <= len(cleaned) <= 500 or any(ord(ch) < 32 and ch not in "\t\n\r" for ch in value):
        raise ValueError("Enter a description of 1 to 500 characters.")
    return cleaned


class ReviewUpdate(BaseModel):
    """Changes to one staged row's review. Omitted fields are unchanged; null clears a correction."""

    model_config = ConfigDict(extra="forbid")
    account_id: str | None = Field(default=None, min_length=1, max_length=100)
    category_id: str | None = Field(default=None, min_length=1, max_length=100)
    tax_category_id: str | None = Field(default=None, min_length=1, max_length=100)
    # Also save an exact vendor rule: this description -> this category (within the row's scope).
    remember_category: StrictBool = False
    transaction_date: str | None = None
    description: str | None = None
    direction: Literal["debit", "credit"] | None = None
    amount_minor: StrictInt | None = Field(default=None, gt=0, le=10**13)
    currency: Currency | None = None
    overlap_confirmed: StrictBool = False
    cross_scope_confirmed: StrictBool = False
    excluded: StrictBool = False

    _date = field_validator("transaction_date")(_valid_iso_date)
    _description = field_validator("description")(_valid_description)

    def changes(self) -> dict:
        if not self.model_fields_set:
            raise ValueError("Nothing to change.")
        return {name: getattr(self, name) for name in self.model_fields_set}


class FileAccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str = Field(min_length=1, max_length=100)


class BulkRecordReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_ids: list[str] = Field(min_length=1, max_length=200)
    excluded: StrictBool = True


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


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/scopes")
def list_scopes() -> list[dict[str, str]]:
    with _connection() as connection:
        return scopes(connection)


@app.get("/scopes/{scope_id}/imports")
def list_imports(scope_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return import_history(connection, scope_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@app.get("/scopes/{scope_id}/imports/{batch_id}")
def get_import(scope_id: str, batch_id: str) -> dict:
    try:
        with _connection() as connection:
            return scoped_batch_detail(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@app.get("/scopes/{scope_id}/imports/{batch_id}/documents")
def get_batch_documents(scope_id: str, batch_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_batch_documents(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@app.get("/scopes/{scope_id}/imports/{batch_id}/records")
def get_batch_records(
    scope_id: str,
    batch_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    review_status: str = Query(default="all", pattern="^(all|needs_review|clear|ready|attention|excluded|posted|duplicates)$"),
    review_reason: str | None = Query(default=None, min_length=1, max_length=100),
) -> dict:
    try:
        with _connection() as connection:
            if review_status in {"ready", "attention", "excluded", "posted", "duplicates"}:
                all_data = list_batch_records(connection, scope_id, batch_id, 1, 200, "all", review_reason)
                all_items = list(all_data["items"])
                for next_page in range(2, (all_data["total"] + 199) // 200 + 1):
                    all_items.extend(list_batch_records(connection, scope_id, batch_id, next_page, 200, "all", review_reason)["items"])
                all_items = decorate_records(connection, scope_id, all_items)
                if review_status == "ready":
                    all_items = [item for item in all_items if item["eligible"]]
                elif review_status == "attention":
                    all_items = [item for item in all_items if item["review"]["status"] == "pending" and item["findings"]]
                elif review_status == "excluded":
                    all_items = [item for item in all_items if item["review"]["status"] == "excluded"]
                elif review_status == "posted":
                    all_items = [item for item in all_items if item["review"]["status"] == "posted"]
                else:
                    all_items = [item for item in all_items if "overlap_candidate" in item["review_reasons"]]
                total = len(all_items)
                page_data = {"page": page, "page_size": page_size, "total": total,
                             "items": all_items[(page - 1) * page_size:page * page_size]}
                return page_data
            page_data = list_batch_records(connection, scope_id, batch_id, page, page_size, review_status, review_reason)
            page_data["items"] = decorate_records(connection, scope_id, page_data["items"])
            return page_data
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@app.get("/scopes/{scope_id}/imports/records/{record_id}")
def get_record_evidence(scope_id: str, record_id: str) -> dict:
    try:
        with _connection() as connection:
            return decorate_records(connection, scope_id, [get_scoped_record(connection, scope_id, record_id)])[0]
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@app.patch("/scopes/{scope_id}/imports/records/{record_id}/review")
def review_staged_record(scope_id: str, record_id: str, request: ReviewUpdate) -> dict:
    """Assign an account, correct values, confirm flags or exclude one staged row. Never posts."""
    try:
        changes = request.changes()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        with _connection() as connection:
            apply_review(connection, scope_id, record_id, changes)
            return decorate_records(connection, scope_id, [get_scoped_record(connection, scope_id, record_id)])[0]
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@app.patch("/scopes/{scope_id}/imports/{batch_id}/records/bulk-review")
def review_staged_records(scope_id: str, batch_id: str, request: BulkRecordReview) -> dict:
    try:
        with _connection() as connection:
            return bulk_exclude_records(connection, scope_id, batch_id, request.record_ids, request.excluded)
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@app.patch("/scopes/{scope_id}/imports/{batch_id}/files/{batch_file_id}/account")
def assign_import_file_account(scope_id: str, batch_id: str, batch_file_id: str, request: FileAccountUpdate) -> dict:
    """Assign one active account to every unposted row from one source file. Never posts rows."""
    try:
        with _connection() as connection:
            return assign_file_account(connection, scope_id, batch_id, batch_file_id, request.account_id)
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@app.get("/scopes/{scope_id}/imports/{batch_id}/validation")
def get_batch_validation(scope_id: str, batch_id: str) -> dict:
    """Posting-eligibility report for a batch. Read-only."""
    try:
        with _connection() as connection:
            return validate_batch(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@app.post("/scopes/{scope_id}/imports/{batch_id}/post")
def post_import(scope_id: str, batch_id: str) -> dict:
    """Post every included row of a ready batch as ledger transactions, all or nothing. Safe to retry."""
    try:
        with _connection() as connection:
            return post_batch(connection, scope_id, batch_id, evidence_directory(database_path()))
    except PostingError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@app.get("/scopes/{scope_id}/imports/{batch_id}/overlaps")
def get_batch_overlaps(scope_id: str, batch_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_overlap_candidates(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@app.post("/scopes/{scope_id}/imports/preview")
def preview_import(scope_id: str, request: PreviewRequest) -> dict:
    """What a folder import would read (real path, file counts, size). Reads no file contents and writes nothing."""
    try:
        with _connection() as connection:
            return preview_folder(connection, request.selected_folder, scope_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Selected folder was not found") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Selected folder cannot be read") from exc
    except ImportErrorDetail as exc:
        raise _http_error(exc, 400) from exc


@app.post("/scopes/{scope_id}/imports/scan")
def scan_import(scope_id: str, request: ScanRequest) -> dict:
    """Start an import the user confirmed from its preview. A folder that changed since then is refused (409)."""
    try:
        with _connection() as connection:
            return scan_folder(connection, request.selected_folder, scope_id, request.preview_token)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Selected folder was not found") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Selected folder cannot be read") from exc
    except ImportErrorDetail as exc:
        raise _http_error(exc, 409 if str(exc) == STALE_PREVIEW else 400) from exc


@app.post("/scopes/{scope_id}/imports/{batch_id}/process")
def process_import(scope_id: str, batch_id: str) -> dict:
    """Process a scanned batch, or retry its failed files; the batch must belong to the scope."""
    try:
        with _connection() as connection:
            return process_scoped_batch(connection, scope_id, batch_id, evidence_directory(database_path()))
    except ImportErrorDetail as exc:
        raise _http_error(exc, 409) from exc


@app.post("/scopes/{scope_id}/imports/{batch_id}/reread")
def reread_import(scope_id: str, batch_id: str) -> dict:
    """Read an unposted import's files again with the current importer, replacing its staged rows."""
    try:
        with _connection() as connection:
            return reread_scoped_batch(connection, scope_id, batch_id, evidence_directory(database_path()))
    except ImportErrorDetail as exc:
        raise _http_error(exc, 409) from exc


@app.post("/scopes/{scope_id}/imports/{batch_id}/exclude-non-transactions")
def exclude_import_non_transactions(scope_id: str, batch_id: str) -> dict:
    """Exclude every pending row of the import that is not a transaction; real transactions are never touched."""
    try:
        with _connection() as connection:
            return exclude_non_transactions(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/scopes/{scope_id}/imports/{batch_id}/exclude-duplicates")
def exclude_import_duplicate_rows(scope_id: str, batch_id: str) -> dict:
    """Exclude only pending rows exactly matched to another imported document in this scope."""
    try:
        with _connection() as connection:
            return exclude_duplicate_rows(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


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


@app.get("/scopes/{scope_id}/transactions")
def get_register(
    scope_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
    query: RegisterQuery = Depends(register_query),
) -> dict:
    """12-column register of the scope's posted transactions (newest first by default), filtered and sorted like a spreadsheet."""
    try:
        with _connection() as connection:
            return list_transactions(connection, scope_id, page, page_size, query)
    except RegisterError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/scopes/{scope_id}/transactions/ids")
def get_matching_ids(scope_id: str, query: RegisterQuery = Depends(register_query)) -> dict:
    """Every transaction matching the register filters, so a change can cover all matches and a selection can be totalled."""
    try:
        with _connection() as connection:
            return matching_ids(connection, scope_id, query)
    except RegisterError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/scopes/{scope_id}/transactions/category")
def save_transaction_category_changes(scope_id: str, request: TransactionCategorySave) -> dict:
    """Save category changes to posted transactions, all or none; nothing else about them changes."""
    try:
        with _connection() as connection:
            changes = [(change.transaction_id, change.category_id) for change in request.changes]
            return save_transaction_categories(connection, scope_id, changes, request.remember, request.apply_to_uncategorized)
    except CategoryError as exc:
        raise _category_error(exc) from exc


def _duplicate_call(call, scope_id: str, *args) -> dict:
    try:
        with _connection() as connection:
            return call(connection, scope_id, *args)
    except DuplicateError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.get("/scopes/{scope_id}/rules/check")
def get_rules_check(scope_id: str) -> dict:
    """Definitive findings about the scope's vendor rules, each with its fix as before → after. Changes nothing."""
    try:
        with _connection() as connection:
            return {"scope_id": scope_id, "findings": check_rules(connection, scope_id)}
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.post("/scopes/{scope_id}/rules/tidy")
def post_rules_tidy(scope_id: str, request: RulesTidy) -> dict:
    """Apply the rule-check findings the user accepted, all or none."""
    try:
        with _connection() as connection:
            return tidy_rules(connection, scope_id, request.finding_ids)
    except CategoryError as exc:
        raise _category_error(exc) from exc


def _ai_call(call, *args) -> dict:
    try:
        with _connection() as connection:
            return call(connection, *args)
    except ai_check.AiError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.get("/ai/models")
def get_ai_models() -> dict:
    """Models installed in the local Ollama on this computer, and the one to use by default."""
    return _ai_call(ai_check.models_state)


@app.get("/scopes/{scope_id}/ai-check")
def get_ai_check(scope_id: str) -> dict:
    """The latest AI check run (with progress), its pending suggestions, and the patterns learned from accepted ones."""
    return _ai_call(ai_check.state, scope_id)


@app.post("/scopes/{scope_id}/ai-check/run", status_code=202)
def post_ai_check_run(scope_id: str, request: AiRun) -> dict:
    """Start an AI check in the background with a local model. Poll GET .../ai-check for progress."""
    return _ai_call(lambda connection: ai_check.start_run(connection, str(database_path()), scope_id, request.model))


@app.post("/scopes/{scope_id}/ai-check/apply")
def post_ai_check_apply(scope_id: str, request: AiSuggestionIds) -> dict:
    """Apply accepted AI suggestions, all or none; what they teach is counted toward definitive checks."""
    return _ai_call(ai_check.apply_suggestions, scope_id, request.suggestion_ids)


@app.post("/scopes/{scope_id}/ai-check/reject")
def post_ai_check_reject(scope_id: str, request: AiSuggestionIds) -> dict:
    """Reject AI suggestions so they are not suggested again."""
    return _ai_call(ai_check.reject_suggestions, scope_id, request.suggestion_ids)


@app.get("/scopes/{scope_id}/todo")
def get_todo(scope_id: str) -> dict:
    """What is waiting for the user in this scope (counts) and the getting-started steps. Changes nothing."""
    try:
        with _connection() as connection:
            return todo(connection, scope_id)
    except TodoError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/scopes/{scope_id}/duplicates")
def get_duplicates(scope_id: str) -> dict:
    """Groups of posted transactions that look like the same transaction posted twice. Changes nothing."""
    return _duplicate_call(find_duplicates, scope_id)


@app.post("/scopes/{scope_id}/duplicates/dismiss")
def post_duplicates_dismiss(scope_id: str, request: TransactionIds) -> dict:
    """Record that these transactions are not duplicates, so they are not suggested together again."""
    return _duplicate_call(dismiss_group, scope_id, request.transaction_ids)


@app.post("/scopes/{scope_id}/transactions/remove")
def post_remove_transactions(scope_id: str, request: TransactionIds) -> dict:
    """Remove duplicate copies from the ledger (kept in history, can be restored). All or none."""
    return _duplicate_call(remove_transactions, scope_id, request.transaction_ids)


@app.post("/scopes/{scope_id}/transactions/restore")
def post_restore_transactions(scope_id: str, request: TransactionIds) -> dict:
    """Put removed transactions back in the ledger. All or none."""
    return _duplicate_call(restore_transactions, scope_id, request.transaction_ids)


@app.patch("/scopes/{scope_id}/transactions/{transaction_id}")
def patch_transaction(scope_id: str, transaction_id: str, request: TransactionEdit) -> dict:
    """Correct one posted transaction, flag it for review, or mark it business or personal. All or nothing."""
    try:
        with _connection() as connection:
            return edit_transaction(connection, scope_id, transaction_id, request.model_dump(exclude_unset=True))
    except EditError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.get("/scopes/{scope_id}/transactions/rule-matches")
def get_rule_matches(scope_id: str) -> dict:
    """Uncategorized posted transactions that an active vendor rule covers, with the rule's category. Changes nothing."""
    try:
        with _connection() as connection:
            return rule_matches(connection, scope_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.get("/scopes/{scope_id}/reports/category-summary")
def get_category_summary(scope_id: str, date_from: str | None = None, date_to: str | None = None) -> dict:
    """Read-only posted-ledger totals by currency and expense category; known and undetermined tax are kept apart."""
    try:
        with _connection() as connection:
            return category_summary(connection, scope_id, date_from, date_to)
    except ReportError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/scopes/{scope_id}/exports/register/preview")
def get_export_preview(scope_id: str, date_from: str | None = None, date_to: str | None = None) -> dict:
    """How many posted transactions an export of this selection would hold, per currency. Read-only."""
    try:
        with _connection() as connection:
            return export_preview(connection, scope_id, date_from, date_to)
    except ExportError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/scopes/{scope_id}/exports/register", status_code=201)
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


@app.get("/scopes/{scope_id}/transfers")
def get_transfers(scope_id: str) -> dict:
    """Transfer candidates (suggestions only) and the user's confirmed and dismissed decisions."""
    try:
        with _connection() as connection:
            return list_transfers(connection, scope_id)
    except TransferError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


def _decide(scope_id: str, request: TransferPair, status: str) -> dict:
    try:
        with _connection() as connection:
            return decide(connection, scope_id, request.out_transaction_id, request.in_transaction_id, status)
    except TransferError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.post("/scopes/{scope_id}/transfers", status_code=201)
def confirm_transfer(scope_id: str, request: TransferPair) -> dict:
    """Confirm that a current candidate pair is one transfer. Posted transactions are not changed."""
    return _decide(scope_id, request, "confirmed")


@app.post("/scopes/{scope_id}/transfers/dismissals", status_code=201)
def dismiss_transfer(scope_id: str, request: TransferPair) -> dict:
    """Record that a candidate pair is not a transfer, so it is no longer suggested."""
    return _decide(scope_id, request, "dismissed")


@app.post("/scopes/{scope_id}/transfers/{link_id}/undo")
def undo_transfer(scope_id: str, link_id: str) -> dict:
    try:
        with _connection() as connection:
            return undo(connection, scope_id, link_id)
    except TransferError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.get("/scopes/{scope_id}/reports/period-summary")
def get_period_summary(scope_id: str, period: str = "month", date_from: str | None = None, date_to: str | None = None) -> dict:
    """Read-only posted-ledger totals by calendar month or year; confirmed transfers and unknown tax kept apart."""
    try:
        with _connection() as connection:
            return period_summary(connection, scope_id, period, date_from, date_to)
    except ReportError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc



@app.get("/scopes/{scope_id}/reports/year-comparison")
def get_year_comparison(scope_id: str, year: int | None = None, currency: str | None = None) -> dict:
    """Read-only: money out and in by month and category for a year and the year before, over the same span of dates."""
    try:
        with _connection() as connection:
            return year_comparison(connection, scope_id, year, currency)
    except ReportError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

def _category_error(exc: CategoryError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


@app.get("/scopes/{scope_id}/categories")
def get_categories(scope_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_categories(connection, scope_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.post("/scopes/{scope_id}/categories", status_code=201)
def add_category(scope_id: str, request: CategoryRequest) -> dict:
    try:
        with _connection() as connection:
            return create_category(connection, scope_id, request.name)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.post("/scopes/{scope_id}/categories/starter")
def add_starter(scope_id: str) -> dict:
    try:
        with _connection() as connection:
            return add_starter_categories(connection, scope_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.patch("/scopes/{scope_id}/categories/{category_id}")
def edit_category(scope_id: str, category_id: str, request: CategoryRequest) -> dict:
    try:
        with _connection() as connection:
            return rename_category(connection, scope_id, category_id, request.name)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.post("/scopes/{scope_id}/categories/{category_id}/deactivate")
def retire_category(scope_id: str, category_id: str) -> dict:
    try:
        with _connection() as connection:
            return deactivate_category(connection, scope_id, category_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


def _tax_error(exc: TaxCategoryError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


@app.get("/scopes/{scope_id}/tax-categories")
def get_tax_categories(scope_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_tax_categories(connection, scope_id)
    except TaxCategoryError as exc:
        raise _tax_error(exc) from exc


@app.post("/scopes/{scope_id}/tax-categories", status_code=201)
def add_tax_category(scope_id: str, request: TaxCategoryCreate) -> dict:
    try:
        with _connection() as connection:
            return create_tax_category(connection, scope_id, request.name, request.treatment, request.rate_bp)
    except TaxCategoryError as exc:
        raise _tax_error(exc) from exc


@app.patch("/scopes/{scope_id}/tax-categories/{tax_id}")
def edit_tax_category(scope_id: str, tax_id: str, request: TaxCategoryRename) -> dict:
    try:
        with _connection() as connection:
            return rename_tax_category(connection, scope_id, tax_id, request.name)
    except TaxCategoryError as exc:
        raise _tax_error(exc) from exc


@app.post("/scopes/{scope_id}/tax-categories/{tax_id}/deactivate")
def retire_tax_category(scope_id: str, tax_id: str) -> dict:
    try:
        with _connection() as connection:
            return deactivate_tax_category(connection, scope_id, tax_id)
    except TaxCategoryError as exc:
        raise _tax_error(exc) from exc


@app.get("/scopes/{scope_id}/vendor-rules")
def get_vendor_rules(scope_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_rules(connection, scope_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.patch("/scopes/{scope_id}/vendor-rules/{rule_id}")
def repoint_vendor_rule(scope_id: str, rule_id: str, request: RuleUpdate) -> dict:
    try:
        with _connection() as connection:
            return update_rule(connection, scope_id, rule_id, request.category_id, request.match_text)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.post("/scopes/{scope_id}/vendor-rules/stop-covered")
def stop_covered_vendor_rules(scope_id: str) -> dict:
    """Stop rules a shorter rule already covers with the same category; nothing gets a different category."""
    try:
        with _connection() as connection:
            return stop_covered_rules(connection, scope_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.post("/scopes/{scope_id}/vendor-rules", status_code=201)
def add_vendor_rule(scope_id: str, request: RuleCreate) -> dict:
    try:
        with _connection() as connection:
            return create_rule(connection, scope_id, request.match_text, request.category_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.get("/scopes/{scope_id}/merchant-list")
def get_merchant_list(scope_id: str) -> dict:
    try:
        with _connection() as connection:
            return list_state(connection, scope_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.patch("/scopes/{scope_id}/merchant-list")
def change_merchant_list(scope_id: str, request: MerchantListUpdate) -> dict:
    try:
        with _connection() as connection:
            return set_enabled(connection, scope_id, request.enabled)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.patch("/scopes/{scope_id}/merchant-list/entry")
def change_merchant_entry(scope_id: str, request: MerchantEntryUpdate) -> dict:
    try:
        with _connection() as connection:
            return set_excluded(connection, scope_id, request.merchant_key, request.excluded)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.put("/scopes/{scope_id}/merchant-list/entries")
def save_merchant_entry(scope_id: str, request: MerchantEntrySave) -> dict:
    """Another category for a built-in merchant, or a merchant of the user's own, in this scope's list."""
    try:
        with _connection() as connection:
            return save_entry(connection, scope_id, request.merchant, request.category_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.post("/scopes/{scope_id}/merchant-list/entries/remove")
def remove_merchant_entry(scope_id: str, request: MerchantEntryRemove) -> dict:
    """Drop a merchant the user added, or reset a built-in merchant to its own category."""
    try:
        with _connection() as connection:
            return remove_entry(connection, scope_id, request.merchant)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.post("/scopes/{scope_id}/vendor-rules/{rule_id}/deactivate")
def retire_vendor_rule(scope_id: str, rule_id: str) -> dict:
    try:
        with _connection() as connection:
            return deactivate_rule(connection, scope_id, rule_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@app.get("/scopes/{scope_id}/accounts")
def get_accounts(scope_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_accounts(connection, scope_id)
    except AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.get("/scopes/{scope_id}/accounts/{account_id}")
def get_one_account(scope_id: str, account_id: str) -> dict:
    try:
        with _connection() as connection:
            return get_account(connection, scope_id, account_id)
    except AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.post("/scopes/{scope_id}/accounts", status_code=201)
def register_account(scope_id: str, request: AccountCreate) -> dict:
    try:
        with _connection() as connection:
            return create_account(connection, scope_id, request.name, request.account_type, request.currency, request.account_number)
    except AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.patch("/scopes/{scope_id}/accounts/{account_id}")
def edit_account(scope_id: str, account_id: str, request: AccountUpdate) -> dict:
    try:
        changes = request.changes()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        with _connection() as connection:
            return update_account(connection, scope_id, account_id, changes)
    except AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.post("/scopes/{scope_id}/accounts/{account_id}/deactivate")
def deactivate(scope_id: str, account_id: str) -> dict:
    try:
        with _connection() as connection:
            return deactivate_account(connection, scope_id, account_id)
    except AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.delete("/scopes/{scope_id}/accounts/{account_id}")
def remove_account(scope_id: str, account_id: str) -> dict:
    try:
        with _connection() as connection:
            return delete_account(connection, scope_id, account_id)
    except AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.get("/settings")
def read_settings() -> dict:
    with _connection() as connection:
        return get_settings(connection)


@app.patch("/settings")
def change_settings(request: SettingsUpdate) -> dict:
    with _connection() as connection:
        return set_default_currency(connection, request.default_currency)


@app.post("/_internal/shutdown")
def request_shutdown() -> dict[str, str]:
    server = getattr(app.state, "uvicorn_server", None)
    if server is not None:
        server.should_exit = True
    return {"status": "shutting_down"}

