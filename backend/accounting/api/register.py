"""The register of posted transactions: list, filter, edit, categorize, remove and restore, duplicates."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from accounting.api.common import (
    _category_error,
    _connection,
    _duplicate_call,
    register_query,
)
from accounting.api.schemas import (
    TransactionCategorySave,
    TransactionEdit,
    TransactionIds,
)
from accounting.categories import (
    CategoryError,
)
from accounting.duplicates import dismiss_group, find_duplicates, remove_transactions, restore_transactions
from accounting.ledger_categories import rule_matches, save_transaction_categories
from accounting.register import MAX_PAGE_SIZE, RegisterError, RegisterQuery, list_transactions, matching_ids
from accounting.transaction_edits import EditError, edit_transaction

router = APIRouter()


@router.get("/scopes/{scope_id}/transactions")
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


@router.get("/scopes/{scope_id}/transactions/ids")
def get_matching_ids(scope_id: str, query: RegisterQuery = Depends(register_query)) -> dict:
    """Every transaction matching the register filters, so a change can cover all matches and a selection can be totalled."""
    try:
        with _connection() as connection:
            return matching_ids(connection, scope_id, query)
    except RegisterError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/scopes/{scope_id}/transactions/category")
def save_transaction_category_changes(scope_id: str, request: TransactionCategorySave) -> dict:
    """Save category changes to posted transactions, all or none; nothing else about them changes."""
    try:
        with _connection() as connection:
            changes = [(change.transaction_id, change.category_id) for change in request.changes]
            return save_transaction_categories(connection, scope_id, changes, request.remember, request.apply_to_uncategorized)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.get("/scopes/{scope_id}/duplicates")
def get_duplicates(scope_id: str) -> dict:
    """Groups of posted transactions that look like the same transaction posted twice. Changes nothing."""
    return _duplicate_call(find_duplicates, scope_id)


@router.post("/scopes/{scope_id}/duplicates/dismiss")
def post_duplicates_dismiss(scope_id: str, request: TransactionIds) -> dict:
    """Record that these transactions are not duplicates, so they are not suggested together again."""
    return _duplicate_call(dismiss_group, scope_id, request.transaction_ids)


@router.post("/scopes/{scope_id}/transactions/remove")
def post_remove_transactions(scope_id: str, request: TransactionIds) -> dict:
    """Remove duplicate copies from the ledger (kept in history, can be restored). All or none."""
    return _duplicate_call(remove_transactions, scope_id, request.transaction_ids)


@router.post("/scopes/{scope_id}/transactions/restore")
def post_restore_transactions(scope_id: str, request: TransactionIds) -> dict:
    """Put removed transactions back in the ledger. All or none."""
    return _duplicate_call(restore_transactions, scope_id, request.transaction_ids)


@router.patch("/scopes/{scope_id}/transactions/{transaction_id}")
def patch_transaction(scope_id: str, transaction_id: str, request: TransactionEdit) -> dict:
    """Correct one posted transaction, flag it for review, or mark it business or personal. All or nothing."""
    try:
        with _connection() as connection:
            return edit_transaction(connection, scope_id, transaction_id, request.model_dump(exclude_unset=True))
    except EditError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.get("/scopes/{scope_id}/transactions/rule-matches")
def get_rule_matches(scope_id: str) -> dict:
    """Uncategorized posted transactions that an active vendor rule covers, with the rule's category. Changes nothing."""
    try:
        with _connection() as connection:
            return rule_matches(connection, scope_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc
