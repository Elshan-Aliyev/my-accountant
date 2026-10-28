"""Scope-owned expense categories and exact vendor rules.

A category belongs to one accounting scope for its whole life and is deactivated, never deleted. A vendor rule
maps one normalized description (whitespace collapsed, case folded: the same normalization as duplicate
matching) to one category of the same scope. Rules only suggest: a row's own category choice always wins, a
rule applies only while both it and its category are active, and nothing is posted because of a rule.
Audit events record IDs and status, never category names or descriptions.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from typing import Any

from accounting.db import account_name_key

NOT_FOUND = "Category not found"
RULE_NOT_FOUND = "Vendor rule not found"
DUPLICATE_NAME = "A category with this name already exists in this accounting scope."


class CategoryError(ValueError):
    """A safe, user-displayable category or rule error with an HTTP-style status."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def match_key(description: str | None) -> str:
    """The exact-match key of a description for vendor rules ('' when there is nothing to match)."""
    return re.sub(r"\s+", " ", (description or "").strip()).casefold()


def _audit(connection: sqlite3.Connection, action: str, entity_type: str, entity_id: str, after: dict[str, Any],
           before: dict[str, Any] | None = None) -> None:
    from accounting.imports import _audit as write_audit  # one audit writer for the whole service

    write_audit(connection, action, entity_type, entity_id, after, before)


def _require_scope(connection: sqlite3.Connection, scope_id: str, message: str = NOT_FOUND) -> None:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise CategoryError(message, 404)


def _payload(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "scope_id": row["scope_id"], "name": row["name"], "is_active": bool(row["is_active"])}


def _row(connection: sqlite3.Connection, scope_id: str, category_id: str) -> sqlite3.Row:
    _require_scope(connection, scope_id)
    row = connection.execute("SELECT * FROM expense_categories WHERE id = ? AND scope_id = ?", (category_id, scope_id)).fetchone()
    if row is None:
        raise CategoryError(NOT_FOUND, 404)
    return row


def _name_taken(connection: sqlite3.Connection, scope_id: str, key: str, except_id: str | None = None) -> bool:
    return connection.execute("SELECT 1 FROM expense_categories WHERE scope_id = ? AND name_key = ? AND id IS NOT ?",
                              (scope_id, key, except_id)).fetchone() is not None


def _write(connection: sqlite3.Connection, statements) -> None:
    try:
        statements()
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def list_categories(connection: sqlite3.Connection, scope_id: str) -> list[dict[str, Any]]:
    _require_scope(connection, scope_id)
    return [_payload(row) for row in connection.execute(
        "SELECT * FROM expense_categories WHERE scope_id = ? ORDER BY is_active DESC, name_key", (scope_id,))]


def create_category(connection: sqlite3.Connection, scope_id: str, name: str) -> dict[str, Any]:
    _require_scope(connection, scope_id)
    name = " ".join(name.split())
    key = account_name_key(name)
    if _name_taken(connection, scope_id, key):
        raise CategoryError(DUPLICATE_NAME, 409)
    category_id = str(uuid.uuid4())

    def insert():
        connection.execute("INSERT INTO expense_categories(id, scope_id, name, name_key) VALUES (?,?,?,?)", (category_id, scope_id, name, key))
        _audit(connection, "category_created", "expense_category", category_id, {"scope_id": scope_id, "is_active": True})

    _write(connection, insert)
    return _payload(_row(connection, scope_id, category_id))


def rename_category(connection: sqlite3.Connection, scope_id: str, category_id: str, name: str) -> dict[str, Any]:
    row = _row(connection, scope_id, category_id)
    name = " ".join(name.split())
    if name == row["name"]:
        return _payload(row)
    key = account_name_key(name)
    if _name_taken(connection, scope_id, key, category_id):
        raise CategoryError(DUPLICATE_NAME, 409)

    def update():
        connection.execute("UPDATE expense_categories SET name = ?, name_key = ? WHERE id = ? AND scope_id = ?", (name, key, category_id, scope_id))
        _audit(connection, "category_updated", "expense_category", category_id, {"scope_id": scope_id, "changed_fields": ["name"]})

    _write(connection, update)
    return _payload(_row(connection, scope_id, category_id))


