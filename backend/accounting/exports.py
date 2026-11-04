"""Deterministic CSV export of a scope's posted register (README: the register/export column order).

The file is the register's twelve columns, in ``REGISTER_COLUMNS`` order, for one currency (the columns carry no
currency, so a file never mixes currencies). Only posted transactions are read, each exactly once, oldest first
(date, then posting order). Cells:

* amounts are exact decimals from the stored integer cents (no floating point); the gross and before-HST pairs are
  magnitudes, HST Amount $ and Net Amount are signed cash flow (money out negative), as stored;
* a value that is not established (NULL) is an empty cell, never 0;
* Expense Category without a category reads "Uncategorized" and HST uses the register's labels, as on screen;
* text that a spreadsheet would run as a formula (starting with = + - @, tab or carriage return) is prefixed
  with an apostrophe.

Encoding is UTF-8 with a byte-order mark, comma-separated, CRLF line endings, quoted only where needed (RFC 4180).
The same ledger and selection always produce the same bytes. The file is written next to its destination and then
renamed over it, so a failed export never leaves a partial file. The ledger is not changed; one audit event records
the scope, selection, row count and SHA-256 (never the path).
"""

from __future__ import annotations

import csv
import hashlib
import io
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from accounting.accounts import SUPPORTED_CURRENCIES
from accounting.register import REGISTER_COLUMNS
from accounting.reports import _date

NOT_FOUND = "Scope not found"
EMPTY = "No posted transactions match this selection; nothing was exported."
HST_LABELS = {"undetermined": "Undetermined", "included": "Included", "additional": "Additional", "exempt": "Exempt",
              "zero_rated": "Zero-rated"}
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_ROWS = (
    "SELECT t.transaction_date, t.payment_source, t.description, c.name AS expense_category, t.tax_category, "
    "t.withdrawal_hst_minor, t.deposit_hst_minor, t.withdrawal_ex_hst_minor, t.deposit_ex_hst_minor, t.hst_amount_minor, "
    "t.hst_treatment, t.net_amount_minor FROM transactions t "
    "LEFT JOIN expense_categories c ON c.id = t.category_id AND c.scope_id = t.scope_id "
    "WHERE t.scope_id = ? AND t.original_currency = ? {dates} ORDER BY t.transaction_date, t.rowid"
)


