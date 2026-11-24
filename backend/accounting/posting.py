"""All-or-nothing posting of a validated import batch into the transaction ledger.

One ``BEGIN IMMEDIATE`` transaction holds SQLite's write lock from the already-posted check to the commit, so
concurrent attempts are serialized and the second one finds the first one's result. Inside it the batch is
revalidated from database state, every source file's evidence is re-read and hashed, and then all
transactions, their audit events, the posted review states and the batch's posting record are written. Any
failure rolls all of it back. ``import_batch_postings`` makes posting idempotent: a retry returns the original
result and writes nothing.

Mapping (no tax is inferred): the gross amount goes on the side that matches the effective direction (debit
= withdrawal, credit = deposit) with 0 on the other side; the ex-HST pair, HST amount, net amount, category
and tax category stay NULL and ``hst_treatment`` stays ``undetermined``. Staged values are never changed;
``source_record_id`` links each transaction to its staged row, and through it to the review, file and evidence.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from accounting.accounts import SUPPORTED_CURRENCIES
from accounting.evidence import EvidenceError, evidence_root, verify_evidence
from accounting.imports import _audit, _require_batch
from accounting.merchant_list import category_context
from accounting.staging import (
    _ROWS,
    ROW_LIMIT,
    _currency,
    _effective,
    _effective_overlaps,
    _evidence_recorded,
    _findings,
    _valid_date,
    effective_category,
    effective_tax,
    posting_summary,
    validate_batch,
)

POSTING_MESSAGES = {
    "batch_not_ready": "This import is not ready to post. Nothing was posted; resolve the listed rows first.",
    "evidence_unavailable": "The saved copy of a source file is missing, changed or unreadable, so nothing was posted. "
                            "Re-import the original file, or exclude its rows.",
    "posting_failed": "Posting could not be completed. Nothing was posted; you can try again.",
}
EVIDENCE_FINDING = {"code": "evidence_unverified", "field": "source",
                    "message": "The saved copy of this row's source file could not be verified."}


class PostingError(Exception):
    """Posting was refused or failed and nothing was written. ``detail()`` is safe to show (no paths or values)."""

    def __init__(self, code: str, rows: list[dict[str, Any]] | None = None,
                 batch_findings: list[dict[str, str]] | None = None, status: int = 409):
        super().__init__(code)
        self.code, self.rows, self.batch_findings, self.status = code, rows or [], batch_findings or [], status

    def detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": POSTING_MESSAGES[self.code], "rows": self.rows, "batch_findings": self.batch_findings}


def _verify_sources(connection: sqlite3.Connection, scope_id: str, rows: list[sqlite3.Row], root: Path) -> None:
    """Re-read every included row's evidence file now; the audit trail alone is not proof that it still exists."""
    files = connection.execute(
        "SELECT r.id AS record_id, r.source_locator, f.id AS file_id, f.sha256 AS file_sha256, f.document_id, "
        "d.sha256 AS document_sha256, d.scope_id AS document_scope FROM import_records r "
        "JOIN import_batch_files f ON f.id = r.batch_file_id LEFT JOIN source_documents d ON d.id = f.document_id "
        "WHERE r.id IN (SELECT value FROM json_each(?)) ORDER BY r.rowid",
        (json.dumps([row["id"] for row in rows]),)).fetchall()
    verdicts: dict[str, bool] = {}
    for item in files:
        if item["file_id"] in verdicts:
            continue
        consistent = (item["document_sha256"] is not None and item["document_scope"] == scope_id
                      and item["file_sha256"] == item["document_sha256"])
        try:
            if consistent:
                verify_evidence(root, scope_id, item["document_id"], item["document_sha256"])
            verdicts[item["file_id"]] = consistent
        except EvidenceError:
            verdicts[item["file_id"]] = False
    failed = [{"record_id": item["record_id"], "source_locator": item["source_locator"], "findings": [EVIDENCE_FINDING]}
              for item in files if not verdicts[item["file_id"]]]
    if failed:
        raise PostingError("evidence_unavailable", failed[:ROW_LIMIT])


def _postable(row: sqlite3.Row, effective: dict[str, Any], scope_id: str) -> bool:
    """Last check of what is about to be written (the gate has already passed under the same lock)."""
    return bool(
        row["account_id"] and row["account_scope"] == scope_id and row["account_active"]
        and effective["transaction_date"] and _valid_date(effective["transaction_date"])
        and (effective["description"] or "").strip()
        and effective["direction"] in ("debit", "credit")
        and isinstance(effective["amount_minor"], int) and effective["amount_minor"] > 0
        and effective["currency"] in SUPPORTED_CURRENCIES and effective["currency"] == row["account_currency"]
        and (not row["category_id"] or bool(row["category_active"]))
        and (not row["tax_category_id"] or bool(row["tax_active"])))


