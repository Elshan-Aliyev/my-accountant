"""Scope-isolated 12-column transaction register over the posted ledger (``transactions``).

Values are returned exactly as stored: amounts are integer minor units in the row's currency, and NULL stays
NULL (an unknown amount is never shown as 0). Nothing is computed here, so undetermined tax stays undetermined.

Default order: newest date first, then most recently posted first (rowid). Any other sort keeps rowid as the
last key, in the same direction, so pages are stable.

Filters (all optional, combined with AND), like a spreadsheet's column filters:
- ``search``: the description contains the text, ignoring case (plain text, no wildcards); when the text looks
  like an amount ("45.20", "$1,800.00"), rows whose amount as shown contains it match too;
- ``category``: a category ID, or ``none`` for uncategorized rows; ``account``: an account ID;
- ``date_from`` / ``date_to``: inclusive ISO dates; ``direction``: ``out`` (withdrawals) or ``in`` (deposits);
- ``amount_min`` / ``amount_max``: inclusive, in minor units, on the amount whichever its direction;
- ``removed``: the removed transactions instead of the ledger (removed ones are otherwise left out);
- ``flagged``: only rows flagged for review; ``use``: ``business`` or ``personal`` (a row without its own
  choice counts as the scope's type).

Each row also says where its category came from (``category_source``: user, rule, builtin or None), its
business/personal use, its review flag, and, once edited, its values as posted (``as_posted``).

``totals`` covers every match, per currency, not just the page. ``matching_ids`` lists every match with its
category and amounts, so a change can be applied to all of them and a selection can be totalled.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Any

REGISTER_COLUMNS = (
    "Date", "Payment Source", "Description", "Expense Category", "Tax category", "Withdrawal (HST)", "Deposit (HST)",
    "Withdrawal (-HST)", "Deposit (-HST)", "HST Amount $", "HST", "Net Amount",
)
NOT_FOUND = "Scope not found"
MAX_PAGE_SIZE = 1000
MAX_MATCHING_IDS = 10000
UNCATEGORIZED = "none"
_AMOUNT = "COALESCE(NULLIF(t.withdrawal_hst_minor, 0), t.deposit_hst_minor)"
SORTS = {
    "date": "t.transaction_date", "source": "casefold(t.payment_source)", "description": "casefold(t.description)",
    "category": "casefold(c.name)", "withdrawal": "t.withdrawal_hst_minor", "deposit": "t.deposit_hst_minor",
}
_AMOUNT_TEXT = re.compile(r"\d+(\.\d{0,2})?|\.\d{1,2}")
_FROM = ("FROM transactions t LEFT JOIN expense_categories c ON c.id = t.category_id AND c.scope_id = t.scope_id "
         "WHERE t.scope_id = ?")

_PAGE = (
    "SELECT t.id, t.category_id, t.transaction_date, t.payment_source, t.description, c.name AS expense_category, t.tax_category, "
    "t.withdrawal_hst_minor, t.deposit_hst_minor, t.withdrawal_ex_hst_minor, t.deposit_ex_hst_minor, t.hst_amount_minor, "
    "t.hst_treatment, t.net_amount_minor, t.original_currency AS currency, t.account_id, a.name AS account_name, t.source_record_id, "
    "t.category_source, t.use_type, t.flagged, t.flag_note, t.edited_at, t.posted_date, t.posted_description, t.posted_amount_minor, "
    "t.posted_direction, t.original_amount_kind "
    "FROM (SELECT t.rowid AS rid, ROW_NUMBER() OVER (ORDER BY {order}) AS position {from_where} ORDER BY {order} LIMIT ? OFFSET ?) page "
    "JOIN transactions t ON t.rowid = page.rid "
    "LEFT JOIN expense_categories c ON c.id = t.category_id AND c.scope_id = t.scope_id "
    "LEFT JOIN bank_accounts a ON a.id = t.account_id AND a.scope_id = t.scope_id "
    "ORDER BY page.position"
)
_CELLS = ("transaction_date", "payment_source", "description", "expense_category", "tax_category", "withdrawal_hst_minor",
          "deposit_hst_minor", "withdrawal_ex_hst_minor", "deposit_ex_hst_minor", "hst_amount_minor", "hst_treatment",
          "net_amount_minor")


class RegisterError(LookupError):
    """The scope does not exist (HTTP 404)."""


@dataclass(frozen=True)
class RegisterQuery:
    search: str | None = None
    category: str | None = None
    account: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    direction: str | None = None
    amount_min: int | None = None
    amount_max: int | None = None
    sort: str = "date"
    dir: str = "desc"
    flagged: bool = False
    use: str | None = None
    removed: bool = False

    def validate(self) -> None:
        """Raise ValueError (HTTP 422) for a malformed filter or sort."""
        for value in (self.date_from, self.date_to):
            if value is not None:
                try:
                    date.fromisoformat(value)
                except ValueError:
                    raise ValueError("Dates must be YYYY-MM-DD.") from None
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("The start date is after the end date.")
        if any(value is not None and value < 0 for value in (self.amount_min, self.amount_max)):
            raise ValueError("Amounts cannot be negative.")
        if self.amount_min is not None and self.amount_max is not None and self.amount_min > self.amount_max:
            raise ValueError("The minimum amount is above the maximum.")
        if self.direction not in (None, "out", "in"):
            raise ValueError("Direction must be out or in.")
        if self.use not in (None, "business", "personal"):
            raise ValueError("Use must be business or personal.")
        if self.sort not in SORTS or self.dir not in ("asc", "desc"):
            raise ValueError("Unknown sort.")


def _casefold(text: Any) -> Any:
    return text.casefold() if isinstance(text, str) else text


def _filters(connection: sqlite3.Connection, query: RegisterQuery, scope_type: str) -> tuple[str, list[Any]]:
    """The full FROM/WHERE text (one ``?`` for the scope first) and the filter parameters."""
    connection.create_function("casefold", 1, _casefold, deterministic=True)
    where, params = " AND t.removed_at IS NOT NULL" if query.removed else " AND t.removed_at IS NULL", []
    if query.search and query.search.strip():
        text = query.search.strip()
        figure = re.sub(r"[\s$,]", "", text)
        if _AMOUNT_TEXT.fullmatch(figure):
            where += (f" AND (instr(casefold(t.description), ?) > 0 OR "
                      f"instr(printf('%d.%02d', {_AMOUNT} / 100, {_AMOUNT} % 100), ?) > 0)")
            params += [text.casefold(), figure]
        else:
            where += " AND instr(casefold(t.description), ?) > 0"
            params.append(text.casefold())
    if query.category == UNCATEGORIZED:
        where += " AND t.category_id IS NULL"
    elif query.category:
        where += " AND t.category_id = ?"
        params.append(query.category)
    if query.account:
        where += " AND t.account_id = ?"
        params.append(query.account)
    if query.date_from:
        where += " AND t.transaction_date >= ?"
        params.append(query.date_from)
    if query.date_to:
        where += " AND t.transaction_date <= ?"
        params.append(query.date_to)
    if query.direction == "out":
        where += " AND t.withdrawal_hst_minor > 0"
    elif query.direction == "in":
        where += " AND t.deposit_hst_minor > 0"
    if query.amount_min is not None:
        where += f" AND {_AMOUNT} >= ?"
        params.append(query.amount_min)
    if query.amount_max is not None:
        where += f" AND {_AMOUNT} <= ?"
        params.append(query.amount_max)
    if query.flagged:
        where += " AND t.flagged = 1"
    if query.use:
        where += " AND (t.use_type = ? OR t.use_type IS NULL)" if query.use == scope_type else " AND t.use_type = ?"
        params.append(query.use)
    return _FROM + where, params


def _order(query: RegisterQuery) -> str:
    direction = "ASC" if query.dir == "asc" else "DESC"
    keys = [f"{SORTS[query.sort]} {direction}"]
    if query.sort != "date":
        keys.append(f"t.transaction_date {direction}")
    return ", ".join(keys + [f"t.rowid {direction}"])


def _require_scope(connection: sqlite3.Connection, scope_id: str) -> str:
    """The scope's type (personal or business)."""
    row = connection.execute("SELECT scope_type FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone()
    if row is None:
        raise RegisterError(NOT_FOUND)
    return row[0]


def _as_posted(row: sqlite3.Row) -> dict[str, Any] | None:
    if row["edited_at"] is None:
        return None
    return {"transaction_date": row["posted_date"], "description": row["posted_description"],
            "amount_minor": row["posted_amount_minor"], "direction": row["posted_direction"]}


def _totals(connection: sqlite3.Connection, from_where: str, params: list[Any]) -> list[dict[str, Any]]:
    rows = connection.execute(
        "SELECT t.original_currency AS currency, COUNT(*) AS count, SUM(COALESCE(t.withdrawal_hst_minor, 0)) AS money_out_minor, "
        "SUM(COALESCE(t.deposit_hst_minor, 0)) AS money_in_minor, "
        "SUM(CASE WHEN t.withdrawal_hst_minor IS NULL AND t.deposit_hst_minor IS NULL THEN 1 ELSE 0 END) AS amount_unknown_count "
        f"{from_where} GROUP BY t.original_currency ORDER BY t.original_currency", params).fetchall()
    return [dict(row) for row in rows]


def list_transactions(connection: sqlite3.Connection, scope_id: str, page: int = 1, page_size: int = 50,
                      query: RegisterQuery = RegisterQuery()) -> dict[str, Any]:
    """One page of the scope's register. ``cells`` follows ``REGISTER_COLUMNS`` exactly."""
    if not 1 <= page_size <= MAX_PAGE_SIZE or page < 1:
        raise ValueError("invalid page")
    query.validate()
    scope_type = _require_scope(connection, scope_id)
    from_where, params = _filters(connection, query, scope_type)
    totals = _totals(connection, from_where, [scope_id, *params])
    rows = connection.execute(_PAGE.format(order=_order(query), from_where=from_where),
                              (scope_id, *params, page_size, (page - 1) * page_size)).fetchall()
    return {
        "scope_id": scope_id, "columns": list(REGISTER_COLUMNS), "page": page, "page_size": page_size,
        "total": sum(group["count"] for group in totals), "totals": totals,
        "items": [{"id": row["id"], "cells": [row[name] for name in _CELLS], "currency": row["currency"],
                   "category_id": row["category_id"], "account_id": row["account_id"], "account_name": row["account_name"],
                   "source_record_id": row["source_record_id"], "category_source": row["category_source"],
                   "use_type": row["use_type"] or scope_type, "flagged": bool(row["flagged"]), "flag_note": row["flag_note"],
                   "direction": row["original_amount_kind"], "edited": row["edited_at"] is not None, "as_posted": _as_posted(row)}
                  for row in rows],
    }


def matching_ids(connection: sqlite3.Connection, scope_id: str, query: RegisterQuery = RegisterQuery()) -> dict[str, Any]:
    """Every match in register order (at most ``MAX_MATCHING_IDS``) with its category and amounts, and the match count."""
    query.validate()
    scope_type = _require_scope(connection, scope_id)
    from_where, params = _filters(connection, query, scope_type)
    rows = connection.execute(
        f"SELECT t.id, t.category_id, t.original_currency, t.withdrawal_hst_minor, t.deposit_hst_minor {from_where} "
        f"ORDER BY {_order(query)} LIMIT ?", (scope_id, *params, MAX_MATCHING_IDS + 1)).fetchall()
    total = len(rows) if len(rows) <= MAX_MATCHING_IDS else connection.execute(
        f"SELECT COUNT(*) {from_where}", (scope_id, *params)).fetchone()[0]
    return {"scope_id": scope_id, "total": total, "items": [
        {"id": row[0], "category_id": row[1], "currency": row[2], "withdrawal_minor": row[3], "deposit_minor": row[4]}
        for row in rows[:MAX_MATCHING_IDS]]}