class ExportError(ValueError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _selection(connection: sqlite3.Connection, scope_id: str, date_from: str | None, date_to: str | None) -> tuple[str, list[Any]]:
    date_from, date_to = _date(date_from, "date_from"), _date(date_to, "date_to")  # ValueError -> 422
    if date_from and date_to and date_from > date_to:
        raise ValueError("date_from must not be after date_to")
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise ExportError(NOT_FOUND, 404)
    dates, params = "AND t.removed_at IS NULL ", []  # removed (duplicate) transactions are not part of the ledger
    if date_from:
        dates, params = dates + "AND t.transaction_date >= ? ", params + [date_from]
    if date_to:
        dates, params = dates + "AND t.transaction_date <= ? ", params + [date_to]
    return dates, params


def preview(connection: sqlite3.Connection, scope_id: str, date_from: str | None = None, date_to: str | None = None) -> dict[str, Any]:
    """How many posted transactions the selection holds, per currency (one file per currency)."""
    dates, params = _selection(connection, scope_id, date_from, date_to)
    rows = connection.execute(f"SELECT t.original_currency AS currency, COUNT(*) AS row_count FROM transactions t "
                              f"WHERE t.scope_id = ? {dates} GROUP BY t.original_currency ORDER BY t.original_currency",
                              [scope_id, *params]).fetchall()
    currencies = [{"currency": row["currency"], "row_count": row["row_count"]} for row in rows]
    return {"scope_id": scope_id, "date_from": date_from, "date_to": date_to,
            "row_count": sum(c["row_count"] for c in currencies), "currencies": currencies}


def _decimal(minor: int | None) -> str:
    if minor is None:
        return ""
    sign = "-" if minor < 0 else ""
    whole, cents = divmod(abs(minor), 100)
    return f"{sign}{whole}.{cents:02d}"


def _text(value: str | None) -> str:
    text = value or ""
    return "'" + text if text.startswith(_FORMULA_START) else text


def _cells(row: sqlite3.Row) -> list[str]:
    return [
        row["transaction_date"] or "", _text(row["payment_source"]), _text(row["description"]),
        _text(row["expense_category"]) if row["expense_category"] is not None else "Uncategorized", _text(row["tax_category"]),
        _decimal(row["withdrawal_hst_minor"]), _decimal(row["deposit_hst_minor"]), _decimal(row["withdrawal_ex_hst_minor"]),
        _decimal(row["deposit_ex_hst_minor"]), _decimal(row["hst_amount_minor"]),
        HST_LABELS.get(row["hst_treatment"], row["hst_treatment"] or ""), _decimal(row["net_amount_minor"]),
    ]


def register_csv(connection: sqlite3.Connection, scope_id: str, date_from: str | None = None, date_to: str | None = None,
                 currency: str | None = None) -> dict[str, Any]:
    """The export's bytes and facts for a selection; refuses an empty selection or one that mixes currencies."""
    if currency is not None and currency not in SUPPORTED_CURRENCIES:
        raise ValueError("currency is not supported")
    found = preview(connection, scope_id, date_from, date_to)
    available = [c["currency"] for c in found["currencies"]]
    if currency is None:
        if len(available) > 1:
            raise ExportError(f"This selection has more than one currency ({', '.join(available)}); choose one to export.", 409)
        currency = available[0] if available else None
    if currency not in available:
        raise ExportError(EMPTY, 409)
    dates, params = _selection(connection, scope_id, date_from, date_to)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(REGISTER_COLUMNS)
    count = 0
    for row in connection.execute(_ROWS.format(dates=dates), [scope_id, currency, *params]):
        writer.writerow(_cells(row))
        count += 1
    content = b"\xef\xbb\xbf" + buffer.getvalue().encode("utf-8")
    return {"content": content, "row_count": count, "currency": currency, "date_from": found["date_from"], "date_to": found["date_to"],
            "sha256": hashlib.sha256(content).hexdigest(), "size_bytes": len(content)}


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.relative_to(folder)
        return True
    except ValueError:
        return False


def check_destination(raw: str, database: Path, protected: list[Path]) -> Path:
    """A user-chosen ``.csv`` path that is safe to write: absolute, in an existing folder, not app data.

    Refused (ValueError -> 422): a relative path, another extension, a missing folder, an existing directory, the
    database's own folder, and anywhere inside a protected folder (evidence, backups).
    """
    path = Path(raw)
    if not path.is_absolute():
        raise ValueError("Choose a full path for the export file.")
    if path.suffix.lower() != ".csv":
        raise ValueError("The export file name must end in .csv.")
    path = path.resolve()
    if not path.parent.is_dir():
        raise ValueError("The folder for the export file does not exist.")
    if path.is_dir():
        raise ValueError("The export destination is a folder, not a file.")
    if path.parent == database.resolve().parent or any(_inside(path, folder.resolve()) for folder in protected):
        raise ValueError("Choose a folder outside the application's data, backup and evidence folders.")
    return path


def write_register_csv(connection: sqlite3.Connection, scope_id: str, destination: Path, date_from: str | None = None,
                       date_to: str | None = None, currency: str | None = None) -> dict[str, Any]:
    """Write the export atomically to an already checked destination and audit it."""
    export = register_csv(connection, scope_id, date_from, date_to, currency)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(temporary, "xb") as handle:
            handle.write(export["content"])
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise ExportError(f"The export file could not be written: {exc.strerror or exc}", 409) from exc
    from accounting.imports import _audit

    try:
        _audit(connection, "register_exported", "accounting_scope", scope_id,
               {"scope_id": scope_id, "row_count": export["row_count"], "currency": export["currency"],
                "date_from": export["date_from"], "date_to": export["date_to"], "sha256": export["sha256"]})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return {"file_name": destination.name, "path": str(destination), "row_count": export["row_count"], "currency": export["currency"],
            "date_from": export["date_from"], "date_to": export["date_to"], "size_bytes": export["size_bytes"], "sha256": export["sha256"]}
