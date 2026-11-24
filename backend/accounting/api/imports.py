"""Statement imports: preview, scan, process, review staged rows, validate and post."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from accounting.api.common import (
    _connection,
    _http_error,
    database_path,
    evidence_directory,
)
from accounting.api.schemas import (
    BulkRecordReview,
    FileAccountUpdate,
    PreviewRequest,
    ReviewUpdate,
    ScanRequest,
)
from accounting.imports import (
    STALE_PREVIEW,
    ImportErrorDetail,
    get_scoped_record,
    import_history,
    list_batch_documents,
    list_batch_records,
    list_overlap_candidates,
    preview_folder,
    process_scoped_batch,
    reread_scoped_batch,
    scan_folder,
    scoped_batch_detail,
)
from accounting.posting import PostingError, post_batch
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

router = APIRouter()


@router.get("/scopes/{scope_id}/imports")
def list_imports(scope_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return import_history(connection, scope_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@router.get("/scopes/{scope_id}/imports/{batch_id}")
def get_import(scope_id: str, batch_id: str) -> dict:
    try:
        with _connection() as connection:
            return scoped_batch_detail(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@router.get("/scopes/{scope_id}/imports/{batch_id}/documents")
def get_batch_documents(scope_id: str, batch_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_batch_documents(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@router.get("/scopes/{scope_id}/imports/{batch_id}/records")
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


@router.get("/scopes/{scope_id}/imports/records/{record_id}")
def get_record_evidence(scope_id: str, record_id: str) -> dict:
    try:
        with _connection() as connection:
            return decorate_records(connection, scope_id, [get_scoped_record(connection, scope_id, record_id)])[0]
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@router.patch("/scopes/{scope_id}/imports/records/{record_id}/review")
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


@router.patch("/scopes/{scope_id}/imports/{batch_id}/records/bulk-review")
def review_staged_records(scope_id: str, batch_id: str, request: BulkRecordReview) -> dict:
    try:
        with _connection() as connection:
            return bulk_exclude_records(connection, scope_id, batch_id, request.record_ids, request.excluded)
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@router.patch("/scopes/{scope_id}/imports/{batch_id}/files/{batch_file_id}/account")
def assign_import_file_account(scope_id: str, batch_id: str, batch_file_id: str, request: FileAccountUpdate) -> dict:
    """Assign one active account to every unposted row from one source file. Never posts rows."""
    try:
        with _connection() as connection:
            return assign_file_account(connection, scope_id, batch_id, batch_file_id, request.account_id)
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@router.get("/scopes/{scope_id}/imports/{batch_id}/validation")
def get_batch_validation(scope_id: str, batch_id: str) -> dict:
    """Posting-eligibility report for a batch. Read-only."""
    try:
        with _connection() as connection:
            return validate_batch(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@router.post("/scopes/{scope_id}/imports/{batch_id}/post")
def post_import(scope_id: str, batch_id: str) -> dict:
    """Post every included row of a ready batch as ledger transactions, all or nothing. Safe to retry."""
    try:
        with _connection() as connection:
            return post_batch(connection, scope_id, batch_id, evidence_directory(database_path()))
    except PostingError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@router.get("/scopes/{scope_id}/imports/{batch_id}/overlaps")
def get_batch_overlaps(scope_id: str, batch_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_overlap_candidates(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc


@router.post("/scopes/{scope_id}/imports/preview")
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


@router.post("/scopes/{scope_id}/imports/scan")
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


@router.post("/scopes/{scope_id}/imports/{batch_id}/process")
def process_import(scope_id: str, batch_id: str) -> dict:
    """Process a scanned batch, or retry its failed files; the batch must belong to the scope."""
    try:
        with _connection() as connection:
            return process_scoped_batch(connection, scope_id, batch_id, evidence_directory(database_path()))
    except ImportErrorDetail as exc:
        raise _http_error(exc, 409) from exc


@router.post("/scopes/{scope_id}/imports/{batch_id}/reread")
def reread_import(scope_id: str, batch_id: str) -> dict:
    """Read an unposted import's files again with the current importer, replacing its staged rows."""
    try:
        with _connection() as connection:
            return reread_scoped_batch(connection, scope_id, batch_id, evidence_directory(database_path()))
    except ImportErrorDetail as exc:
        raise _http_error(exc, 409) from exc


@router.post("/scopes/{scope_id}/imports/{batch_id}/exclude-non-transactions")
def exclude_import_non_transactions(scope_id: str, batch_id: str) -> dict:
    """Exclude every pending row of the import that is not a transaction; real transactions are never touched."""
    try:
        with _connection() as connection:
            return exclude_non_transactions(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/scopes/{scope_id}/imports/{batch_id}/exclude-duplicates")
def exclude_import_duplicate_rows(scope_id: str, batch_id: str) -> dict:
    """Exclude only pending rows exactly matched to another imported document in this scope."""
    try:
        with _connection() as connection:
            return exclude_duplicate_rows(connection, scope_id, batch_id)
    except ImportErrorDetail as exc:
        raise _http_error(exc, 404) from exc
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
