"""Finding posted transactions that look like the same transaction posted twice, removing the extra copies, and
remembering groups the user says are not duplicates.

Two transactions of a scope can be duplicates only with the same currency and direction, the same amount, and
not from the same statement file (equal lines of one statement are real, repeated purchases). Then:
- ``likely``: the same description (or merchant, see ``categories.merchant_key``), dates at most 3 days apart;
- ``possible``: a different description on the same day in the same account (the same line read differently).
Pairs are joined into groups. A group is ``likely`` only when every pair in it is. In each group one transaction is
kept: the one in a confirmed transfer, else the one the user worked on most (their own category, edited, flagged,
any category), else the one posted first. For a likely group the others are suggested for removal; for a possible
group nothing is suggested. ``similarity`` (0-100, the share of words the descriptions have in common, lowest pair
of the group) orders the groups: likely first, then the closest descriptions first.

Removing never deletes: the transaction is marked removed, so it leaves the register, totals, reports, exports and
transfer suggestions but keeps its values and source (it still counts when a statement is imported again) and can
be restored. A transaction in a confirmed transfer is never removed. A removal applies to all or none.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from itertools import combinations
from typing import Any

from accounting.categories import match_key, merchant_key
from accounting.imports import _audit

NOT_FOUND = "Transaction not found"
SCOPE_NOT_FOUND = "Scope not found"
IN_TRANSFER = "A transaction in a confirmed transfer cannot be removed. Undo the transfer first."
NEED_TWO = "Choose at least two transactions."
WINDOW_DAYS = 3
_ROWS = (
    "SELECT t.rowid AS rid, t.id, t.transaction_date, t.description, t.account_id, a.name AS account_name, t.original_currency AS currency, "
    "t.withdrawal_hst_minor, t.deposit_hst_minor, t.category_id, c.name AS category, t.category_source, t.edited_at, t.flagged, "
    "f.document_id, EXISTS (SELECT 1 FROM transfer_links l WHERE l.status = 'confirmed' "
    "AND (l.out_transaction_id = t.id OR l.in_transaction_id = t.id)) AS in_transfer "
    "FROM transactions t LEFT JOIN bank_accounts a ON a.id = t.account_id AND a.scope_id = t.scope_id "
    "LEFT JOIN expense_categories c ON c.id = t.category_id AND c.scope_id = t.scope_id "
    "LEFT JOIN import_records r ON r.id = t.source_record_id LEFT JOIN import_batch_files f ON f.id = r.batch_file_id "
    "WHERE t.scope_id = ? AND t.removed_at IS NULL"
)


class DuplicateError(ValueError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _require_scope(connection: sqlite3.Connection, scope_id: str) -> None:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise DuplicateError(SCOPE_NOT_FOUND, 404)


def _day(value: str | None) -> int | None:
    try:
        return date.fromisoformat(value).toordinal() if value else None
    except ValueError:
        return None


def _same_name(a: sqlite3.Row, b: sqlite3.Row) -> bool:
    return match_key(a["description"]) == match_key(b["description"]) or (
        bool(merchant_key(a["description"])) and merchant_key(a["description"]) == merchant_key(b["description"]))


def _pair(a: sqlite3.Row, b: sqlite3.Row) -> str | None:
    """``likely``, ``possible`` or None for two transactions of the same currency, direction and amount."""
    day_a, day_b = _day(a["transaction_date"]), _day(b["transaction_date"])
    if day_a is None or day_b is None or abs(day_a - day_b) > WINDOW_DAYS:
        return None
    if a["document_id"] is not None and a["document_id"] == b["document_id"]:
        return None
    if _same_name(a, b):
        return "likely"
    if day_a == day_b and a["account_id"] == b["account_id"]:
        return "possible"
    return None


def _words(description: str | None) -> set[str]:
    return set(re.findall(r"[^\W\d_]{2,}", (description or "").casefold()))


def _similarity(a: sqlite3.Row, b: sqlite3.Row) -> int:
    words_a, words_b = _words(a["description"]), _words(b["description"])
    return round(100 * len(words_a & words_b) / len(words_a | words_b)) if words_a | words_b else 0


def _keep_rank(row: sqlite3.Row) -> tuple:
    """Higher is kept: in a transfer, the user's own category, edited, flagged, categorized, then posted first."""
    return (bool(row["in_transfer"]), row["category_source"] == "user", row["edited_at"] is not None, bool(row["flagged"]),
            row["category_id"] is not None, -row["rid"])


def _item(row: sqlite3.Row) -> dict[str, Any]:
    out = row["withdrawal_hst_minor"] or 0
    return {"id": row["id"], "transaction_date": row["transaction_date"], "description": row["description"],
            "account_name": row["account_name"], "currency": row["currency"], "direction": "debit" if out else "credit",
            "amount_minor": out or row["deposit_hst_minor"], "category": row["category"], "category_source": row["category_source"],
            "in_transfer": bool(row["in_transfer"])}