def deactivate_category(connection: sqlite3.Connection, scope_id: str, category_id: str) -> dict[str, Any]:
    """Inactive categories cannot be chosen; rules pointing at them stop applying; posted history keeps its category."""
    row = _row(connection, scope_id, category_id)
    if not row["is_active"]:
        return _payload(row)

    def update():
        connection.execute("UPDATE expense_categories SET is_active = 0 WHERE id = ? AND scope_id = ?", (category_id, scope_id))
        _audit(connection, "category_deactivated", "expense_category", category_id, {"scope_id": scope_id, "is_active": False},
               before={"is_active": True})

    _write(connection, update)
    return _payload(_row(connection, scope_id, category_id))


def require_active_category(connection: sqlite3.Connection, scope_id: str, category_id: str) -> None:
    """For assignment: another scope's or an unknown category is not found; an inactive one is refused (409)."""
    row = connection.execute("SELECT is_active FROM expense_categories WHERE id = ? AND scope_id = ?", (category_id, scope_id)).fetchone()
    if row is None:
        raise CategoryError(NOT_FOUND, 404)
    if not row["is_active"]:
        raise CategoryError("This category is inactive. Choose an active category.", 409)


# --- vendor rules -----------------------------------------------------------------------------------------

def active_rules(connection: sqlite3.Connection, scope_id: str) -> dict[str, dict[str, Any]]:
    """match_key -> rule, for rules that currently apply (rule and category both active)."""
    return {row["match_key"]: {"rule_id": row["id"], "category_id": row["category_id"], "category_name": row["name"]}
            for row in connection.execute(
                "SELECT r.id, r.match_key, r.category_id, c.name FROM vendor_rules r JOIN expense_categories c "
                "ON c.id = r.category_id AND c.scope_id = r.scope_id WHERE r.scope_id = ? AND r.is_active = 1 AND c.is_active = 1",
                (scope_id,))}


def _rule_payload(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "scope_id": row["scope_id"], "match_text": row["match_key"], "category_id": row["category_id"],
            "category_name": row["name"], "category_active": bool(row["category_active"]), "is_active": bool(row["is_active"]),
            "updated_at": row["updated_at"]}


_RULES = ("SELECT r.*, c.name, c.is_active AS category_active FROM vendor_rules r JOIN expense_categories c "
          "ON c.id = r.category_id AND c.scope_id = r.scope_id ")


def list_rules(connection: sqlite3.Connection, scope_id: str) -> list[dict[str, Any]]:
    _require_scope(connection, scope_id, RULE_NOT_FOUND)
    return [_rule_payload(row) for row in connection.execute(_RULES + "WHERE r.scope_id = ? ORDER BY r.is_active DESC, r.match_key", (scope_id,))]


def save_rule(connection: sqlite3.Connection, scope_id: str, key: str, category_id: str) -> str:
    """Create or repoint the active rule for ``key`` inside the caller's transaction. Returns the rule ID."""
    existing = connection.execute("SELECT id, category_id FROM vendor_rules WHERE scope_id = ? AND match_key = ? AND is_active = 1",
                                  (scope_id, key)).fetchone()
    if existing and existing["category_id"] == category_id:
        return existing["id"]
    if existing:
        connection.execute("UPDATE vendor_rules SET category_id = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?",
                           (category_id, existing["id"]))
        rule_id = existing["id"]
    else:
        rule_id = str(uuid.uuid4())
        connection.execute("INSERT INTO vendor_rules(id, scope_id, match_key, category_id) VALUES (?,?,?,?)", (rule_id, scope_id, key, category_id))
    _audit(connection, "vendor_rule_saved", "vendor_rule", rule_id, {"scope_id": scope_id, "category_id": category_id, "is_active": True},
           before={"category_id": existing["category_id"]} if existing else None)
    return rule_id


def deactivate_rule(connection: sqlite3.Connection, scope_id: str, rule_id: str) -> dict[str, Any]:
    _require_scope(connection, scope_id, RULE_NOT_FOUND)
    row = connection.execute(_RULES + "WHERE r.id = ? AND r.scope_id = ?", (rule_id, scope_id)).fetchone()
    if row is None:
        raise CategoryError(RULE_NOT_FOUND, 404)
    if row["is_active"]:
        def update():
            connection.execute("UPDATE vendor_rules SET is_active = 0, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?", (rule_id,))
            _audit(connection, "vendor_rule_deactivated", "vendor_rule", rule_id, {"scope_id": scope_id, "is_active": False},
                   before={"is_active": True})

        _write(connection, update)
        row = connection.execute(_RULES + "WHERE r.id = ?", (rule_id,)).fetchone()
    return _rule_payload(row)
