"""Editing one posted transaction: its date, description, amount or direction, a review flag, business/personal use.

An edit changes the transaction in place; the first edit copies the values as posted into the ``posted_*``
columns, so the original is always kept beside the current values. The tax columns are recalculated from the
row's own tax treatment and rate (undetermined stays undetermined). The amount or direction of a transaction in a
confirmed transfer cannot change until that transfer is undone.

The flag (with an optional note) and the business/personal use are not edits of the transaction's values, so
they do not mark it edited. Each kind of change gets its own audit event, which holds field names and codes only,
never the description or amounts.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from accounting.imports import _audit
from accounting.tax import calculate

NOT_FOUND = "Transaction not found"
NOTHING = "Nothing to change."
BAD_DATE = "Dates must be YYYY-MM-DD."
EMPTY_DESCRIPTION = "The description cannot be empty."
IN_TRANSFER = "This transaction is part of a confirmed transfer. Undo the transfer before changing its amount or direction."
_CORE = ("transaction_date", "description", "amount_minor", "direction")


class EditError(ValueError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _valid_date(value: str) -> bool:
    try:
        return len(value) == 10 and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _current(row: sqlite3.Row) -> dict[str, Any]:
    direction = row["original_amount_kind"] if row["original_amount_kind"] in ("debit", "credit") else (
        "debit" if row["withdrawal_hst_minor"] else "credit" if row["deposit_hst_minor"] else None)
    amount = row["withdrawal_hst_minor"] if direction == "debit" else row["deposit_hst_minor"]
    return {"transaction_date": row["transaction_date"], "description": row["description"], "amount_minor": amount,
            "direction": direction}


def _in_confirmed_transfer(connection: sqlite3.Connection, tx_id: str) -> bool:
    return connection.execute("SELECT 1 FROM transfer_links WHERE status = 'confirmed' AND (out_transaction_id = ? OR in_transaction_id = ?)",
                              (tx_id, tx_id)).fetchone() is not None


def _apply_core(connection: sqlite3.Connection, row: sqlite3.Row, changes: dict[str, Any]) -> list[str]:
    current = _current(row)
    wanted = current | changes
    changed = sorted(name for name in changes if changes[name] != current[name])
    if not changed:
        return []
    if not _valid_date(wanted["transaction_date"] or ""):
        raise EditError(BAD_DATE, 422)
    wanted["description"] = (wanted["description"] or "").strip()
    if not wanted["description"]:
        raise EditError(EMPTY_DESCRIPTION, 422)
    amount, direction = wanted["amount_minor"], wanted["direction"]
    if not isinstance(amount, int) or amount <= 0 or direction not in ("debit", "credit"):
        raise EditError("The amount must be more than zero, as money in or money out.", 422)
    if {"amount_minor", "direction"} & set(changed) and _in_confirmed_transfer(connection, row["id"]):
        raise EditError(IN_TRANSFER, 409)
    try:
        calc = calculate(amount, direction, row["hst_treatment"], row["tax_rate_bp"])
    except ValueError:
        calc = None  # a stored treatment that cannot be recalculated is left undetermined, never guessed
    withdrawal = direction == "debit"
    if row["edited_at"] is None:
        connection.execute("UPDATE transactions SET posted_date = ?, posted_description = ?, posted_amount_minor = ?, posted_direction = ? "
                           "WHERE id = ?", (current["transaction_date"], current["description"], current["amount_minor"],
                                            current["direction"], row["id"]))
    connection.execute(
        "UPDATE transactions SET transaction_date = ?, description = ?, original_amount_minor = ?, original_amount_kind = ?, "
        "withdrawal_hst_minor = ?, deposit_hst_minor = ?, withdrawal_ex_hst_minor = ?, deposit_ex_hst_minor = ?, "
        "hst_amount_minor = ?, net_amount_minor = ?, hst_treatment = ?, "
        "edited_at = strftime('%Y-%m-%dT%H:%M:%fZ','now'), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?",
        (wanted["transaction_date"], wanted["description"], amount, direction, amount if withdrawal else 0, 0 if withdrawal else amount,
         calc["withdrawal_ex_hst_minor"] if calc else None, calc["deposit_ex_hst_minor"] if calc else None,
         calc["hst_amount_minor"] if calc else None, calc["net_amount_minor"] if calc else None,
         calc["hst_treatment"] if calc else "undetermined", row["id"]))
    return changed


def edit_transaction(connection: sqlite3.Connection, scope_id: str, tx_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Apply ``changes`` (any of the core fields, ``flagged``/``flag_note``, ``use_type``) all at once or not at all."""
    if not changes:
        raise EditError(NOTHING, 422)
    row = connection.execute("SELECT * FROM transactions WHERE id = ? AND scope_id = ? AND removed_at IS NULL", (tx_id, scope_id)).fetchone()
    if row is None:
        raise EditError(NOT_FOUND, 404)
    try:
        fields = _apply_core(connection, row, {name: changes[name] for name in _CORE if name in changes})
        if fields:
            _audit(connection, "transaction_edited", "transaction", tx_id, {"scope_id": scope_id, "fields": fields})
        if "flagged" in changes or "flag_note" in changes:
            flagged = bool(changes.get("flagged", row["flagged"]))
            note = ((changes.get("flag_note", row["flag_note"]) or "").strip() or None) if flagged else None
            if (flagged, note) != (bool(row["flagged"]), row["flag_note"]):
                connection.execute("UPDATE transactions SET flagged = ?, flag_note = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                                   "WHERE id = ?", (int(flagged), note, tx_id))
                _audit(connection, "transaction_flag_changed", "transaction", tx_id,
                       {"scope_id": scope_id, "flagged": flagged, "has_note": note is not None}, before={"flagged": bool(row["flagged"])})
        if "use_type" in changes:
            scope_type = connection.execute("SELECT scope_type FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone()[0]
            before = row["use_type"] or scope_type
            if changes["use_type"] != before:
                connection.execute("UPDATE transactions SET use_type = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?",
                                   (changes["use_type"], tx_id))
                _audit(connection, "transaction_use_changed", "transaction", tx_id,
                       {"scope_id": scope_id, "use_type": changes["use_type"]}, before={"use_type": before})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return {"id": tx_id, "edited_fields": fields}