def find_duplicates(connection: sqlite3.Connection, scope_id: str) -> dict[str, Any]:
    _require_scope(connection, scope_id)
    dismissed = {(r[0], r[1]) for r in connection.execute("SELECT first_id, second_id FROM duplicate_dismissals WHERE scope_id = ?", (scope_id,))}
    buckets: dict[tuple, list[sqlite3.Row]] = {}
    for row in connection.execute(_ROWS, (scope_id,)):
        out, deposit = row["withdrawal_hst_minor"] or 0, row["deposit_hst_minor"] or 0
        if (out > 0) != (deposit > 0):  # exactly one side has an amount
            buckets.setdefault((row["currency"], out > 0, out or deposit), []).append(row)
    pairs: dict[tuple[str, str], str] = {}
    rows: dict[str, sqlite3.Row] = {}
    for bucket in buckets.values():
        for a, b in combinations(bucket, 2):
            key = tuple(sorted((a["id"], b["id"])))
            if key not in dismissed and (kind := _pair(a, b)):
                pairs[key] = kind
                rows[a["id"]], rows[b["id"]] = a, b
    parent = {tx_id: tx_id for tx_id in rows}

    def root(tx_id: str) -> str:
        while parent[tx_id] != tx_id:
            parent[tx_id] = parent[parent[tx_id]]
            tx_id = parent[tx_id]
        return tx_id

    for a, b in pairs:
        parent[root(a)] = root(b)
    members: dict[str, list[str]] = {}
    for tx_id in rows:
        members.setdefault(root(tx_id), []).append(tx_id)
    groups = []
    for ids in members.values():
        group_rows = sorted((rows[i] for i in ids), key=lambda r: (r["transaction_date"] or "", r["rid"]))
        group_pairs = [(a, b) for a, b in pairs if a in ids]
        kinds = {pairs[pair] for pair in group_pairs}
        similarity = min(_similarity(rows[a], rows[b]) for a, b in group_pairs)
        confidence = "likely" if kinds == {"likely"} else "possible"
        keep = max(group_rows, key=_keep_rank)
        remove = [r["id"] for r in group_rows if r["id"] != keep["id"] and not r["in_transfer"]] if confidence == "likely" else []
        groups.append({"confidence": confidence, "similarity": similarity, "keep_id": keep["id"], "remove_ids": remove,
                       "items": [_item(r) for r in group_rows]})
    groups.sort(key=lambda g: (g["confidence"] != "likely", -g["similarity"], g["items"][0]["transaction_date"] or ""))
    return {"scope_id": scope_id, "total": len(groups), "groups": groups}


def _rows(connection: sqlite3.Connection, scope_id: str, ids: list[str], removed: bool) -> list[sqlite3.Row]:
    _require_scope(connection, scope_id)
    unique = list(dict.fromkeys(ids))
    marks = ",".join("?" * len(unique))
    found = connection.execute(
        f"SELECT id FROM transactions WHERE scope_id = ? AND removed_at IS {'NOT ' if removed else ''}NULL AND id IN ({marks})",
        (scope_id, *unique)).fetchall()
    if len(found) != len(unique):
        raise DuplicateError(NOT_FOUND, 404)
    return found


def _write(connection: sqlite3.Connection, statements) -> None:
    try:
        statements()
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def remove_transactions(connection: sqlite3.Connection, scope_id: str, ids: list[str]) -> dict[str, int]:
    found = _rows(connection, scope_id, ids, removed=False)
    marks = ",".join("?" * len(found))
    if connection.execute(f"SELECT 1 FROM transfer_links WHERE status = 'confirmed' AND (out_transaction_id IN ({marks}) "
                          f"OR in_transaction_id IN ({marks}))", [r[0] for r in found] * 2).fetchone():
        raise DuplicateError(IN_TRANSFER, 409)

    def statements():
        for (tx_id,) in found:
            connection.execute("UPDATE transactions SET removed_at = strftime('%Y-%m-%dT%H:%M:%fZ','now'), removed_reason = 'duplicate', "
                               "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?", (tx_id,))
            _audit(connection, "transaction_removed", "transaction", tx_id, {"scope_id": scope_id, "reason": "duplicate"})

    _write(connection, statements)
    return {"removed": len(found)}


def restore_transactions(connection: sqlite3.Connection, scope_id: str, ids: list[str]) -> dict[str, int]:
    found = _rows(connection, scope_id, ids, removed=True)

    def statements():
        for (tx_id,) in found:
            connection.execute("UPDATE transactions SET removed_at = NULL, removed_reason = NULL, "
                               "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?", (tx_id,))
            _audit(connection, "transaction_restored", "transaction", tx_id, {"scope_id": scope_id})

    _write(connection, statements)
    return {"restored": len(found)}


def dismiss_group(connection: sqlite3.Connection, scope_id: str, ids: list[str]) -> dict[str, int]:
    """Record that these transactions are not duplicates of each other (every pair among them)."""
    unique = sorted(dict.fromkeys(ids))
    if len(unique) < 2:
        raise DuplicateError(NEED_TWO, 422)
    _rows(connection, scope_id, unique, removed=False)

    def statements():
        connection.executemany("INSERT OR IGNORE INTO duplicate_dismissals(scope_id, first_id, second_id) VALUES (?,?,?)",
                               [(scope_id, a, b) for a, b in combinations(unique, 2)])
        _audit(connection, "duplicates_dismissed", "scope", scope_id, {"transaction_ids": unique})

    _write(connection, statements)
    return {"dismissed": 1}
