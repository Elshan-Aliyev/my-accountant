"""Scope-owned financial accounts (chequing, savings, credit card, cash, other).

An account belongs to exactly one accounting scope for its whole life: its scope cannot change. Unused accounts
may be deleted; accounts referenced by staged or posted transactions are deactivated instead so history remains
valid. Every lookup is resolved within the requested scope; an ID from another scope behaves exactly like one
that does not exist. An optional account number, as printed on statements, lets staged rows that carry the same
number be matched to the account; it is unique within a scope. Audit events record the scope, type, currency and
status, never the account name or number.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from accounting.db import ACCOUNT_TYPES, account_name_key, account_number_key

ACCOUNT_TYPE_LABELS = {
    "chequing": "Chequing",
    "savings": "Savings",
    "credit_card": "Credit card",
    "cash": "Cash",
    "other": "Other",
}
SUPPORTED_CURRENCIES = ("CAD", "USD", "EUR", "GBP", "AUD", "NZD", "JPY")  # matches the import parser
assert tuple(ACCOUNT_TYPE_LABELS) == ACCOUNT_TYPES

NOT_FOUND = "Account not found"
DUPLICATE_NAME = "An account with this name already exists in this accounting scope."
CURRENCY_LOCKED = "The currency of an account that is already in use cannot be changed."
DUPLICATE_NUMBER = "Another account in this accounting scope already has this account number."
DELETE_REFERENCED = "This account is referenced by staged or posted transactions and cannot be deleted. Deactivate it instead."


class AccountError(ValueError):
    """A safe, user-displayable account error with an HTTP-style status."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def clean_name(name: str) -> str:
    return " ".join(name.split())


def _payload(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "scope_id": row["scope_id"], "name": row["name"], "account_type": row["account_type"],
            "account_type_label": ACCOUNT_TYPE_LABELS[row["account_type"]], "currency": row["currency"],
            "account_number": row["account_number"], "is_active": bool(row["is_active"]), "created_at": row["created_at"], "updated_at": row["updated_at"]}


def _require_scope(connection: sqlite3.Connection, scope_id: str) -> None:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise AccountError(NOT_FOUND, 404)


def _row(connection: sqlite3.Connection, scope_id: str, account_id: str) -> sqlite3.Row:
    _require_scope(connection, scope_id)
    row = connection.execute("SELECT * FROM bank_accounts WHERE id = ? AND scope_id = ?", (account_id, scope_id)).fetchone()
    if row is None:
        raise AccountError(NOT_FOUND, 404)
    return row


def _audit(connection: sqlite3.Connection, action: str, account_id: str, after: dict[str, Any], before: dict[str, Any] | None = None) -> None:
    from accounting.imports import _audit as write_audit  # one audit writer for the whole service

    write_audit(connection, action, "bank_account", account_id, after, before)


def _name_taken(connection: sqlite3.Connection, scope_id: str, key: str, except_id: str | None = None) -> bool:
    return connection.execute(
        "SELECT 1 FROM bank_accounts WHERE scope_id = ? AND name_key = ? AND id IS NOT ?", (scope_id, key, except_id)
    ).fetchone() is not None


def _number_taken(connection: sqlite3.Connection, scope_id: str, key: str | None, except_id: str | None = None) -> bool:
    return key is not None and connection.execute(
        "SELECT 1 FROM bank_accounts WHERE scope_id = ? AND account_number_key = ? AND id IS NOT ?", (scope_id, key, except_id)
    ).fetchone() is not None


def clean_number(number: str | None) -> str | None:
    return None if number is None else " ".join(number.split())


def list_accounts(connection: sqlite3.Connection, scope_id: str) -> list[dict[str, Any]]:
    _require_scope(connection, scope_id)
    rows = connection.execute(
        "SELECT * FROM bank_accounts WHERE scope_id = ? ORDER BY is_active DESC, name_key, created_at", (scope_id,))
    return [_payload(row) for row in rows]


def get_account(connection: sqlite3.Connection, scope_id: str, account_id: str) -> dict[str, Any]:
    return _payload(_row(connection, scope_id, account_id))