def _post(connection: sqlite3.Connection, scope_id: str, batch_id: str, root: Path) -> dict[str, Any]:
    validation = validate_batch(connection, scope_id, batch_id)
    blocking_codes = {"batch_processing", "files_not_processed", "already_posted"}
    blocking_findings = [finding for finding in validation["batch_findings"] if finding["code"] in blocking_codes]
    if blocking_findings:
        raise PostingError("batch_not_ready", validation["rows"], blocking_findings)
    pending = [row for row in connection.execute(
        _ROWS + "WHERE b.id = ? AND b.scope_id = ? ORDER BY r.rowid", (batch_id, scope_id)
    ) if row["review_status"] == "pending"]
    evidence = _evidence_recorded(connection, {row["document_id"] for row in pending})
    overlaps = _effective_overlaps(connection, scope_id, pending)
    rows = [row for row in pending if not _findings(row, row["document_id"] in evidence, row["id"] in overlaps)]
    if not rows:
        prior_count = connection.execute(
            "SELECT COUNT(*) FROM transactions t JOIN import_records r ON r.id=t.source_record_id "
            "JOIN import_batch_files f ON f.id=r.batch_file_id WHERE f.batch_id=? AND t.scope_id=?",
            (batch_id, scope_id),
        ).fetchone()[0]
        unfinished_files = connection.execute(
            "SELECT COUNT(*) FROM import_batch_files WHERE batch_id=? AND status IN ('failed','discovered','processing')",
            (batch_id,),
        ).fetchone()[0]
        if pending or not prior_count or unfinished_files:
            raise PostingError("batch_not_ready", validation["rows"], validation["batch_findings"])
        excluded = validation["counts"]["excluded"]
        connection.execute("INSERT INTO import_batch_postings(batch_id, scope_id, posted_count, excluded_count) VALUES (?,?,?,?)",
                           (batch_id, scope_id, prior_count, excluded))
        transaction_ids = [row[0] for row in connection.execute(
            "SELECT t.id FROM transactions t JOIN import_records r ON r.id=t.source_record_id "
            "JOIN import_batch_files f ON f.id=r.batch_file_id WHERE f.batch_id=? AND t.scope_id=? ORDER BY r.rowid",
            (batch_id, scope_id),
        )]
        _audit(connection, "import_batch_posted", "import_batch", batch_id,
               {"scope_id": scope_id, "posted_count": prior_count, "excluded_count": excluded,
                "transaction_ids": transaction_ids})
        return posting_summary(connection, scope_id, batch_id) | {"already_posted": False}
    _verify_sources(connection, scope_id, rows, root)
    context = category_context(connection, scope_id)
    transaction_ids = []
    for row in rows:
        effective = _effective(row)
        if not _postable(row, effective, scope_id):
            raise PostingError("batch_not_ready", [{"record_id": row["id"], "source_locator": row["source_locator"], "findings": []}])
        transaction_id = str(uuid.uuid4())
        amount, withdrawal = effective["amount_minor"], effective["direction"] == "debit"
        category = effective_category(row, context)  # the row's own choice, else its vendor rule, else the merchant list
        tax = effective_tax(row)  # only the row's explicit choice; no choice -> undetermined, nothing calculated
        calc = tax["calculation"]
        if tax["id"] and calc is None:
            raise PostingError("batch_not_ready", [{"record_id": row["id"], "source_locator": row["source_locator"], "findings": []}])
        connection.execute(
            "INSERT INTO transactions(id, scope_id, account_id, transaction_date, payment_source, description, category_id, "
            "original_amount_minor, original_currency, original_amount_kind, withdrawal_hst_minor, deposit_hst_minor, "
            "withdrawal_ex_hst_minor, deposit_ex_hst_minor, hst_amount_minor, net_amount_minor, hst_treatment, tax_category, "
            "tax_category_id, tax_rate_bp, source_record_id, category_source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (transaction_id, scope_id, row["account_id"], effective["transaction_date"], row["account_name"],
             effective["description"].strip(), category["id"], amount, effective["currency"], effective["direction"],
             amount if withdrawal else 0, 0 if withdrawal else amount,
             calc["withdrawal_ex_hst_minor"] if calc else None, calc["deposit_ex_hst_minor"] if calc else None,
             calc["hst_amount_minor"] if calc else None, calc["net_amount_minor"] if calc else None,
             calc["hst_treatment"] if calc else "undetermined", tax["name"], tax["id"], calc["tax_rate_bp"] if calc else None, row["id"],
             category["source"] if category["id"] else None))
        _audit(connection, "transaction_posted", "transaction", transaction_id,
               {"scope_id": scope_id, "batch_id": batch_id, "source_record_id": row["id"], "account_id": row["account_id"],
                "account_source": row["account_source"], "currency_source": _currency(row)[1],
                "category_id": category["id"], "category_source": category["source"], "rule_id": category["rule_id"],
                "tax_category_id": tax["id"], "hst_treatment": calc["hst_treatment"] if calc else "undetermined",
                "tax_rate_bp": calc["tax_rate_bp"] if calc else None, "tax_method": calc["method"] if calc else None})
        transaction_ids.append(transaction_id)
    connection.executemany(
        "UPDATE import_record_reviews SET status = 'posted', updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
        "WHERE record_id = ? AND status = 'pending'", [(row["id"],) for row in rows])
    remaining = connection.execute(
        _ROWS + "WHERE b.id=? AND b.scope_id=? AND COALESCE(v.status,'pending')='pending'",
        (batch_id, scope_id),
    ).fetchall()
    unfinished_files = connection.execute(
        "SELECT COUNT(*) FROM import_batch_files WHERE batch_id=? AND status IN ('failed','discovered','processing')",
        (batch_id,),
    ).fetchone()[0]
    if remaining or unfinished_files:
        excluded = connection.execute(
            "SELECT COUNT(*) FROM import_record_reviews v JOIN import_records r ON r.id=v.record_id "
            "JOIN import_batch_files f ON f.id=r.batch_file_id WHERE f.batch_id=? AND v.status='excluded'",
            (batch_id,),
        ).fetchone()[0]
        _audit(connection, "import_batch_partially_posted", "import_batch", batch_id,
               {"scope_id": scope_id, "posted_count": len(transaction_ids), "remaining_count": len(remaining),
                "excluded_count": excluded, "transaction_ids": transaction_ids})
        return {"batch_id": batch_id, "scope_id": scope_id, "status": "partial", "posted_count": len(transaction_ids),
                "excluded_count": excluded, "posted_at": None, "transaction_ids": transaction_ids,
                "remaining_count": len(remaining), "remaining_files": unfinished_files, "already_posted": False}

    excluded = validation["counts"]["excluded"]
    total_posted = connection.execute(
        "SELECT COUNT(*) FROM transactions t JOIN import_records r ON r.id=t.source_record_id "
        "JOIN import_batch_files f ON f.id=r.batch_file_id WHERE f.batch_id=? AND t.scope_id=?",
        (batch_id, scope_id),
    ).fetchone()[0]
    connection.execute("INSERT INTO import_batch_postings(batch_id, scope_id, posted_count, excluded_count) VALUES (?,?,?,?)",
                       (batch_id, scope_id, total_posted, excluded))
    _audit(connection, "import_batch_posted", "import_batch", batch_id,
           {"scope_id": scope_id, "posted_count": total_posted, "excluded_count": excluded, "transaction_ids": transaction_ids})
    return posting_summary(connection, scope_id, batch_id) | {"already_posted": False}


