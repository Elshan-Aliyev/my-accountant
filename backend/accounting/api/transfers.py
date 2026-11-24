"""Transfers between the user's own accounts."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from accounting.api.common import _connection
from accounting.api.schemas import TransferPair
from accounting.transfers import TransferError, decide, list_transfers, undo

router = APIRouter()


def _decide(scope_id: str, request: TransferPair, status: str) -> dict:
    try:
        with _connection() as connection:
            return decide(connection, scope_id, request.out_transaction_id, request.in_transaction_id, status)
    except TransferError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.get("/scopes/{scope_id}/transfers")
def get_transfers(scope_id: str) -> dict:
    """Transfer candidates (suggestions only) and the user's confirmed and dismissed decisions."""
    try:
        with _connection() as connection:
            return list_transfers(connection, scope_id)
    except TransferError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.post("/scopes/{scope_id}/transfers", status_code=201)
def confirm_transfer(scope_id: str, request: TransferPair) -> dict:
    """Confirm that a current candidate pair is one transfer. Posted transactions are not changed."""
    return _decide(scope_id, request, "confirmed")


@router.post("/scopes/{scope_id}/transfers/dismissals", status_code=201)
def dismiss_transfer(scope_id: str, request: TransferPair) -> dict:
    """Record that a candidate pair is not a transfer, so it is no longer suggested."""
    return _decide(scope_id, request, "dismissed")


@router.post("/scopes/{scope_id}/transfers/{link_id}/undo")
def undo_transfer(scope_id: str, link_id: str) -> dict:
    try:
        with _connection() as connection:
            return undo(connection, scope_id, link_id)
    except TransferError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
