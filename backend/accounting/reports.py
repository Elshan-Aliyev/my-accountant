"""Read-only, scope-isolated category summary over the posted ledger (``transactions``).

Only posted transactions are read (never staged rows), each once, and currencies are never mixed. Every amount is an
integer sum of stored integer cents, so totals are exact and can be re-added from the register.

Per currency and expense category:
- money out / money in: the gross pair (register columns 6/7); net cash flow = in − out.
- known tax: rows whose HST treatment is established and whose HST and net values are stored. Their HST (column 10)
  and before-HST net (column 12) are summed; with no such rows those sums are ``None`` (unknown), never 0.
- undetermined tax: every other row, counted with its cash flow and kept out of the HST sums.
Rows with neither gross amount stored are not summed; they are counted in ``amount_unknown_count``.

Transactions in a user-confirmed transfer are excluded from the category rows and reported per currency under
``transfers`` (same figures); ``totals`` still cover every posted transaction exactly once. Unconfirmed transfer
candidates stay in their categories; ``transfer_candidate_count`` (all dates) says how many await review.

Only confirmed transfers are separated, and a transfer to an account that is not registered is never
detected, so the category rows remain cash-flow totals, not income or expense. Nothing here decides whether HST is recoverable or an expense deductible.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
from typing import Any

from accounting.transfers import candidate_count

NOT_FOUND = "Scope not found"
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_KNOWN_TAX = "(t.hst_treatment <> 'undetermined' AND t.hst_amount_minor IS NOT NULL AND t.net_amount_minor IS NOT NULL)"
_HAS_AMOUNT = "(t.withdrawal_hst_minor IS NOT NULL OR t.deposit_hst_minor IS NOT NULL)"
# A transaction in a confirmed transfer (Sprint 7) is reported in its currency's ``transfers`` entry, not its category.
_TRANSFER = ("EXISTS (SELECT 1 FROM transfer_links l WHERE l.status = 'confirmed' "
             "AND (l.out_transaction_id = t.id OR l.in_transaction_id = t.id))")
_SUMMARY = (
    f"SELECT t.original_currency AS currency, {_TRANSFER} AS is_transfer, "
    f"CASE WHEN {_TRANSFER} THEN NULL ELSE t.category_id END AS category_id, "
    f"CASE WHEN {_TRANSFER} THEN NULL ELSE c.name END AS category, COUNT(*) AS transaction_count, "
    "SUM(COALESCE(t.withdrawal_hst_minor, 0)) AS money_out_minor, SUM(COALESCE(t.deposit_hst_minor, 0)) AS money_in_minor, "
    f"SUM(CASE WHEN {_KNOWN_TAX} THEN 1 ELSE 0 END) AS tax_known_count, "
    f"SUM(CASE WHEN {_KNOWN_TAX} THEN t.hst_amount_minor END) AS hst_amount_minor, "
    f"SUM(CASE WHEN {_KNOWN_TAX} THEN t.net_amount_minor END) AS before_hst_net_minor, "
    f"SUM(CASE WHEN {_KNOWN_TAX} THEN 0 ELSE 1 END) AS tax_undetermined_count, "
    f"SUM(CASE WHEN {_KNOWN_TAX} THEN 0 ELSE COALESCE(t.deposit_hst_minor, 0) - COALESCE(t.withdrawal_hst_minor, 0) END) "
    "AS tax_undetermined_cash_flow_minor "
    "FROM transactions t LEFT JOIN expense_categories c ON c.id = t.category_id AND c.scope_id = t.scope_id "
    f"WHERE t.scope_id = ? AND {_HAS_AMOUNT} {{dates}} GROUP BY 1, 2, 3"
)
_FIGURES = ("transaction_count", "money_out_minor", "money_in_minor", "tax_known_count", "hst_amount_minor",
            "before_hst_net_minor", "tax_undetermined_count", "tax_undetermined_cash_flow_minor")


class ReportError(LookupError):
    """The scope does not exist (HTTP 404)."""


def _date(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    try:
        if not _DATE.fullmatch(value):
            raise ValueError
        dt.date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field} must be a date written YYYY-MM-DD") from None
    return value


def _entry(row: dict[str, Any]) -> dict[str, Any]:
    entry = {name: row[name] for name in _FIGURES}
    entry["net_cash_flow_minor"] = row["money_in_minor"] - row["money_out_minor"]
    return entry


def _totals(entries: list[dict[str, Any]]) -> dict[str, Any]:
    totals = {name: sum(e[name] for e in entries) for name in _FIGURES if name not in ("hst_amount_minor", "before_hst_net_minor")}
    for name in ("hst_amount_minor", "before_hst_net_minor"):
        known = [e[name] for e in entries if e[name] is not None]
        totals[name] = sum(known) if known else None
    totals["net_cash_flow_minor"] = totals["money_in_minor"] - totals["money_out_minor"]
    return totals


def category_summary(connection: sqlite3.Connection, scope_id: str, date_from: str | None = None,
                     date_to: str | None = None) -> dict[str, Any]:
    """Posted-ledger totals by currency and expense category, optionally for an inclusive date range."""
    date_from, date_to = _date(date_from, "date_from"), _date(date_to, "date_to")
    if date_from and date_to and date_from > date_to:
        raise ValueError("date_from must not be after date_to")
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise ReportError(NOT_FOUND)
    dates, params = "", [scope_id]
    if date_from:
        dates, params = dates + "AND t.transaction_date >= ? ", params + [date_from]
    if date_to:
        dates, params = dates + "AND t.transaction_date <= ? ", params + [date_to]
    rows = [dict(row) for row in connection.execute(_SUMMARY.format(dates=dates), params)]
    unknown = connection.execute(f"SELECT COUNT(*) FROM transactions t WHERE t.scope_id = ? AND NOT {_HAS_AMOUNT} {dates}",
                                 params).fetchone()[0]
    currencies = []
    for currency in sorted({row["currency"] for row in rows}):
        group = [row for row in rows if row["currency"] == currency and not row["is_transfer"]]
        transfers = next((_entry(row) for row in rows if row["currency"] == currency and row["is_transfer"]), None)
        group.sort(key=lambda row: (row["category"] is None, (row["category"] or "").casefold(), row["category_id"] or ""))
        categories = [{"category_id": row["category_id"], "category": row["category"]} | _entry(row) for row in group]
        totals = _totals(categories + ([transfers] if transfers else []))
        currencies.append({"currency": currency, "categories": categories, "transfers": transfers, "totals": totals})
    return {"scope_id": scope_id, "date_from": date_from, "date_to": date_to,
            "transaction_count": sum(c["totals"]["transaction_count"] for c in currencies) + unknown,
            "amount_unknown_count": unknown, "transfer_candidate_count": candidate_count(connection, scope_id), "currencies": currencies}