def create_account(connection: sqlite3.Connection, scope_id: str, name: str, account_type: str, currency: str,
                   account_number: str | None = None) -> dict[str, Any]:
    _require_scope(connection, scope_id)
    name = clean_name(name)
    key = account_name_key(name)
    if _name_taken(connection, scope_id, key):
        raise AccountError(DUPLICATE_NAME, 409)
    number = clean_number(account_number)
    number_key = None if number is None else account_number_key(number)
    if _number_taken(connection, scope_id, number_key):
        raise AccountError(DUPLICATE_NUMBER, 409)
    account_id = str(uuid.uuid4())
    try:
        connection.execute(
            "INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency,account_number,account_number_key) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (account_id, scope_id, name, key, account_type, currency, number, number_key))
        _audit(connection, "account_created", account_id,
               {"scope_id": scope_id, "account_type": account_type, "currency": currency, "is_active": True})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return get_account(connection, scope_id, account_id)


def update_account(connection: sqlite3.Connection, scope_id: str, account_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Change name, type, currency and/or account number (None clears it). Unchanged values are ignored; no change writes nothing."""
    row = _row(connection, scope_id, account_id)
    updates: dict[str, Any] = {}
    if "name" in changes and clean_name(changes["name"]) != row["name"]:
        updates["name"] = clean_name(changes["name"])
    if "account_number" in changes and clean_number(changes["account_number"]) != row["account_number"]:
        updates["account_number"] = clean_number(changes["account_number"])
    for field in ("account_type", "currency"):
        if field in changes and changes[field] != row[field]:
            updates[field] = changes[field]
    if not updates:
        return _payload(row)
    if "name" in updates and _name_taken(connection, scope_id, account_name_key(updates["name"]), account_id):
        raise AccountError(DUPLICATE_NAME, 409)
    if "account_number" in updates:
        updates["account_number_key"] = None if updates["account_number"] is None else account_number_key(updates["account_number"])
        if _number_taken(connection, scope_id, updates["account_number_key"], account_id):
            raise AccountError(DUPLICATE_NUMBER, 409)
    if "currency" in updates and connection.execute(
            "SELECT 1 FROM transactions WHERE account_id = ? AND scope_id = ? LIMIT 1", (account_id, scope_id)).fetchone():
        raise AccountError(CURRENCY_LOCKED, 409)
    if "name" in updates:
        updates["name_key"] = account_name_key(updates["name"])
    assignments = ", ".join(f"{field} = ?" for field in updates)
    try:
        connection.execute(
            f"UPDATE bank_accounts SET {assignments}, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ? AND scope_id = ?",
            (*updates.values(), account_id, scope_id))
        visible = {field: updates[field] for field in ("account_type", "currency") if field in updates}
        _audit(connection, "account_updated", account_id,
               {"scope_id": scope_id, "changed_fields": sorted(f for f in updates if f not in ("name_key", "account_number_key")), **visible},
               before={field: row[field] for field in visible})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return get_account(connection, scope_id, account_id)


def deactivate_account(connection: sqlite3.Connection, scope_id: str, account_id: str) -> dict[str, Any]:
    """Mark an account inactive. Existing references are untouched; repeating it changes nothing."""
    row = _row(connection, scope_id, account_id)
    if not row["is_active"]:
        return _payload(row)
    try:
        connection.execute(
            "UPDATE bank_accounts SET is_active = 0, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ? AND scope_id = ?",
            (account_id, scope_id))
        _audit(connection, "account_deactivated", account_id, {"scope_id": scope_id, "is_active": False}, before={"is_active": True})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return get_account(connection, scope_id, account_id)


def delete_account(connection: sqlite3.Connection, scope_id: str, account_id: str) -> dict[str, Any]:
    """Permanently remove an account only when no staged or posted transaction references it."""
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = _row(connection, scope_id, account_id)
        referenced = connection.execute(
            "SELECT EXISTS(SELECT 1 FROM transactions WHERE account_id=? AND scope_id=?) "
            "OR EXISTS(SELECT 1 FROM import_record_reviews WHERE account_id=? AND scope_id=?)",
            (account_id, scope_id, account_id, scope_id),
        ).fetchone()[0]
        if referenced:
            raise AccountError(DELETE_REFERENCED, 409)
        connection.execute("DELETE FROM bank_accounts WHERE id=? AND scope_id=?", (account_id, scope_id))
        _audit(connection, "account_deleted", account_id,
               {"scope_id": scope_id, "deleted": True},
               before={"account_type": row["account_type"], "currency": row["currency"], "is_active": bool(row["is_active"])})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return {"id": account_id, "scope_id": scope_id, "deleted": True}
