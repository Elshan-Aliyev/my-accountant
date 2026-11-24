"""Bank and card accounts."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from accounting.accounts import (
    AccountError,
    create_account,
    deactivate_account,
    delete_account,
    get_account,
    list_accounts,
    update_account,
)
from accounting.api.common import (
    _connection,
)
from accounting.api.schemas import (
    AccountCreate,
    AccountUpdate,
)

router = APIRouter()


@router.get("/scopes/{scope_id}/accounts")
def get_accounts(scope_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_accounts(connection, scope_id)
    except AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.get("/scopes/{scope_id}/accounts/{account_id}")
def get_one_account(scope_id: str, account_id: str) -> dict:
    try:
        with _connection() as connection:
            return get_account(connection, scope_id, account_id)
    except AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.post("/scopes/{scope_id}/accounts", status_code=201)
def register_account(scope_id: str, request: AccountCreate) -> dict:
    try:
        with _connection() as connection:
            return create_account(connection, scope_id, request.name, request.account_type, request.currency, request.account_number)
    except AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.patch("/scopes/{scope_id}/accounts/{account_id}")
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


@router.post("/scopes/{scope_id}/accounts/{account_id}/deactivate")
def deactivate(scope_id: str, account_id: str) -> dict:
    try:
        with _connection() as connection:
            return deactivate_account(connection, scope_id, account_id)
    except AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.delete("/scopes/{scope_id}/accounts/{account_id}")
def remove_account(scope_id: str, account_id: str) -> dict:
    try:
        with _connection() as connection:
            return delete_account(connection, scope_id, account_id)
    except AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
