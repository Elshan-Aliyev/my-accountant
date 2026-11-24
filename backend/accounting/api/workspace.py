"""The To do list."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from accounting.api.common import (
    _connection,
)
from accounting.todo import TodoError, todo

router = APIRouter()


@router.get("/scopes/{scope_id}/todo")
def get_todo(scope_id: str) -> dict:
    """What is waiting for the user in this scope (counts) and the getting-started steps. Changes nothing."""
    try:
        with _connection() as connection:
            return todo(connection, scope_id)
    except TodoError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