def _rollback(connection: sqlite3.Connection) -> None:
    if connection.in_transaction:
        connection.rollback()


def _record_rejection(connection: sqlite3.Connection, scope_id: str, batch_id: str, error: PostingError) -> None:
    """Best effort, in its own transaction after the rollback, so it can never accompany posted data."""
    try:
        _audit(connection, "import_batch_post_rejected", "import_batch", batch_id,
               {"scope_id": scope_id, "code": error.code, "row_count": len(error.rows)})
        connection.commit()
    except sqlite3.Error:
        _rollback(connection)  # the refusal itself is still reported to the caller


def post_batch(connection: sqlite3.Connection, scope_id: str, batch_id: str, evidence_dir: Path | None = None) -> dict[str, Any]:
    """Post every included row of a ready batch, all or nothing. Returns the posting; a retry returns the same."""
    _require_batch(connection, scope_id, batch_id)  # another scope's batch: generic 404, nothing written
    try:
        connection.execute("BEGIN IMMEDIATE")
        if existing := posting_summary(connection, scope_id, batch_id):
            _rollback(connection)
            return existing | {"already_posted": True}
        try:
            root = evidence_dir or evidence_root(connection)
        except EvidenceError as exc:
            raise PostingError("evidence_unavailable") from exc
        result = _post(connection, scope_id, batch_id, root)
        connection.commit()
        return result
    except PostingError as exc:
        _rollback(connection)
        _record_rejection(connection, scope_id, batch_id, exc)
        raise
    except sqlite3.Error as exc:
        _rollback(connection)
        error = PostingError("posting_failed", status=500)
        _record_rejection(connection, scope_id, batch_id, error)
        raise error from exc
    except BaseException:
        _rollback(connection)
        raise
