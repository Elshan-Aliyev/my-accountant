"""Read-only, scope-isolated 12-column transaction register over the posted ledger (``transactions``).

Values are returned exactly as stored: amounts are integer minor units in the row's currency, and NULL stays
NULL (an unknown amount is never shown as 0). Nothing is computed here, so undetermined tax stays undetermined.

Order: newest date first, then most recently posted first (rowid), which the ``(scope_id, transaction_date)``
index serves directly, since index entries carry the rowid. The page's rowids are chosen on that index
first, so only the requested rows are read and deep pages do not read skipped rows.

Filters: ``search`` keeps rows whose description contains the text, ignoring case (plain text, no wildcards);
``category`` is a category ID, or ``none`` for uncategorized rows. ``matching_ids`` lists every match, so a
change can be applied to all of them and not only to the page on screen.
"""

from __future__ import annotations

import sqlite3
from typing import Any

REGISTER_COLUMNS = (
    "Date", "Payment Source", "Description", "Expense Category", "Tax category", "Withdrawal (HST)", "Deposit (HST)",
    "Withdrawal (-HST)", "Deposit (-HST)", "HST Amount $", "HST", "Net Amount",
)
NOT_FOUND = "Scope not found"
MAX_PAGE_SIZE = 200
MAX_MATCHING_IDS = 10000
UNCATEGORIZED = "none"

_PAGE = (
    "SELECT t.id, t.category_id, t.transaction_date, t.payment_source, t.description, c.name AS expense_category, t.tax_category, "
    "t.withdrawal_hst_minor, t.deposit_hst_minor, t.withdrawal_ex_hst_minor, t.deposit_ex_hst_minor, t.hst_amount_minor, "
    "t.hst_treatment, t.net_amount_minor, t.original_currency AS currency, t.account_id, a.name AS account_name, t.source_record_id "
    "FROM (SELECT rowid AS rid FROM transactions WHERE scope_id = ?{where} ORDER BY transaction_date DESC, rowid DESC LIMIT ? OFFSET ?) page "
    "JOIN transactions t ON t.rowid = page.rid "
    "LEFT JOIN expense_categories c ON c.id = t.category_id AND c.scope_id = t.scope_id "
    "LEFT JOIN bank_accounts a ON a.id = t.account_id AND a.scope_id = t.scope_id "
    "ORDER BY t.transaction_date DESC, t.rowid DESC"
)
_CELLS = ("transaction_date", "payment_source", "description", "expense_category", "tax_category", "withdrawal_hst_minor",
          "deposit_hst_minor", "withdrawal_ex_hst_minor", "deposit_ex_hst_minor", "hst_amount_minor", "hst_treatment",
          "net_amount_minor")


class RegisterError(LookupError):
    """The scope does not exist (HTTP 404)."""


def _filters(connection: sqlite3.Connection, search: str | None, category: str | None) -> tuple[str, list[Any]]:
    """The extra WHERE text and its parameters for the optional filters."""
    where, params = "", []
    if search and search.strip():
        connection.create_function("casefold", 1, lambda text: text.casefold() if isinstance(text, str) else text, deterministic=True)
        where += " AND instr(casefold(description), ?) > 0"
        params.append(search.strip().casefold())
    if category == UNCATEGORIZED:
        where += " AND category_id IS NULL"
    elif category:
        where += " AND category_id = ?"
        params.append(category)
    return where, params


def _require_scope(connection: sqlite3.Connection, scope_id: str) -> None:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise RegisterError(NOT_FOUND)


def list_transactions(connection: sqlite3.Connection, scope_id: str, page: int = 1, page_size: int = 50,
                      search: str | None = None, category: str | None = None) -> dict[str, Any]:
    """One page of the scope's register. ``cells`` follows ``REGISTER_COLUMNS`` exactly."""
    if not 1 <= page_size <= MAX_PAGE_SIZE or page < 1:
        raise ValueError("invalid page")
    _require_scope(connection, scope_id)
    where, params = _filters(connection, search, category)
    total = connection.execute(f"SELECT COUNT(*) FROM transactions WHERE scope_id = ?{where}", (scope_id, *params)).fetchone()[0]
    rows = connection.execute(_PAGE.format(where=where), (scope_id, *params, page_size, (page - 1) * page_size)).fetchall()
    return {
        "scope_id": scope_id, "columns": list(REGISTER_COLUMNS), "page": page, "page_size": page_size, "total": total,
        "items": [{"id": row["id"], "cells": [row[name] for name in _CELLS], "currency": row["currency"],
                   "category_id": row["category_id"], "account_id": row["account_id"], "account_name": row["account_name"],
                   "source_record_id": row["source_record_id"]} for row in rows],
    }


def matching_ids(connection: sqlite3.Connection, scope_id: str, search: str | None = None, category: str | None = None) -> dict[str, Any]:
    """Every matching transaction ID in register order (at most ``MAX_MATCHING_IDS``) with its current category ID
    (``categories``, same order), and the full match count."""
    _require_scope(connection, scope_id)
    where, params = _filters(connection, search, category)
    rows = connection.execute(
        f"SELECT id, category_id FROM transactions WHERE scope_id = ?{where} ORDER BY transaction_date DESC, rowid DESC LIMIT ?",
        (scope_id, *params, MAX_MATCHING_IDS + 1)).fetchall()
    total = len(rows) if len(rows) <= MAX_MATCHING_IDS else connection.execute(
        f"SELECT COUNT(*) FROM transactions WHERE scope_id = ?{where}", (scope_id, *params)).fetchone()[0]
    rows = rows[:MAX_MATCHING_IDS]
    return {"scope_id": scope_id, "total": total, "ids": [row[0] for row in rows], "categories": [row[1] for row in rows]}
