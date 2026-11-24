"""Vendor rules, the definitive rule check and the built-in merchant list."""

from __future__ import annotations

from fastapi import APIRouter

from accounting.api.common import (
    _category_error,
    _connection,
)
from accounting.api.schemas import (
    MerchantEntryRemove,
    MerchantEntrySave,
    MerchantEntryUpdate,
    MerchantListUpdate,
    RuleCreate,
    RulesTidy,
    RuleUpdate,
)
from accounting.categories import (
    CategoryError,
    create_rule,
    deactivate_rule,
    list_rules,
    stop_covered_rules,
    update_rule,
)
from accounting.merchant_list import list_state, remove_entry, save_entry, set_enabled, set_excluded
from accounting.rule_quality import check_rules, tidy_rules

router = APIRouter()


@router.get("/scopes/{scope_id}/rules/check")
def get_rules_check(scope_id: str) -> dict:
    """Definitive findings about the scope's vendor rules, each with its fix as before → after. Changes nothing."""
    try:
        with _connection() as connection:
            return {"scope_id": scope_id, "findings": check_rules(connection, scope_id)}
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.post("/scopes/{scope_id}/rules/tidy")
def post_rules_tidy(scope_id: str, request: RulesTidy) -> dict:
    """Apply the rule-check findings the user accepted, all or none."""
    try:
        with _connection() as connection:
            return tidy_rules(connection, scope_id, request.finding_ids)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.get("/scopes/{scope_id}/vendor-rules")
def get_vendor_rules(scope_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_rules(connection, scope_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.patch("/scopes/{scope_id}/vendor-rules/{rule_id}")
def repoint_vendor_rule(scope_id: str, rule_id: str, request: RuleUpdate) -> dict:
    try:
        with _connection() as connection:
            return update_rule(connection, scope_id, rule_id, request.category_id, request.match_text)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.post("/scopes/{scope_id}/vendor-rules/stop-covered")
def stop_covered_vendor_rules(scope_id: str) -> dict:
    """Stop rules a shorter rule already covers with the same category; nothing gets a different category."""
    try:
        with _connection() as connection:
            return stop_covered_rules(connection, scope_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.post("/scopes/{scope_id}/vendor-rules", status_code=201)
def add_vendor_rule(scope_id: str, request: RuleCreate) -> dict:
    try:
        with _connection() as connection:
            return create_rule(connection, scope_id, request.match_text, request.category_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.get("/scopes/{scope_id}/merchant-list")
def get_merchant_list(scope_id: str) -> dict:
    try:
        with _connection() as connection:
            return list_state(connection, scope_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.patch("/scopes/{scope_id}/merchant-list")
def change_merchant_list(scope_id: str, request: MerchantListUpdate) -> dict:
    try:
        with _connection() as connection:
            return set_enabled(connection, scope_id, request.enabled)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.patch("/scopes/{scope_id}/merchant-list/entry")
def change_merchant_entry(scope_id: str, request: MerchantEntryUpdate) -> dict:
    try:
        with _connection() as connection:
            return set_excluded(connection, scope_id, request.merchant_key, request.excluded)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.put("/scopes/{scope_id}/merchant-list/entries")
def save_merchant_entry(scope_id: str, request: MerchantEntrySave) -> dict:
    """Another category for a built-in merchant, or a merchant of the user's own, in this scope's list."""
    try:
        with _connection() as connection:
            return save_entry(connection, scope_id, request.merchant, request.category_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.post("/scopes/{scope_id}/merchant-list/entries/remove")
def remove_merchant_entry(scope_id: str, request: MerchantEntryRemove) -> dict:
    """Drop a merchant the user added, or reset a built-in merchant to its own category."""
    try:
        with _connection() as connection:
            return remove_entry(connection, scope_id, request.merchant)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.post("/scopes/{scope_id}/vendor-rules/{rule_id}/deactivate")
def retire_vendor_rule(scope_id: str, rule_id: str) -> dict:
    try:
        with _connection() as connection:
            return deactivate_rule(connection, scope_id, rule_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc
