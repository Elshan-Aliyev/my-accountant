"""Transfers between a scope's own accounts: deterministic candidates, decided only by the user.

A posted withdrawal W and a posted deposit D in the same scope are a **candidate** pair when all of these hold:

* they are in different registered accounts;
* they have the same currency and exactly the same posted gross amount (W's Withdrawal (HST) = D's Deposit (HST));
* their dates are at most ``WINDOW_DAYS`` calendar days apart (either order);
* neither is already in a confirmed transfer, and the pair has not been dismissed.

Descriptions are shown to the user but never used to match. A candidate is only a suggestion: nothing is classified
until the user confirms it, and a candidate whose leg appears in more than one candidate is flagged ``ambiguous``.

Decisions are rows in ``transfer_links`` (confirmed or dismissed); undoing one marks it ``withdrawn``. Posted
transactions are never changed, so the register and every stored amount stay exactly as posted.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

WINDOW_DAYS = 3
NOT_FOUND = "Transfer resource not found"
NOT_A_CANDIDATE = "These transactions are not a transfer candidate"

_LEG = ("t.id, t.transaction_date, t.account_id, a.name AS account_name, t.description, t.original_currency, "
        "t.withdrawal_hst_minor, t.deposit_hst_minor")
_CONFIRMED = ("EXISTS (SELECT 1 FROM transfer_links l WHERE l.status = 'confirmed' "
              "AND (l.out_transaction_id = {t}.id OR l.in_transaction_id = {t}.id))")
_CANDIDATES = (
    "SELECT w.id AS out_id, d.id AS in_id, w.withdrawal_hst_minor AS amount_minor, w.original_currency AS currency, "
    "CAST(abs(julianday(d.transaction_date) - julianday(w.transaction_date)) AS INTEGER) AS days_apart "
    # Deposits are looked up by amount (migration 17); left to itself SQLite picks the date index and scans.
    "FROM transactions w JOIN transactions d INDEXED BY transactions_deposit_amount_idx ON d.scope_id = w.scope_id "
    "AND d.deposit_hst_minor = w.withdrawal_hst_minor AND d.original_currency = w.original_currency "
    "WHERE w.scope_id = ? AND w.withdrawal_hst_minor > 0 AND COALESCE(w.deposit_hst_minor, 0) = 0 "
    "AND w.removed_at IS NULL AND d.removed_at IS NULL "
    "AND COALESCE(d.withdrawal_hst_minor, 0) = 0 "
    "AND w.account_id IS NOT NULL AND d.account_id IS NOT NULL AND w.account_id <> d.account_id "
    "AND julianday(w.transaction_date) IS NOT NULL AND julianday(d.transaction_date) IS NOT NULL "
    f"AND abs(julianday(d.transaction_date) - julianday(w.transaction_date)) <= {WINDOW_DAYS} "
    f"AND NOT {_CONFIRMED.format(t='w')} AND NOT {_CONFIRMED.format(t='d')} "
    "AND NOT EXISTS (SELECT 1 FROM transfer_links l WHERE l.status = 'dismissed' "
    "AND l.out_transaction_id = w.id AND l.in_transaction_id = d.id) {pair} "
    "ORDER BY w.transaction_date, w.rowid, d.transaction_date, d.rowid"
)


class TransferError(ValueError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _require_scope(connection: sqlite3.Connection, scope_id: str) -> None:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise TransferError(NOT_FOUND, 404)


def _legs(connection: sqlite3.Connection, scope_id: str, ids: set[str]) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = connection.execute(f"SELECT {_LEG} FROM transactions t LEFT JOIN bank_accounts a ON a.id = t.account_id AND a.scope_id = t.scope_id "
                              f"WHERE t.scope_id = ? AND t.id IN ({marks})", [scope_id, *ids])
    return {row["id"]: {"transaction_id": row["id"], "date": row["transaction_date"], "account_id": row["account_id"],
                        "account_name": row["account_name"], "description": row["description"]} for row in rows}


def _candidate_rows(connection: sqlite3.Connection, scope_id: str, pair: tuple[str, str] | None = None) -> list[sqlite3.Row]:
    if pair is None:
        return connection.execute(_CANDIDATES.format(pair=""), (scope_id,)).fetchall()
    return connection.execute(_CANDIDATES.format(pair="AND w.id = ? AND d.id = ?"), (scope_id, *pair)).fetchall()


def candidate_count(connection: sqlite3.Connection, scope_id: str) -> int:
    return len(_candidate_rows(connection, scope_id))


def _link_payload(row: sqlite3.Row, legs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {"id": row["id"], "status": row["status"], "out": legs[row["out_transaction_id"]], "in": legs[row["in_transaction_id"]],
            "amount_minor": row["amount_minor"], "currency": row["currency"], "updated_at": row["updated_at"]}


_LINKS = ("SELECT l.*, w.withdrawal_hst_minor AS amount_minor, w.original_currency AS currency FROM transfer_links l "
          "JOIN transactions w ON w.id = l.out_transaction_id WHERE l.scope_id = ? ")


def list_transfers(connection: sqlite3.Connection, scope_id: str) -> dict[str, Any]:
    """Current candidates (suggestions only) and the user's confirmed and dismissed decisions."""
    _require_scope(connection, scope_id)
    candidates = _candidate_rows(connection, scope_id)
    links = connection.execute(_LINKS + "AND l.status IN ('confirmed', 'dismissed') ORDER BY l.rowid", (scope_id,)).fetchall()
    ids = {r["out_id"] for r in candidates} | {r["in_id"] for r in candidates}
    ids |= {r["out_transaction_id"] for r in links} | {r["in_transaction_id"] for r in links}
    legs = _legs(connection, scope_id, ids)
    uses: dict[str, int] = {}
    for row in candidates:
        uses[row["out_id"]] = uses.get(row["out_id"], 0) + 1
        uses[row["in_id"]] = uses.get(row["in_id"], 0) + 1
    return {
        "scope_id": scope_id, "window_days": WINDOW_DAYS,
        "candidates": [{"out": legs[r["out_id"]], "in": legs[r["in_id"]], "amount_minor": r["amount_minor"], "currency": r["currency"],
                        "days_apart": r["days_apart"], "ambiguous": uses[r["out_id"]] > 1 or uses[r["in_id"]] > 1} for r in candidates],
        "confirmed": [_link_payload(r, legs) for r in links if r["status"] == "confirmed"],
        "dismissed": [_link_payload(r, legs) for r in links if r["status"] == "dismissed"],
    }


