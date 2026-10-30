"""Saving category changes to posted transactions, any number at once, each with its own category.

Only ``category_id`` (and ``updated_at``) of a posted transaction changes; its amounts, dates, tax and source stay
as posted. A save applies entirely or not at all: every transaction must belong to the scope, appear once, and
each category must be an active category of the same scope (or none, for uncategorized). Each changed transaction
gets one ``transaction_category_changed`` audit event holding only IDs. With ``remember``, one vendor rule per
merchant of the changed transactions is saved so later imports get the same category; a merchant is skipped
when its transactions were given different categories, or none. Posted transactions never change because of a rule.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from accounting.categories import CategoryError, _audit, merchant_key, require_active_category, save_rule

TRANSACTION_NOT_FOUND = "Transaction not found"
SCOPE_NOT_FOUND = "Scope not found"
DUPLICATE_TRANSACTION = "Each transaction can be changed only once per save."


def save_transaction_categories(connection: sqlite3.Connection, scope_id: str, changes: list[tuple[str, str | None]],
                                remember: bool = False) -> dict[str, Any]:
    """``changes`` is (transaction ID, category ID or None) pairs."""
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise CategoryError(SCOPE_NOT_FOUND, 404)
    wanted = dict(changes)
    if len(wanted) != len(changes):
        raise CategoryError(DUPLICATE_TRANSACTION, 422)
    for category_id in {category_id for category_id in wanted.values() if category_id is not None}:
        require_active_category(connection, scope_id, category_id)
    ids = list(wanted)
    rows: dict[str, sqlite3.Row] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        for row in connection.execute(
                f"SELECT id, description, category_id FROM transactions WHERE scope_id = ? AND id IN ({','.join('?' * len(chunk))})",
                (scope_id, *chunk)):
            rows[row["id"]] = row
    if len(rows) != len(ids):
        raise CategoryError(TRANSACTION_NOT_FOUND, 404)
    changing = [rows[tx_id] for tx_id in ids if rows[tx_id]["category_id"] != wanted[tx_id]]
    rules: dict[str, str | None] = {}
    if remember:
        for row in changing:
            key = merchant_key(row["description"])
            if key:
                category_id = wanted[row["id"]]
                rules[key] = category_id if rules.get(key, category_id) == category_id else None
    rules = {key: category_id for key, category_id in rules.items() if category_id is not None}
    try:
        for row in changing:
            category_id = wanted[row["id"]]
            connection.execute("UPDATE transactions SET category_id = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                               "WHERE id = ? AND scope_id = ?", (category_id, row["id"], scope_id))
            _audit(connection, "transaction_category_changed", "transaction", row["id"],
                   {"scope_id": scope_id, "category_id": category_id}, before={"category_id": row["category_id"]})
        for key, category_id in rules.items():
            save_rule(connection, scope_id, key, category_id)
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return {"changed": len(changing), "unchanged": len(ids) - len(changing), "rules_saved": len(rules)}
