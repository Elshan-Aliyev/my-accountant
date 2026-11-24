"""The AI rule check with a local model (Ollama on 127.0.0.1)."""

from __future__ import annotations

from fastapi import APIRouter

from accounting import ai_check
from accounting.api.common import (
    _ai_call,
    database_path,
)
from accounting.api.schemas import (
    AiRun,
    AiSuggestionIds,
)

router = APIRouter()


@router.get("/ai/models")
def get_ai_models() -> dict:
    """Models installed in the local Ollama on this computer, and the one to use by default."""
    return _ai_call(ai_check.models_state)


@router.get("/scopes/{scope_id}/ai-check")
def get_ai_check(scope_id: str) -> dict:
    """The latest AI check run (with progress), its pending suggestions, and the patterns learned from accepted ones."""
    return _ai_call(ai_check.state, scope_id)


@router.post("/scopes/{scope_id}/ai-check/run", status_code=202)
def post_ai_check_run(scope_id: str, request: AiRun) -> dict:
    """Start an AI check in the background with a local model. Poll GET .../ai-check for progress."""
    return _ai_call(lambda connection: ai_check.start_run(connection, str(database_path()), scope_id, request.model))


@router.post("/scopes/{scope_id}/ai-check/apply")
def post_ai_check_apply(scope_id: str, request: AiSuggestionIds) -> dict:
    """Apply accepted AI suggestions, all or none; what they teach is counted toward definitive checks."""
    return _ai_call(ai_check.apply_suggestions, scope_id, request.suggestion_ids)


@router.post("/scopes/{scope_id}/ai-check/reject")
def post_ai_check_reject(scope_id: str, request: AiSuggestionIds) -> dict:
    """Reject AI suggestions so they are not suggested again."""
    return _ai_call(ai_check.reject_suggestions, scope_id, request.suggestion_ids)
