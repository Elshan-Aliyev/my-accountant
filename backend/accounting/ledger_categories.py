"""Saving category changes to posted transactions, any number at once, each with its own category.

Only ``category_id``, ``category_source`` (and ``updated_at``) of a posted transaction change; its amounts, dates, tax and source stay
as posted. A save applies entirely or not at all: every transaction must belong to the scope, appear once, and
each category must be an active category of the same scope (or none, for uncategorized). Each changed transaction
gets one ``transaction_category_changed`` audit event holding only IDs.

Merchants: the changed transactions are grouped by merchant key (see ``categories.merchant_key``). A merchant
counts only when all of its changed transactions were given the same category (not uncategorized).
- With ``remember``, one vendor rule per such merchant is saved so later imports get the same category.
- With ``apply_to_uncategorized``, every other posted, uncategorized transaction of such a merchant (matched like
  a rule: exact description first, then merchant key) gets that category in the same save. Categorized ones are
  never touched. Those count as rule-set (``category_source`` ``rule``); the ones the user chose count as ``user``.

A rule never changes posted transactions by itself: ``rule_matches`` only lists the uncategorized posted
transactions the active rules cover, so the user can review them and save.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from accounting.categories import CategoryError, _audit, active_rules, match_key, merchant_key, remember_rule, require_active_category, rule_for

TRANSACTION_NOT_FOUND = "Transaction not found"
SCOPE_NOT_FOUND = "Scope not found"
DUPLICATE_TRANSACTION = "Each transaction can be changed only once per save."
_UNCATEGORIZED = ("SELECT id, description, original_currency, withdrawal_hst_minor, deposit_hst_minor FROM transactions "
                  "WHERE scope_id = ? AND category_id IS NULL AND removed_at IS NULL ORDER BY transaction_date DESC, rowid DESC")


def _require_scope(connection: sqlite3.Connection, scope_id: str) -> None:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise CategoryError(SCOPE_NOT_FOUND, 404)


def _merchant_categories(rows: list[sqlite3.Row], wanted: dict[str, str | None]) -> dict[str, str]:
    """merchant key -> category, for merchants whose changed rows all got the same category."""
    merchants: dict[str, str | None] = {}
    for row in rows:
        key = merchant_key(row["description"])
        if key:
            category_id = wanted[row["id"]]
            merchants[key] = category_id if merchants.get(key, category_id) == category_id else None
    return {key: category_id for key, category_id in merchants.items() if category_id is not None}


def save_transaction_categories(connection: sqlite3.Connection, scope_id: str, changes: list[tuple[str, str | None]],
                                remember: bool = False, apply_to_uncategorized: bool = False) -> dict[str, Any]:
    """``changes`` is (transaction ID, category ID or None) pairs."""
    _require_scope(connection, scope_id)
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
                f"SELECT id, description, category_id FROM transactions WHERE scope_id = ? AND removed_at IS NULL AND id IN ({','.join('?' * len(chunk))})",
                (scope_id, *chunk)):
            rows[row["id"]] = row
    if len(rows) != len(ids):
        raise CategoryError(TRANSACTION_NOT_FOUND, 404)
    changing = [rows[tx_id] for tx_id in ids if rows[tx_id]["category_id"] != wanted[tx_id]]
    merchants = _merchant_categories(changing, wanted) if remember or apply_to_uncategorized else {}
    also: list[tuple[str, str]] = []
    if apply_to_uncategorized and merchants:
        targets = {key: {"category_id": category_id} for key, category_id in merchants.items()}
        for row in connection.execute(_UNCATEGORIZED, (scope_id,)):
            if row["id"] not in wanted and (match := rule_for(targets, row["description"])):
                also.append((row["id"], match["category_id"]))
    try:
        for tx_id, before, category_id, source in [(row["id"], row["category_id"], wanted[row["id"]], "user") for row in changing] + [
                (tx_id, None, category_id, "rule") for tx_id, category_id in also]:
            connection.execute("UPDATE transactions SET category_id = ?, category_source = ?, "
                               "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ? AND scope_id = ?",
                               (category_id, source if category_id else None, tx_id, scope_id))
            _audit(connection, "transaction_category_changed", "transaction", tx_id,
                   {"scope_id": scope_id, "category_id": category_id}, before={"category_id": before})
        saved = 0
        if remember:
            for key, category_id in merchants.items():
                saved += remember_rule(connection, scope_id, key, category_id) is not None
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return {"changed": len(changing), "unchanged": len(ids) - len(changing), "rules_saved": saved,
            "also_applied": len(also)}


def rule_matches(connection: sqlite3.Connection, scope_id: str) -> dict[str, Any]:
    """Posted, uncategorized transactions an active vendor rule (with an active category) covers, with that category."""
    _require_scope(connection, scope_id)
    rules = active_rules(connection, scope_id)
    items = []
    if rules:
        for row in connection.execute(_UNCATEGORIZED, (scope_id,)):
            if match_key(row["description"]) and (rule := rule_for(rules, row["description"])):
                items.append({"id": row["id"], "category_id": rule["category_id"], "currency": row["original_currency"],
                              "withdrawal_minor": row["withdrawal_hst_minor"], "deposit_minor": row["deposit_hst_minor"]})
    return {"scope_id": scope_id, "total": len(items), "items": items}
