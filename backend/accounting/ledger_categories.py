"""Changing the expense category of posted transactions, one or many at a time.

Only ``category_id`` (and ``updated_at``) of a posted transaction changes; its amounts, dates, tax and source stay
as posted. The whole request applies or nothing does: every transaction must belong to the scope, and the category
must be an active category of the same scope (or none, for uncategorized). Each changed transaction gets one
``transaction_category_changed`` audit event holding only IDs. With ``remember``, one vendor rule per merchant of
the changed transactions is saved so later imports get the same category; posted transactions never change
because of a rule.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from accounting.categories import CategoryError, _audit, merchant_key, require_active_category, save_rule

TRANSACTION_NOT_FOUND = "Transaction not found"
SCOPE_NOT_FOUND = "Scope not found"
REMEMBER_NEEDS_CATEGORY = "Choose a category to remember for future imports."


def set_transaction_category(connection: sqlite3.Connection, scope_id: str, transaction_ids: list[str],
                             category_id: str | None, remember: bool = False) -> dict[str, Any]:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise CategoryError(SCOPE_NOT_FOUND, 404)
    if remember and category_id is None:
        raise CategoryError(REMEMBER_NEEDS_CATEGORY, 422)
    if category_id is not None:
        require_active_category(connection, scope_id, category_id)
    wanted = list(dict.fromkeys(transaction_ids))
    rows: dict[str, sqlite3.Row] = {}
    for start in range(0, len(wanted), 500):
        chunk = wanted[start:start + 500]
        for row in connection.execute(
                f"SELECT id, description, category_id FROM transactions WHERE scope_id = ? AND id IN ({','.join('?' * len(chunk))})",
                (scope_id, *chunk)):
            rows[row["id"]] = row
    if len(rows) != len(wanted):
        raise CategoryError(TRANSACTION_NOT_FOUND, 404)
    changing = [rows[tx_id] for tx_id in wanted if rows[tx_id]["category_id"] != category_id]
    rule_keys = list(dict.fromkeys(key for key in (merchant_key(row["description"]) for row in changing) if key)) if remember else []
    try:
        for row in changing:
            connection.execute("UPDATE transactions SET category_id = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                               "WHERE id = ? AND scope_id = ?", (category_id, row["id"], scope_id))
            _audit(connection, "transaction_category_changed", "transaction", row["id"],
                   {"scope_id": scope_id, "category_id": category_id}, before={"category_id": row["category_id"]})
        for key in rule_keys:
            save_rule(connection, scope_id, key, category_id)
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return {"changed": len(changing), "unchanged": len(wanted) - len(changing), "rules_saved": len(rule_keys)}
