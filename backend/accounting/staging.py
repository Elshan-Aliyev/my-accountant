"""Review of staged import rows: account assignment, corrections and the posting-eligibility gate.

Nothing here posts. Staged values in ``import_records`` are never modified; a row's review (account,
corrected values, confirmations, exclusion) lives in ``import_record_reviews`` and is combined with the
staged values into the row's *effective* values. Eligibility is computed only from database state, so the
same state always gives the same findings.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Any

from accounting.accounts import SUPPORTED_CURRENCIES
from accounting.imports import NOT_FOUND, ImportErrorDetail, _audit, _overlap_fingerprint, _require_batch

# Parser review reasons and what resolves them.
DATE_REASONS = {"missing_date", "unrecognized_date", "ambiguous_date", "missing_date_column"}
AMOUNT_REASONS = {"missing_amount", "unrecognized_amount", "fractional_minor_unit", "zero_amount", "missing_amount_column",
                  "multiple_amounts_without_headers", "multiple_currency_amounts", "ambiguous_direction",
                  "debit_sign_conflict", "credit_sign_conflict"}
CURRENCY_REASONS = {"missing_currency", "multiple_currency_amounts"}
NOT_TRANSACTION_REASONS = {"unrecognized_columns", "no_transaction_rows", "unreadable_page", "ocr_unavailable"}
CONFIRMABLE_REASONS = {"overlap_candidate", "cross_scope_duplicate"}
KNOWN_REASONS = DATE_REASONS | AMOUNT_REASONS | CURRENCY_REASONS | NOT_TRANSACTION_REASONS | CONFIRMABLE_REASONS

FINDINGS = {
    "account_missing": ("account_id", "Choose the account this transaction belongs to."),
    "account_inactive": ("account_id", "The assigned account is inactive. Choose an active account."),
    "account_currency_mismatch": ("currency", "The row's currency differs from the assigned account's currency."),
    "date_missing": ("transaction_date", "Enter the transaction date."),
    "date_invalid": ("transaction_date", "The transaction date is not a valid date (YYYY-MM-DD)."),
    "date_needs_review": ("transaction_date", "The original date could not be read reliably. Confirm or correct it."),
    "description_missing": ("description", "Enter a description."),
    "amount_missing": ("amount_minor", "Enter the amount."),
    "amount_invalid": ("amount_minor", "The amount must be greater than zero."),
    "direction_missing": ("direction", "Choose money out (debit) or money in (credit)."),
    "amount_needs_review": ("direction", "The original amount or its direction was unclear. Confirm the direction and amount."),
    "currency_missing": ("currency", "Choose the currency."),
    "currency_unsupported": ("currency", "This currency is not supported."),
    "currency_needs_review": ("currency", "The original currency was unclear. Confirm it."),
    "overlap_unconfirmed": ("overlap_confirmed", "This row may duplicate a row from another statement. Confirm it is separate, or exclude it."),
    "cross_scope_unconfirmed": ("cross_scope_confirmed", "This file was also imported in another accounting scope. Confirm this row belongs here, or exclude it."),
    "not_a_transaction": ("status", "This row is not a transaction that can be posted. Exclude it."),
    "unknown_review_reason": ("status", "This row has a review flag that cannot be resolved here. Exclude it."),
    "evidence_not_recorded": ("source", "No verified copy of the source file was recorded for this row, so it cannot be posted."),
}
BATCH_FINDINGS = {
    "batch_processing": "The import is still being processed.",
    "files_need_retry": "Some files in this import failed. Retry or review them first.",
    "files_not_processed": "Some files in this import have not been processed yet.",
    "no_rows_to_post": "There are no rows to post in this import.",
}
ROW_LIMIT = 200
POSTED = "This row has already been posted and can no longer be changed."
INACTIVE = "This account is inactive. Choose an active account."
PROCESSING = "This import is still being processed."
OVERRIDES = ("transaction_date", "description", "direction", "amount_minor", "currency")


class ReviewError(ValueError):
    """A safe, user-displayable conflict (HTTP 409)."""


_ROWS = (
    "SELECT r.id, r.source_locator, r.transaction_date, r.description, r.account_identifier, r.debit_minor, r.credit_minor, "
    "r.currency, r.record_json, r.review_reasons_json, r.overlap_fingerprint, f.document_id, b.id AS batch_id, b.scope_id, "
    "b.status AS batch_status, v.record_id AS reviewed, v.account_id, v.transaction_date AS o_date, v.description AS o_description, "
    "v.direction AS o_direction, v.amount_minor AS o_amount, v.currency AS o_currency, "
    "COALESCE(v.overlap_confirmed, 0) AS overlap_confirmed, COALESCE(v.cross_scope_confirmed, 0) AS cross_scope_confirmed, "
    "COALESCE(v.status, 'pending') AS review_status, a.name AS account_name, a.is_active AS account_active, "
    "a.currency AS account_currency, a.scope_id AS account_scope "
    "FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id JOIN import_batches b ON b.id = f.batch_id "
    "LEFT JOIN import_record_reviews v ON v.record_id = r.id LEFT JOIN bank_accounts a ON a.id = v.account_id "
)


def _evidence_recorded(connection: sqlite3.Connection, document_ids: set[str]) -> set[str]:
    if not document_ids:
        return set()
    marks = ",".join("?" * len(document_ids))
    return {row[0] for row in connection.execute(
        f"SELECT DISTINCT entity_id FROM audit_events WHERE action = 'import_evidence_preserved' AND entity_id IN ({marks})",
        tuple(document_ids))}


def _effective(row: sqlite3.Row) -> dict[str, Any]:
    unsigned = None
    try:
        unsigned = json.loads(row["record_json"] or "{}").get("unsigned_amount_minor")
    except ValueError:
        pass
    staged_direction = "debit" if row["debit_minor"] is not None else "credit" if row["credit_minor"] is not None else None
    staged_amount = row["debit_minor"] if row["debit_minor"] is not None else row["credit_minor"] if row["credit_minor"] is not None else unsigned
    pick = lambda override, staged: staged if override is None else override  # noqa: E731
    return {
        "transaction_date": pick(row["o_date"], row["transaction_date"]),
        "description": pick(row["o_description"], row["description"]),
        "direction": pick(row["o_direction"], staged_direction),
        "amount_minor": pick(row["o_amount"], staged_amount),
        "currency": pick(row["o_currency"], row["currency"]),
    }


def _valid_date(value: str) -> bool:
    try:
        return len(value) == 10 and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _corrected_overlap(connection: sqlite3.Connection, row: sqlite3.Row, effective: dict[str, Any]) -> bool:
    """Does a correction make this row match a row from another document (the importer's overlap rule)?"""
    if all(row[name] is None for name in ("o_date", "o_description", "o_direction", "o_amount", "o_currency")):
        return False
    amount = effective["amount_minor"]
    fingerprint = _overlap_fingerprint(row["scope_id"], {
        "account_identifier": row["account_identifier"], "description": effective["description"],
        "transaction_date": effective["transaction_date"], "currency": effective["currency"],
        "debit_minor": amount if effective["direction"] == "debit" else None,
        "credit_minor": amount if effective["direction"] == "credit" else None,
    })
    if not fingerprint or fingerprint == row["overlap_fingerprint"]:
        return False
    return connection.execute(
        "SELECT 1 FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id JOIN import_batches b ON b.id = f.batch_id "
        "WHERE b.scope_id = ? AND f.document_id <> ? AND r.overlap_fingerprint = ? LIMIT 1",
        (row["scope_id"], row["document_id"], fingerprint)).fetchone() is not None


def _findings(connection: sqlite3.Connection, row: sqlite3.Row, has_evidence: bool) -> list[dict[str, str]]:
    if row["review_status"] in ("excluded", "posted"):
        return []
    effective = _effective(row)
    reasons = set(json.loads(row["review_reasons_json"] or "[]"))
    codes: set[str] = set()
    if not row["account_id"] or row["account_scope"] != row["scope_id"]:
        codes.add("account_missing")
    elif not row["account_active"]:
        codes.add("account_inactive")
    if not effective["transaction_date"]:
        codes.add("date_missing")
    elif not _valid_date(effective["transaction_date"]):
        codes.add("date_invalid")
    if reasons & DATE_REASONS and row["o_date"] is None:
        codes.add("date_needs_review")
    if not (effective["description"] or "").strip():
        codes.add("description_missing")
    if effective["amount_minor"] is None:
        codes.add("amount_missing")
    elif effective["amount_minor"] <= 0:
        codes.add("amount_invalid")
    if effective["direction"] is None:
        codes.add("direction_missing")
    if reasons & AMOUNT_REASONS and row["o_direction"] is None:
        codes.add("amount_needs_review")
    if not effective["currency"]:
        codes.add("currency_missing")
    elif effective["currency"] not in SUPPORTED_CURRENCIES:
        codes.add("currency_unsupported")
    elif row["account_currency"] and effective["currency"] != row["account_currency"]:
        codes.add("account_currency_mismatch")
    if reasons & CURRENCY_REASONS and row["o_currency"] is None:
        codes.add("currency_needs_review")
    if ("overlap_candidate" in reasons or _corrected_overlap(connection, row, effective)) and not row["overlap_confirmed"]:
        codes.add("overlap_unconfirmed")
    if "cross_scope_duplicate" in reasons and not row["cross_scope_confirmed"]:
        codes.add("cross_scope_unconfirmed")
    if reasons & NOT_TRANSACTION_REASONS:
        codes.add("not_a_transaction")
    if reasons - KNOWN_REASONS:
        codes.add("unknown_review_reason")
    if not has_evidence:
        codes.add("evidence_not_recorded")
    return [{"code": code, "field": FINDINGS[code][0], "message": FINDINGS[code][1]} for code in sorted(codes)]


def _decorate(connection: sqlite3.Connection, row: sqlite3.Row, has_evidence: bool) -> dict[str, Any]:
    findings = _findings(connection, row, has_evidence)
    return {
        "review": {
            "account_id": row["account_id"], "account_name": row["account_name"],
            "transaction_date": row["o_date"], "description": row["o_description"], "direction": row["o_direction"],
            "amount_minor": row["o_amount"], "currency": row["o_currency"],
            "overlap_confirmed": bool(row["overlap_confirmed"]), "cross_scope_confirmed": bool(row["cross_scope_confirmed"]),
            "status": row["review_status"],
        },
        "effective": _effective(row),
        "findings": findings,
        "eligible": row["review_status"] == "pending" and not findings,
    }


def decorate_records(connection: sqlite3.Connection, scope_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add review state, effective values and findings to record payloads that are already scope-checked."""
    if not items:
        return items
    marks = ",".join("?" * len(items))
    rows = {row["id"]: row for row in connection.execute(
        _ROWS + f"WHERE b.scope_id = ? AND r.id IN ({marks})", (scope_id, *[item["id"] for item in items]))}
    evidence = _evidence_recorded(connection, {row["document_id"] for row in rows.values()})
    return [item | _decorate(connection, rows[item["id"]], rows[item["id"]]["document_id"] in evidence) for item in items]


def validate_batch(connection: sqlite3.Connection, scope_id: str, batch_id: str) -> dict[str, Any]:
    """Posting-eligibility report for a batch. Ready only when every row meant for posting passes."""
    _require_batch(connection, scope_id, batch_id)
    rows = connection.execute(_ROWS + "WHERE b.id = ? AND b.scope_id = ? ORDER BY r.rowid", (batch_id, scope_id)).fetchall()
    evidence = _evidence_recorded(connection, {row["document_id"] for row in rows})
    counts = {"rows": len(rows), "excluded": 0, "posted": 0, "ready": 0, "needs_attention": 0}
    attention: list[dict[str, Any]] = []
    for row in rows:
        if row["review_status"] in ("excluded", "posted"):
            counts[row["review_status"]] += 1
            continue
        findings = _findings(connection, row, row["document_id"] in evidence)
        if findings:
            counts["needs_attention"] += 1
            if len(attention) < ROW_LIMIT:
                attention.append({"record_id": row["id"], "source_locator": row["source_locator"], "findings": findings})
        else:
            counts["ready"] += 1
    batch = connection.execute("SELECT status FROM import_batches WHERE id = ?", (batch_id,)).fetchone()
    file_states = {row[0] for row in connection.execute("SELECT status FROM import_batch_files WHERE batch_id = ?", (batch_id,))}
    batch_codes = []
    if batch["status"] == "processing":
        batch_codes.append("batch_processing")
    if "failed" in file_states:
        batch_codes.append("files_need_retry")
    if file_states & {"discovered", "processing"}:
        batch_codes.append("files_not_processed")
    if counts["ready"] + counts["needs_attention"] == 0:
        batch_codes.append("no_rows_to_post")
    return {
        "batch_id": batch_id,
        "ready": not batch_codes and counts["needs_attention"] == 0,
        "counts": counts,
        "batch_findings": [{"code": code, "message": BATCH_FINDINGS[code]} for code in batch_codes],
        "rows": attention,
        "rows_truncated": counts["needs_attention"] > len(attention),
    }


def _row(connection: sqlite3.Connection, scope_id: str, record_id: str) -> sqlite3.Row:
    row = connection.execute(_ROWS + "WHERE b.scope_id = ? AND r.id = ?", (scope_id, record_id)).fetchone()
    if row is None:
        raise ImportErrorDetail(NOT_FOUND)
    return row


def review_record(connection: sqlite3.Connection, scope_id: str, record_id: str) -> dict[str, Any]:
    row = _row(connection, scope_id, record_id)
    return _decorate(connection, row, row["document_id"] in _evidence_recorded(connection, {row["document_id"]}))


def apply_review(connection: sqlite3.Connection, scope_id: str, record_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Apply validated changes to one staged row's review. No change writes nothing; failures write nothing."""
    row = _row(connection, scope_id, record_id)
    if row["batch_status"] == "processing":
        raise ReviewError(PROCESSING)
    if row["review_status"] == "posted":
        raise ReviewError(POSTED)
    if changes.get("account_id") is not None:
        account = connection.execute(
            "SELECT is_active FROM bank_accounts WHERE id = ? AND scope_id = ?", (changes["account_id"], scope_id)).fetchone()
        if account is None:
            raise ImportErrorDetail(NOT_FOUND)
        if not account["is_active"]:
            raise ReviewError(INACTIVE)
    current = {
        "account_id": row["account_id"], "transaction_date": row["o_date"], "description": row["o_description"],
        "direction": row["o_direction"], "amount_minor": row["o_amount"], "currency": row["o_currency"],
        "overlap_confirmed": bool(row["overlap_confirmed"]), "cross_scope_confirmed": bool(row["cross_scope_confirmed"]),
        "excluded": row["review_status"] == "excluded",
    }
    proposed = current | {key: value for key, value in changes.items() if key in current}
    changed = sorted(key for key in current if proposed[key] != current[key])
    if not changed:
        return review_record(connection, scope_id, record_id)
    values = (proposed["account_id"], proposed["transaction_date"], proposed["description"], proposed["direction"],
              proposed["amount_minor"], proposed["currency"], int(proposed["overlap_confirmed"]),
              int(proposed["cross_scope_confirmed"]), "excluded" if proposed["excluded"] else "pending")
    try:
        connection.execute(
            "INSERT INTO import_record_reviews(record_id, scope_id, account_id, transaction_date, description, direction, amount_minor, "
            "currency, overlap_confirmed, cross_scope_confirmed, status) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(record_id) DO UPDATE SET account_id = excluded.account_id, transaction_date = excluded.transaction_date, "
            "description = excluded.description, direction = excluded.direction, amount_minor = excluded.amount_minor, "
            "currency = excluded.currency, overlap_confirmed = excluded.overlap_confirmed, "
            "cross_scope_confirmed = excluded.cross_scope_confirmed, status = excluded.status, "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')",
            (record_id, scope_id, *values))
        # Field names and scope-owned identifiers only; corrected values (dates, amounts, text) are not copied.
        _audit(connection, "staged_row_reviewed", "import_record", record_id,
               {"scope_id": scope_id, "batch_id": row["batch_id"], "changed_fields": changed, "account_id": proposed["account_id"],
                "status": values[-1], "overlap_confirmed": proposed["overlap_confirmed"],
                "cross_scope_confirmed": proposed["cross_scope_confirmed"]})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return review_record(connection, scope_id, record_id)
