"""Read-only, scope-isolated summaries over the posted ledger (``transactions``): by category and by period.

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

The period summary (Sprint 9) uses exactly the same figures, transfer split and totals, grouped by calendar month
(``YYYY-MM``) or year (``YYYY``) of the transaction date instead of by category. A transaction without a valid date
is grouped under period ``None`` ("No date") so it is still counted once; a date range only matches valid dates.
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
_VALID_DATE = "(date(t.transaction_date) = t.transaction_date)"  # a real YYYY-MM-DD date (NULL and 2026-02-30 are not)
_FIGURE_SQL = (
    "COUNT(*) AS transaction_count, "
    "SUM(COALESCE(t.withdrawal_hst_minor, 0)) AS money_out_minor, SUM(COALESCE(t.deposit_hst_minor, 0)) AS money_in_minor, "
    f"SUM(CASE WHEN {_KNOWN_TAX} THEN 1 ELSE 0 END) AS tax_known_count, "
    f"SUM(CASE WHEN {_KNOWN_TAX} THEN t.hst_amount_minor END) AS hst_amount_minor, "
    f"SUM(CASE WHEN {_KNOWN_TAX} THEN t.net_amount_minor END) AS before_hst_net_minor, "
    f"SUM(CASE WHEN {_KNOWN_TAX} THEN 0 ELSE 1 END) AS tax_undetermined_count, "
    f"SUM(CASE WHEN {_KNOWN_TAX} THEN 0 ELSE COALESCE(t.deposit_hst_minor, 0) - COALESCE(t.withdrawal_hst_minor, 0) END) "
    "AS tax_undetermined_cash_flow_minor "
)
_SUMMARY = (
    f"SELECT t.original_currency AS currency, {_TRANSFER} AS is_transfer, "
    f"CASE WHEN {_TRANSFER} THEN NULL ELSE t.category_id END AS category_id, "
    f"CASE WHEN {_TRANSFER} THEN NULL ELSE c.name END AS category, {_FIGURE_SQL}"
    "FROM transactions t LEFT JOIN expense_categories c ON c.id = t.category_id AND c.scope_id = t.scope_id "
    f"WHERE t.scope_id = ? AND {_HAS_AMOUNT} {{dates}} GROUP BY 1, 2, 3"
)
PERIODS = {"month": 7, "year": 4}  # length of the YYYY-MM / YYYY prefix of a valid date
_PERIOD_SUMMARY = (
    f"SELECT t.original_currency AS currency, {_TRANSFER} AS is_transfer, "
    f"CASE WHEN {_TRANSFER} THEN NULL WHEN {_VALID_DATE} THEN substr(t.transaction_date, 1, {{width}}) END AS period, "
    f"{_FIGURE_SQL}FROM transactions t WHERE t.scope_id = ? AND {_HAS_AMOUNT} {{dates}} GROUP BY 1, 2, 3"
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


def _range(connection: sqlite3.Connection, scope_id: str, date_from: str | None, date_to: str | None) -> tuple[str, list[Any], str | None, str | None]:
    """The validated inclusive range as SQL; a range only matches transactions with a valid date."""
    date_from, date_to = _date(date_from, "date_from"), _date(date_to, "date_to")
    if date_from and date_to and date_from > date_to:
        raise ValueError("date_from must not be after date_to")
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise ReportError(NOT_FOUND)
    dates, params = "AND t.removed_at IS NULL ", [scope_id]  # removed (duplicate) transactions are not part of the ledger
    if date_from or date_to:
        dates += f"AND {_VALID_DATE} "
    if date_from:
        dates, params = dates + "AND t.transaction_date >= ? ", params + [date_from]
    if date_to:
        dates, params = dates + "AND t.transaction_date <= ? ", params + [date_to]
    return dates, params, date_from, date_to


def _amount_unknown(connection: sqlite3.Connection, dates: str, params: list[Any]) -> int:
    return connection.execute(f"SELECT COUNT(*) FROM transactions t WHERE t.scope_id = ? AND NOT {_HAS_AMOUNT} {dates}",
                              params).fetchone()[0]


def category_summary(connection: sqlite3.Connection, scope_id: str, date_from: str | None = None,
                     date_to: str | None = None) -> dict[str, Any]:
    """Posted-ledger totals by currency and expense category, optionally for an inclusive date range."""
    dates, params, date_from, date_to = _range(connection, scope_id, date_from, date_to)
    rows = [dict(row) for row in connection.execute(_SUMMARY.format(dates=dates), params)]
    unknown = _amount_unknown(connection, dates, params)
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


def period_summary(connection: sqlite3.Connection, scope_id: str, period: str = "month", date_from: str | None = None,
                   date_to: str | None = None) -> dict[str, Any]:
    """Posted-ledger totals by currency and calendar month or year; the same figures and transfer split as by category."""
    if period not in PERIODS:
        raise ValueError("period must be month or year")
    dates, params, date_from, date_to = _range(connection, scope_id, date_from, date_to)
    rows = [dict(row) for row in connection.execute(_PERIOD_SUMMARY.format(width=PERIODS[period], dates=dates), params)]
    unknown = _amount_unknown(connection, dates, params)
    currencies = []
    for currency in sorted({row["currency"] for row in rows}):
        group = sorted((row for row in rows if row["currency"] == currency and not row["is_transfer"]),
                       key=lambda row: (row["period"] is None, row["period"] or ""))  # chronological, "No date" last
        transfers = next((_entry(row) for row in rows if row["currency"] == currency and row["is_transfer"]), None)
        entries = [{"period": row["period"]} | _entry(row) for row in group]
        totals = _totals(entries + ([transfers] if transfers else []))
        currencies.append({"currency": currency, "periods": entries, "transfers": transfers, "totals": totals})
    return {"scope_id": scope_id, "period": period, "date_from": date_from, "date_to": date_to,
            "transaction_count": sum(c["totals"]["transaction_count"] for c in currencies) + unknown,
            "amount_unknown_count": unknown, "transfer_candidate_count": candidate_count(connection, scope_id), "currencies": currencies}