def _reason(connection: sqlite3.Connection, scope_id: str, out_id: str, in_id: str) -> str:
    """Why a pair is not a current candidate (both transactions exist in the scope)."""
    w, d = (connection.execute("SELECT * FROM transactions WHERE id = ? AND scope_id = ?", (i, scope_id)).fetchone() for i in (out_id, in_id))
    if not (w["withdrawal_hst_minor"] or 0) > 0 or (w["deposit_hst_minor"] or 0) != 0:
        return "the first transaction is not a withdrawal"
    if not (d["deposit_hst_minor"] or 0) > 0 or (d["withdrawal_hst_minor"] or 0) != 0:
        return "the second transaction is not a deposit"
    if w["account_id"] is None or w["account_id"] == d["account_id"]:
        return "both are in the same account"
    if w["original_currency"] != d["original_currency"]:
        return "the currencies differ"
    if w["withdrawal_hst_minor"] != d["deposit_hst_minor"]:
        return "the amounts differ"
    linked = connection.execute("SELECT status, out_transaction_id = ? AND in_transaction_id = ? AS same FROM transfer_links "
                                "WHERE status IN ('confirmed', 'dismissed') AND (out_transaction_id IN (?, ?) OR in_transaction_id IN (?, ?))",
                                (out_id, in_id, out_id, in_id, out_id, in_id)).fetchall()
    if any(r["status"] == "confirmed" for r in linked):
        return "one of them is already in a confirmed transfer"
    if any(r["status"] == "dismissed" and r["same"] for r in linked):
        return "this pair was marked as not a transfer; undo that first"
    return f"the dates are more than {WINDOW_DAYS} days apart"


def _audit(connection: sqlite3.Connection, action: str, link_id: str, after: dict[str, Any], before: dict[str, Any] | None = None) -> None:
    from accounting.imports import _audit as write_audit

    write_audit(connection, action, "transfer_link", link_id, after, before)


def _link(connection: sqlite3.Connection, scope_id: str, link_id: str) -> dict[str, Any]:
    row = connection.execute(_LINKS + "AND l.id = ?", (scope_id, link_id)).fetchone()
    if row is None:
        raise TransferError(NOT_FOUND, 404)
    return _link_payload(row, _legs(connection, scope_id, {row["out_transaction_id"], row["in_transaction_id"]}))


def _rollback(connection: sqlite3.Connection) -> None:
    if connection.in_transaction:
        connection.rollback()


def decide(connection: sqlite3.Connection, scope_id: str, out_id: str, in_id: str, status: str) -> dict[str, Any]:
    """Record the user's decision on a current candidate: ``confirmed`` (a transfer) or ``dismissed`` (not one)."""
    _require_scope(connection, scope_id)
    link_id = str(uuid.uuid4())
    try:
        connection.execute("BEGIN IMMEDIATE")  # the candidate check and the write see the same state
        found = connection.execute("SELECT COUNT(*) FROM transactions WHERE scope_id = ? AND id IN (?, ?)", (scope_id, out_id, in_id)).fetchone()[0]
        if out_id == in_id or found != 2:
            raise TransferError(NOT_FOUND, 404)
        (candidate, *_) = _candidate_rows(connection, scope_id, (out_id, in_id)) or [None]
        if candidate is None:
            raise TransferError(f"{NOT_A_CANDIDATE}: {_reason(connection, scope_id, out_id, in_id)}.", 409)
        connection.execute("INSERT INTO transfer_links(id, scope_id, out_transaction_id, in_transaction_id, status) VALUES (?,?,?,?,?)",
                           (link_id, scope_id, out_id, in_id, status))
        _audit(connection, f"transfer_{status}", link_id, {"scope_id": scope_id, "out_transaction_id": out_id, "in_transaction_id": in_id,
                                                           "amount_minor": candidate["amount_minor"], "status": status})
        connection.commit()
    except BaseException:
        _rollback(connection)
        raise
    return _link(connection, scope_id, link_id)


def undo(connection: sqlite3.Connection, scope_id: str, link_id: str) -> dict[str, Any]:
    """Withdraw a confirmed or dismissed decision; the pair can then be suggested and decided again."""
    _require_scope(connection, scope_id)
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status FROM transfer_links WHERE id = ? AND scope_id = ?", (link_id, scope_id)).fetchone()
        if row is None:
            raise TransferError(NOT_FOUND, 404)
        if row["status"] == "withdrawn":
            raise TransferError("This transfer decision has already been undone.", 409)
        connection.execute("UPDATE transfer_links SET status = 'withdrawn', updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                           "WHERE id = ? AND scope_id = ?", (link_id, scope_id))
        _audit(connection, "transfer_withdrawn", link_id, {"scope_id": scope_id, "status": "withdrawn"}, before={"status": row["status"]})
        connection.commit()
    except BaseException:
        _rollback(connection)
        raise
    return _link(connection, scope_id, link_id)
