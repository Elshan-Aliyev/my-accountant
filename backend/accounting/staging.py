"""Review of staged import rows: account assignment, corrections and the posting-eligibility gate.

Nothing here posts. Staged values in ``import_records`` are never modified; a row's review (account,
corrected values, confirmations, exclusion) lives in ``import_record_reviews`` and is combined with the
staged values into the row's *effective* values. Eligibility is computed only from database state, so the
same state always gives the same findings.

A row's account is the user's choice, else the scope's account whose account number matches the number printed
on the row (``account_source`` "user" / "statement"). Its currency is the user's correction, else the currency
stated in the file, else the account's currency, else the default currency setting (``currency_source``
"review" / "file" / "account" / "default"); a row whose file shows several currencies still needs the user.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date
from typing import Any

from accounting.accounts import SUPPORTED_CURRENCIES
from accounting.db import account_number_sql
from accounting.categories import CategoryError, merchant_key, remember_rule, require_active_category, rule_for
from accounting.merchant_list import CategoryContext, category_context
from accounting.tax import TaxCategoryError, calculate, explain, require_active_tax_category
from accounting.imports import NOT_FOUND, ImportErrorDetail, _audit, _require_batch

# Parser review reasons and what resolves them.
DATE_REASONS = {"missing_date", "unrecognized_date", "ambiguous_date", "missing_date_column", "conflicting_date_formats",
                "date_outside_statement_period"}
AMOUNT_REASONS = {"missing_amount", "unrecognized_amount", "fractional_minor_unit", "zero_amount", "missing_amount_column",
                  "multiple_amounts_without_headers", "multiple_currency_amounts", "ambiguous_direction",
                  "debit_sign_conflict", "credit_sign_conflict"}
STATEMENT_REASONS = {"statement_totals_unreconciled"}
CURRENCY_REASONS = {"missing_currency", "multiple_currency_amounts"}
# A missing currency is resolved by any fallback; several currencies on one row always need the user's choice.
AMBIGUOUS_CURRENCY_REASONS = {"multiple_currency_amounts"}
NOT_TRANSACTION_REASONS = {"unrecognized_columns", "no_transaction_rows", "unreadable_page", "ocr_unavailable"}
CONFIRMABLE_REASONS = {"overlap_candidate", "cross_scope_duplicate"}
KNOWN_REASONS = DATE_REASONS | AMOUNT_REASONS | CURRENCY_REASONS | STATEMENT_REASONS | NOT_TRANSACTION_REASONS | CONFIRMABLE_REASONS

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
    "category_inactive": ("category_id", "The chosen category is inactive. Choose an active category or leave the row uncategorized."),
    "tax_category_inactive": ("tax_category_id", "The chosen tax category is inactive. Choose an active one or leave the tax undetermined."),
}
BATCH_FINDINGS = {
    "batch_processing": "The import is still being processed.",
    "files_need_retry": "Some files in this import failed. Retry or review them first.",
    "files_not_processed": "Some files in this import have not been processed yet.",
    "no_rows_to_post": "There are no rows to post in this import.",
    "only_duplicate_files": "Every file in this import had already been imported, so it adds no rows. Their rows are in the "
                            "earlier import of the same files; open that one to review and post them.",
    "already_posted": "This import has been posted.",
}
ROW_LIMIT = 200
POSTED = "This row has already been posted and can no longer be changed."
INACTIVE = "This account is inactive. Choose an active account."
REMEMBER_NEEDS = "Choose a category and make sure the row has a description before remembering it."
PROCESSING = "This import is still being processed."
BATCH_POSTED = "This import has been posted, so its rows can no longer be changed."
OVERRIDES = ("transaction_date", "description", "direction", "amount_minor", "currency")


class ReviewError(ValueError):
    """A safe, user-displayable conflict (HTTP 409)."""


# Only active accounts are eligible. A four-digit statement suffix is accepted only when unique among active accounts.
_STATEMENT_NUMBER = account_number_sql("r.account_identifier")
_STATEMENT_SUFFIX = f"substr({_STATEMENT_NUMBER}, -4)"
_NUMBER_MATCH = (
    f"m.scope_id = b.scope_id AND m.is_active = 1 AND ("
    f"m.account_number_key = {_STATEMENT_NUMBER} OR ("
    f"{_STATEMENT_SUFFIX} GLOB '[0-9][0-9][0-9][0-9]' "
    f"AND (length({_STATEMENT_NUMBER}) = 4 OR {_STATEMENT_NUMBER} GLOB '*[*X]*') "
    f"AND substr(m.account_number_key, -4) = {_STATEMENT_SUFFIX} "
    "AND (SELECT COUNT(*) FROM bank_accounts matched "
    "WHERE matched.scope_id = b.scope_id AND matched.is_active = 1 "
    f"AND substr(matched.account_number_key, -4) = {_STATEMENT_SUFFIX}) = 1))"
)
_DEFAULT_CURRENCY = "(SELECT json_extract(value_json, '$') FROM application_settings WHERE key = 'default_currency')"

_ROWS = (
    "SELECT r.id, r.source_locator, r.transaction_date, r.description, r.account_identifier, r.debit_minor, r.credit_minor, "
    "r.currency, r.record_json, r.review_reasons_json, r.overlap_fingerprint, f.document_id, b.id AS batch_id, b.scope_id, "
    "b.status AS batch_status, v.record_id AS reviewed, COALESCE(v.account_id, m.id) AS account_id, v.account_id AS o_account_id, "
    "CASE WHEN v.account_id IS NOT NULL THEN 'user' WHEN m.id IS NOT NULL THEN 'statement' END AS account_source, "
    f"{_DEFAULT_CURRENCY} AS default_currency, "
    "v.transaction_date AS o_date, v.description AS o_description, "
    "v.direction AS o_direction, v.amount_minor AS o_amount, v.currency AS o_currency, "
    "COALESCE(v.overlap_confirmed, 0) AS overlap_confirmed, COALESCE(v.cross_scope_confirmed, 0) AS cross_scope_confirmed, "
    "COALESCE(v.status, 'pending') AS review_status, a.name AS account_name, a.is_active AS account_active, "
    "a.currency AS account_currency, a.scope_id AS account_scope, "
    "v.category_id, cat.name AS category_name, cat.is_active AS category_active, "
    "v.tax_category_id, tc.name AS tax_name, tc.treatment AS tax_treatment, tc.rate_bp AS tax_rate_bp, tc.is_active AS tax_active "
    "FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id JOIN import_batches b ON b.id = f.batch_id "
    "LEFT JOIN import_record_reviews v ON v.record_id = r.id "
    f"LEFT JOIN bank_accounts m ON v.account_id IS NULL AND {_NUMBER_MATCH} "
    "LEFT JOIN bank_accounts a ON a.id = COALESCE(v.account_id, m.id) "
    "LEFT JOIN expense_categories cat ON cat.id = v.category_id AND cat.scope_id = b.scope_id "
    "LEFT JOIN tax_categories tc ON tc.id = v.tax_category_id AND tc.scope_id = b.scope_id "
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
        "currency": _currency(row)[0],
    }


def _currency(row: sqlite3.Row) -> tuple[str | None, str | None]:
    """(effective currency, where it came from): review, file, account, default; (None, None) when none applies."""
    if row["o_currency"] is not None:
        return row["o_currency"], "review"
    if row["currency"]:
        return row["currency"], "file"
    if set(json.loads(row["review_reasons_json"] or "[]")) & AMBIGUOUS_CURRENCY_REASONS:
        return None, None  # several currencies were printed: no fallback picks one of them
    if row["account_id"] and row["account_scope"] == row["scope_id"] and row["account_currency"]:
        return row["account_currency"], "account"
    if row["default_currency"]:
        return row["default_currency"], "default"
    return None, None


def _valid_date(value: str) -> bool:
    try:
        return len(value) == 10 and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _match_keys(identifier: str | None, account_id: str | None, effective: dict[str, Any]) -> set[tuple]:
    """Exact-match keys on effective values: the importer's statement key and, once assigned, the account key.

    Same normalization as the importer's overlap fingerprint; nothing fuzzy, and nothing missing is inferred.
    """
    fields = (effective["transaction_date"], re.sub(r"\s+", " ", (effective["description"] or "").strip()).casefold(),
              effective["direction"], effective["amount_minor"], (effective["currency"] or "").upper())
    if not all(fields):
        return set()
    keys = set()
    if statement := re.sub(r"\s+", "", identifier or "").casefold():
        keys.add(("statement", statement, *fields))
    if account_id:
        keys.add(("account", account_id, *fields))
    return keys


# Changed from what the importer fingerprinted: a correction, or no stated currency (the importer skips those rows).
_CORRECTED = ("(v.transaction_date IS NOT NULL OR v.description IS NOT NULL OR v.direction IS NOT NULL OR v.amount_minor IS NOT NULL "
              "OR v.currency IS NOT NULL OR r.currency IS NULL)")
_STAGED_AMOUNT = ("COALESCE(r.debit_minor, r.credit_minor, "
                  "CASE WHEN json_valid(r.record_json) THEN json_extract(r.record_json, '$.unsigned_amount_minor') END)")
# Non-excluded staged rows of a scope whose effective (date, amount) may be in :dates x :amounts, with their
# effective values. Rows without a date or amount correction are narrowed on the date index and the amount
# before any join; corrected rows come from the (small) reviews table.
_CANDIDATES = (
    "SELECT r.id, f.document_id, r.account_identifier, COALESCE(v.account_id, m.id) AS account_id, COALESCE(v.status, 'pending') AS status, "
    f"{_CORRECTED} AS corrected, COALESCE(v.transaction_date, r.transaction_date) AS transaction_date, "
    "COALESCE(v.description, r.description) AS description, "
    "COALESCE(v.direction, CASE WHEN r.debit_minor IS NOT NULL THEN 'debit' WHEN r.credit_minor IS NOT NULL THEN 'credit' END) AS direction, "
    f"COALESCE(v.amount_minor, {_STAGED_AMOUNT}) AS amount_minor, COALESCE(v.currency, r.currency, "
    "CASE WHEN r.review_reasons_json NOT LIKE '%multiple_currency_amounts%' THEN COALESCE(a.currency, "
    f"{_DEFAULT_CURRENCY}) END) AS currency "
    "FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id JOIN import_batches b ON b.id = f.batch_id "
    "LEFT JOIN import_record_reviews v ON v.record_id = r.id "
    f"LEFT JOIN bank_accounts m ON v.account_id IS NULL AND {_NUMBER_MATCH} "
    "LEFT JOIN bank_accounts a ON a.id = COALESCE(v.account_id, m.id) AND a.scope_id = b.scope_id "
    "WHERE b.scope_id = :scope AND COALESCE(v.status, 'pending') <> 'excluded' AND ("
    f"(r.transaction_date IN (SELECT value FROM json_each(:dates)) AND {_STAGED_AMOUNT} IN (SELECT value FROM json_each(:amounts)) "
    "AND v.transaction_date IS NULL AND v.amount_minor IS NULL) "
    "OR r.id IN (SELECT record_id FROM import_record_reviews WHERE scope_id = :scope "
    "AND (transaction_date IS NOT NULL OR amount_minor IS NOT NULL)))"
)
# Ledger transactions of a scope; one without a staged source counts as its own document.
_LEDGER = (
    "SELECT t.account_id, t.transaction_date, t.description, t.original_amount_kind AS direction, t.original_amount_minor AS amount_minor, "
    "t.original_currency AS currency, COALESCE(f.document_id, 'ledger:' || t.id) AS document_id FROM transactions t "
    "LEFT JOIN import_records r ON r.id = t.source_record_id LEFT JOIN import_batch_files f ON f.id = r.batch_file_id "
    "WHERE t.scope_id = :scope AND t.transaction_date IN (SELECT value FROM json_each(:dates)) "
    "AND t.original_amount_minor IN (SELECT value FROM json_each(:amounts))"
)
# Only a (date, amount) pair seen in two documents can hold a match, so exact matching is limited to those.
_COLLISIONS = (
    f"SELECT transaction_date, amount_minor FROM (SELECT document_id, transaction_date, amount_minor FROM ({_CANDIDATES}) "
    f"UNION ALL SELECT document_id, transaction_date, amount_minor FROM ({_LEDGER})) "
    "WHERE transaction_date IN (SELECT value FROM json_each(:dates)) AND amount_minor IN (SELECT value FROM json_each(:amounts)) "
    "GROUP BY transaction_date, amount_minor HAVING COUNT(DISTINCT document_id) > 1"
)


def _effective_pair(row: sqlite3.Row) -> tuple[Any, Any]:
    """(date, amount) of the effective values, the cheap part of the match key."""
    amount = row["o_amount"] if row["o_amount"] is not None else row["debit_minor"] if row["debit_minor"] is not None else row["credit_minor"]
    if amount is None:
        amount = _effective(row)["amount_minor"]
    return (row["o_date"] if row["o_date"] is not None else row["transaction_date"]), amount


def _effective_overlaps(connection: sqlite3.Connection, scope_id: str, rows: list[sqlite3.Row]) -> set[str]:
    """IDs of pending rows whose effective values match a row or transaction from another document in the scope.

    The importer already flags uncorrected rows that match on the statement key (``overlap_candidate``), so
    that pair is left to its flag unless the other row is posted. Everything the importer could not see is
    flagged here: corrected values on either side, a match on the assigned account across different statement
    labels, and any match with a posted row or ledger transaction. Excluded rows never count; rows from the
    same document never count (identical lines in one statement are separate, e.g. recurring payments).
    """
    pending = {row["id"]: (row, _effective_pair(row)) for row in rows if row["review_status"] == "pending"}
    pairs = {pair for _, pair in pending.values() if pair[0] and pair[1]}
    if not pairs:
        return set()
    query = {"scope": scope_id, "dates": json.dumps(sorted({d for d, _ in pairs})), "amounts": json.dumps(sorted({a for _, a in pairs}))}
    collisions = {tuple(pair) for pair in connection.execute(_COLLISIONS, query)} & pairs
    if not collisions:
        return set()
    targets = {}
    for record_id, (row, pair) in pending.items():
        if pair in collisions:
            corrected = (any(row[name] is not None for name in ("o_date", "o_description", "o_direction", "o_amount", "o_currency"))
                         or not row["currency"])
            targets[record_id] = (_match_keys(row["account_identifier"], row["account_id"], _effective(row)), row["document_id"], corrected)
    query = {"scope": scope_id, "dates": json.dumps(sorted({d for d, _ in collisions})),
             "amounts": json.dumps(sorted({a for _, a in collisions}))}
    index: dict[tuple, list[tuple]] = {}  # key -> (document, corrected or posted, all keys of that row)
    for other in connection.execute(_CANDIDATES, query):
        other_keys = _match_keys(other["account_identifier"], other["account_id"], dict(other))
        for key in other_keys:
            index.setdefault(key, []).append((other["document_id"], bool(other["corrected"]) or other["status"] == "posted", other_keys))
    for tx in connection.execute(_LEDGER, query):
        tx_keys = _match_keys(None, tx["account_id"], dict(tx))
        for key in tx_keys:
            index.setdefault(key, []).append((tx["document_id"], True, tx_keys))
    flagged = set()
    for record_id, (keys, document_id, corrected) in targets.items():
        for key in keys:
            for other_document, other_changed, other_keys in index.get(key, ()):
                if other_document == document_id:
                    continue
                if not (corrected or other_changed) and any(k[0] == "statement" for k in keys & other_keys):
                    continue  # both as imported and on the same statement key: the importer's own rule covers it
                flagged.add(record_id)
    return flagged


def _findings(row: sqlite3.Row, has_evidence: bool, overlapped: bool) -> list[dict[str, str]]:
    if row["review_status"] in ("excluded", "posted"):
        return []
    effective = _effective(row)
    reasons = set(json.loads(row["review_reasons_json"] or "[]"))
    if reasons & NOT_TRANSACTION_REASONS:
        # Not a transaction (an unread page, unrecognised columns...): excluding it is the only thing to do, so the
        # missing account, date, amount... that follow from it are not listed as separate tasks.
        return [{"code": "not_a_transaction", "field": FINDINGS["not_a_transaction"][0], "message": FINDINGS["not_a_transaction"][1]}]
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
    if reasons & AMBIGUOUS_CURRENCY_REASONS and row["o_currency"] is None:
        codes.add("currency_needs_review")
    if ("overlap_candidate" in reasons or overlapped) and not row["overlap_confirmed"]:
        codes.add("overlap_unconfirmed")
    if "cross_scope_duplicate" in reasons and not row["cross_scope_confirmed"]:
        codes.add("cross_scope_unconfirmed")
    if reasons & NOT_TRANSACTION_REASONS:
        codes.add("not_a_transaction")
    if reasons - KNOWN_REASONS:
        codes.add("unknown_review_reason")
    if not has_evidence:
        codes.add("evidence_not_recorded")
    if row["category_id"] and not row["category_active"]:
        codes.add("category_inactive")
    if row["tax_category_id"] and not row["tax_active"]:
        codes.add("tax_category_inactive")
    return [{"code": code, "field": FINDINGS[code][0], "message": FINDINGS[code][1]} for code in sorted(codes)]


def _suggested_category(row: sqlite3.Row, context: CategoryContext) -> dict[str, Any] | None:
    """What a vendor rule (exact key, then merchant key), else the built-in list, gives this row; None for nothing."""
    effective = _effective(row)
    rule = rule_for(context.rules, effective["description"])
    if rule:
        return {"id": rule["category_id"], "name": rule["category_name"], "source": "rule", "rule_id": rule["rule_id"], "match": rule["match"]}
    listed = context.builtin_for(effective["description"], effective["direction"])
    if listed:
        return {"id": listed["category_id"], "name": listed["category_name"], "source": "builtin", "rule_id": None, "match": listed["match"]}
    return None


def effective_category(row: sqlite3.Row, context: CategoryContext) -> dict[str, Any]:
    """The row's own category choice, else the active vendor rule for its effective description (exact key, then
    merchant key), else the built-in merchant list when the scope uses it (money out only), else none.

    ``rule_match`` is the key the rule or list entry matched on. A choice of the row's own that differs from what
    the rule or list gives is an exception for this row only: ``overrides`` names what it replaces, and the rule
    and list are unchanged.
    """
    suggested = _suggested_category(row, context)
    if row["category_id"]:
        overrides = ({"name": suggested["name"], "source": suggested["source"], "match": suggested["match"]}
                     if suggested and suggested["id"] != row["category_id"] else None)
        return {"id": row["category_id"], "name": row["category_name"], "source": "user", "rule_id": None, "rule_match": None,
                "overrides": overrides}
    if suggested:
        return {"id": suggested["id"], "name": suggested["name"], "source": suggested["source"], "rule_id": suggested["rule_id"],
                "rule_match": suggested["match"], "overrides": None}
    return {"id": None, "name": None, "source": None, "rule_id": None, "rule_match": None, "overrides": None}


def effective_tax(row: sqlite3.Row) -> dict[str, Any]:
    """The row's explicit tax choice (never a rule) and, when the inputs allow, the calculated HST with its explanation."""
    if not row["tax_category_id"]:
        return {"id": None, "name": None, "treatment": "undetermined", "rate_bp": None, "source": None, "calculation": None,
                "explanation": explain(None, None, None, None)}
    effective = _effective(row)
    try:
        calculation = calculate(effective["amount_minor"], effective["direction"], row["tax_treatment"], row["tax_rate_bp"])
    except ValueError:
        calculation = None  # e.g. a non-positive amount: reported by its own finding, never shown as zero tax
    return {"id": row["tax_category_id"], "name": row["tax_name"], "treatment": row["tax_treatment"], "rate_bp": row["tax_rate_bp"],
            "source": "user", "calculation": calculation,
            "explanation": explain(effective["amount_minor"], row["tax_treatment"], row["tax_rate_bp"], calculation)}


def _decorate(row: sqlite3.Row, has_evidence: bool, overlapped: bool, context: CategoryContext) -> dict[str, Any]:
    findings = _findings(row, has_evidence, overlapped)
    return {
        "category": effective_category(row, context),
        "tax": effective_tax(row),
        "review": {
            "account_id": row["account_id"], "account_name": row["account_name"], "account_source": row["account_source"],
            "category_id": row["category_id"],
            "tax_category_id": row["tax_category_id"],
            "transaction_date": row["o_date"], "description": row["o_description"], "direction": row["o_direction"],
            "amount_minor": row["o_amount"], "currency": row["o_currency"],
            "overlap_confirmed": bool(row["overlap_confirmed"]), "cross_scope_confirmed": bool(row["cross_scope_confirmed"]),
            "status": row["review_status"],
        },
        "effective": _effective(row),
        "currency_source": _currency(row)[1],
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
    overlapped = _effective_overlaps(connection, scope_id, list(rows.values()))
    context = category_context(connection, scope_id)
    return [item | _decorate(rows[item["id"]], rows[item["id"]]["document_id"] in evidence, item["id"] in overlapped, context)
            for item in items]


def validate_batch(connection: sqlite3.Connection, scope_id: str, batch_id: str) -> dict[str, Any]:
    """Posting-eligibility report for a batch. Ready only when every row meant for posting passes."""
    _require_batch(connection, scope_id, batch_id)
    rows = connection.execute(_ROWS + "WHERE b.id = ? AND b.scope_id = ? ORDER BY r.rowid", (batch_id, scope_id)).fetchall()
    evidence = _evidence_recorded(connection, {row["document_id"] for row in rows})
    overlapped = _effective_overlaps(connection, scope_id, rows)
    counts = {"rows": len(rows), "excluded": 0, "posted": 0, "ready": 0, "needs_attention": 0}
    attention: list[dict[str, Any]] = []
    not_transactions = 0
    for row in rows:
        if row["review_status"] in ("excluded", "posted"):
            counts[row["review_status"]] += 1
            continue
        findings = _findings(row, row["document_id"] in evidence, row["id"] in overlapped)
        if findings:
            counts["needs_attention"] += 1
            not_transactions += findings[0]["code"] == "not_a_transaction"
            if len(attention) < ROW_LIMIT:
                attention.append({"record_id": row["id"], "source_locator": row["source_locator"], "findings": findings})
        else:
            counts["ready"] += 1
    batch = connection.execute("SELECT status FROM import_batches WHERE id = ?", (batch_id,)).fetchone()
    file_states = {row[0] for row in connection.execute("SELECT status FROM import_batch_files WHERE batch_id = ?", (batch_id,))}
    posting = posting_summary(connection, scope_id, batch_id)
    batch_codes = ["already_posted"] if posting else []
    if batch["status"] == "processing":
        batch_codes.append("batch_processing")
    if "failed" in file_states:
        batch_codes.append("files_need_retry")
    if file_states & {"discovered", "processing"}:
        batch_codes.append("files_not_processed")
    if counts["ready"] + counts["needs_attention"] == 0 and not posting:
        batch_codes.append("only_duplicate_files" if file_states == {"duplicate"} else "no_rows_to_post")
    return {
        "batch_id": batch_id,
        "ready": not batch_codes and counts["needs_attention"] == 0,
        "ready_for_posting": (counts["ready"] > 0 or (counts["posted"] > 0 and counts["needs_attention"] == 0
            and not (set(batch_codes) & {"files_need_retry", "batch_processing", "files_not_processed", "already_posted"})))
            and not (set(batch_codes) & {"batch_processing", "files_not_processed", "already_posted"}),
        "partial_posting": counts["posted"] > 0 and posting is None,
        "counts": counts,
        "batch_findings": [{"code": code, "message": BATCH_FINDINGS[code]} for code in batch_codes],
        "rows": attention,
        "rows_truncated": counts["needs_attention"] > len(attention),
        "posting": posting,
        # Rows needing attention only because they are not transactions: one action excludes them all.
        "not_a_transaction_count": not_transactions,
    }


def posting_summary(connection: sqlite3.Connection, scope_id: str, batch_id: str) -> dict[str, Any] | None:
    """The batch's recorded posting, or None. The same answer every time, so a retry can return it."""
    posting = connection.execute(
        "SELECT posted_count, excluded_count, posted_at FROM import_batch_postings WHERE batch_id = ? AND scope_id = ?",
        (batch_id, scope_id)).fetchone()
    if posting is None:
        return None
    transaction_ids = [row[0] for row in connection.execute(
        "SELECT t.id FROM transactions t JOIN import_records r ON r.id = t.source_record_id "
        "JOIN import_batch_files f ON f.id = r.batch_file_id WHERE f.batch_id = ? AND t.scope_id = ? ORDER BY r.rowid",
        (batch_id, scope_id))]
    return {"batch_id": batch_id, "scope_id": scope_id, "status": "posted", "posted_count": posting["posted_count"],
            "excluded_count": posting["excluded_count"], "posted_at": posting["posted_at"], "transaction_ids": transaction_ids}


def _row(connection: sqlite3.Connection, scope_id: str, record_id: str) -> sqlite3.Row:
    row = connection.execute(_ROWS + "WHERE b.scope_id = ? AND r.id = ?", (scope_id, record_id)).fetchone()
    if row is None:
        raise ImportErrorDetail(NOT_FOUND)
    return row


def review_record(connection: sqlite3.Connection, scope_id: str, record_id: str) -> dict[str, Any]:
    row = _row(connection, scope_id, record_id)
    return _decorate(row, row["document_id"] in _evidence_recorded(connection, {row["document_id"]}),
                     row["id"] in _effective_overlaps(connection, scope_id, [row]), category_context(connection, scope_id))


def exclude_non_transactions(connection: sqlite3.Connection, scope_id: str, batch_id: str) -> dict[str, Any]:
    """Exclude every pending row of the import that is not a transaction (an unread page, a file without
    transaction rows, unrecognised columns). Real transactions are never touched. Each row is audited like a
    one-row exclusion."""
    _require_batch(connection, scope_id, batch_id)
    rows = connection.execute(_ROWS + "WHERE b.scope_id = ? AND b.id = ?", (scope_id, batch_id)).fetchall()
    if rows and rows[0]["batch_status"] == "processing":
        raise ReviewError(PROCESSING)
    if posting_summary(connection, scope_id, batch_id):
        raise ReviewError(BATCH_POSTED)
    targets = [row for row in rows if row["review_status"] == "pending"
               and set(json.loads(row["review_reasons_json"] or "[]")) & NOT_TRANSACTION_REASONS]
    try:
        for row in targets:
            connection.execute(
                "INSERT INTO import_record_reviews(record_id, scope_id, status) VALUES (?, ?, 'excluded') "
                "ON CONFLICT(record_id) DO UPDATE SET status = 'excluded', updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')",
                (row["id"], scope_id))
            _audit(connection, "staged_row_reviewed", "import_record", row["id"],
                   {"scope_id": scope_id, "batch_id": batch_id, "changed_fields": ["excluded"], "account_id": row["o_account_id"],
                    "category_id": row["category_id"], "tax_category_id": row["tax_category_id"], "status": "excluded",
                    "overlap_confirmed": bool(row["overlap_confirmed"]), "cross_scope_confirmed": bool(row["cross_scope_confirmed"]),
                    "bulk": "not_a_transaction"})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return {"batch_id": batch_id, "excluded": len(targets)}


def exclude_duplicate_rows(connection: sqlite3.Connection, scope_id: str, batch_id: str) -> dict[str, Any]:
    """Exclude pending rows the importer exactly matched to another document in the same scope and batch."""
    _require_batch(connection, scope_id, batch_id)
    rows = connection.execute(
        _ROWS + "WHERE b.scope_id=? AND b.id=? AND COALESCE(v.status,'pending')='pending' "
        "AND EXISTS (SELECT 1 FROM import_record_overlap_candidates c WHERE c.record_id=r.id) "
        "ORDER BY r.rowid", (scope_id, batch_id)
    ).fetchall()
    if rows and rows[0]["batch_status"] == "processing":
        raise ReviewError(PROCESSING)
    if posting_summary(connection, scope_id, batch_id):
        raise ReviewError(BATCH_POSTED)
    try:
        for row in rows:
            connection.execute(
                "INSERT INTO import_record_reviews(record_id,scope_id,status) VALUES (?,?,'excluded') "
                "ON CONFLICT(record_id) DO UPDATE SET status='excluded',updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')",
                (row["id"], scope_id),
            )
            _audit(connection, "staged_row_reviewed", "import_record", row["id"],
                   {"scope_id": scope_id, "batch_id": batch_id, "changed_fields": ["excluded"],
                    "account_id": row["o_account_id"], "category_id": row["category_id"],
                    "tax_category_id": row["tax_category_id"], "status": "excluded",
                    "overlap_confirmed": bool(row["overlap_confirmed"]),
                    "cross_scope_confirmed": bool(row["cross_scope_confirmed"]),
                    "bulk": "exact_duplicate_candidate"})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return {"batch_id": batch_id, "excluded": len(rows)}


def bulk_exclude_records(connection: sqlite3.Connection, scope_id: str, batch_id: str,
                         record_ids: list[str], excluded: bool = True) -> dict[str, Any]:
    """Exclude or include a bounded, explicit selection of pending/excluded rows in one batch."""
    _require_batch(connection, scope_id, batch_id)
    ids = list(dict.fromkeys(record_ids))
    if not ids or len(ids) > 200:
        raise ReviewError("Select between 1 and 200 rows.")
    marks = ",".join("?" for _ in ids)
    rows = connection.execute(
        _ROWS + f"WHERE b.id=? AND b.scope_id=? AND r.id IN ({marks}) ORDER BY r.rowid",
        (batch_id, scope_id, *ids),
    ).fetchall()
    if len(rows) != len(ids):
        raise ImportErrorDetail(NOT_FOUND)
    if any(row["batch_status"] == "processing" for row in rows):
        raise ReviewError(PROCESSING)
    if posting_summary(connection, scope_id, batch_id):
        raise ReviewError(BATCH_POSTED)
    targets = [row for row in rows if row["review_status"] in (("pending",) if excluded else ("excluded",))]
    try:
        for row in targets:
            connection.execute(
                "INSERT INTO import_record_reviews(record_id,scope_id,status) VALUES (?,?,?) "
                "ON CONFLICT(record_id) DO UPDATE SET status=excluded.status,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')",
                (row["id"], scope_id, "excluded" if excluded else "pending"),
            )
            _audit(connection, "staged_row_reviewed", "import_record", row["id"],
                   {"scope_id": scope_id, "batch_id": batch_id, "changed_fields": ["excluded"],
                    "account_id": row["o_account_id"], "category_id": row["category_id"],
                    "tax_category_id": row["tax_category_id"], "status": "excluded" if excluded else "pending",
                    "overlap_confirmed": bool(row["overlap_confirmed"]),
                    "cross_scope_confirmed": bool(row["cross_scope_confirmed"]), "bulk": "selected_rows"})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return {"batch_id": batch_id, "changed": len(targets), "excluded": excluded}


def assign_file_account(connection: sqlite3.Connection, scope_id: str, batch_id: str,
                        batch_file_id: str, account_id: str) -> dict[str, Any]:
    """Assign one active account to every unposted staged row from one file, preserving other review state."""
    _require_batch(connection, scope_id, batch_id)
    file_row = connection.execute(
        "SELECT b.status FROM import_batch_files f JOIN import_batches b ON b.id=f.batch_id "
        "WHERE f.id=? AND b.id=? AND b.scope_id=?", (batch_file_id, batch_id, scope_id)
    ).fetchone()
    if file_row is None:
        raise ImportErrorDetail(NOT_FOUND)
    if file_row["status"] == "processing":
        raise ReviewError(PROCESSING)
    if posting_summary(connection, scope_id, batch_id):
        raise ReviewError(BATCH_POSTED)
    account = connection.execute(
        "SELECT is_active FROM bank_accounts WHERE id=? AND scope_id=?", (account_id, scope_id)
    ).fetchone()
    if account is None:
        raise ImportErrorDetail(NOT_FOUND)
    if not account["is_active"]:
        raise ReviewError(INACTIVE)

    rows = connection.execute(
        _ROWS + "WHERE f.id=? AND b.id=? AND b.scope_id=? ORDER BY r.rowid",
        (batch_file_id, batch_id, scope_id),
    ).fetchall()
    targets = [row for row in rows if row["review_status"] != "posted" and row["o_account_id"] != account_id]
    try:
        for row in targets:
            connection.execute(
                "INSERT INTO import_record_reviews(record_id,scope_id,account_id) VALUES (?,?,?) "
                "ON CONFLICT(record_id) DO UPDATE SET account_id=excluded.account_id, "
                "updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')",
                (row["id"], scope_id, account_id),
            )
            _audit(connection, "staged_row_reviewed", "import_record", row["id"],
                   {"scope_id": scope_id, "batch_id": batch_id, "changed_fields": ["account_id"],
                    "account_id": account_id, "category_id": row["category_id"],
                    "tax_category_id": row["tax_category_id"], "status": row["review_status"],
                    "overlap_confirmed": bool(row["overlap_confirmed"]),
                    "cross_scope_confirmed": bool(row["cross_scope_confirmed"]),
                    "bulk": "file_account_assignment"})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return {"batch_id": batch_id, "batch_file_id": batch_file_id, "assigned": len(targets)}


def apply_review(connection: sqlite3.Connection, scope_id: str, record_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Apply validated changes to one staged row's review. No change writes nothing; failures write nothing."""
    row = _row(connection, scope_id, record_id)
    if row["batch_status"] == "processing":
        raise ReviewError(PROCESSING)
    if row["review_status"] == "posted":
        raise ReviewError(POSTED)
    if posting_summary(connection, scope_id, row["batch_id"]):
        raise ReviewError(BATCH_POSTED)
    if changes.get("account_id") is not None:
        account = connection.execute(
            "SELECT is_active FROM bank_accounts WHERE id = ? AND scope_id = ?", (changes["account_id"], scope_id)).fetchone()
        if account is None:
            raise ImportErrorDetail(NOT_FOUND)
        if not account["is_active"]:
            raise ReviewError(INACTIVE)
    if changes.get("category_id") is not None:
        try:
            require_active_category(connection, scope_id, changes["category_id"])
        except CategoryError as exc:
            raise (ImportErrorDetail(NOT_FOUND) if exc.status == 404 else ReviewError(str(exc))) from exc
    if changes.get("tax_category_id") is not None:
        try:
            require_active_tax_category(connection, scope_id, changes["tax_category_id"])
        except TaxCategoryError as exc:
            raise (ImportErrorDetail(NOT_FOUND) if exc.status == 404 else ReviewError(str(exc))) from exc
    remember = bool(changes.get("remember_category"))
    current = {
        "account_id": row["o_account_id"], "category_id": row["category_id"], "tax_category_id": row["tax_category_id"],
        "transaction_date": row["o_date"], "description": row["o_description"],
        "direction": row["o_direction"], "amount_minor": row["o_amount"], "currency": row["o_currency"],
        "overlap_confirmed": bool(row["overlap_confirmed"]), "cross_scope_confirmed": bool(row["cross_scope_confirmed"]),
        "excluded": row["review_status"] == "excluded",
    }
    proposed = current | {key: value for key, value in changes.items() if key in current}
    changed = sorted(key for key in current if proposed[key] != current[key])
    rule_key = merchant_key(proposed["description"] if proposed["description"] is not None else row["description"])
    if remember and not (proposed["category_id"] and rule_key):
        raise ReviewError(REMEMBER_NEEDS)
    if not changed and not remember:
        return review_record(connection, scope_id, record_id)
    values = (proposed["account_id"], proposed["category_id"], proposed["tax_category_id"], proposed["transaction_date"], proposed["description"], proposed["direction"],
              proposed["amount_minor"], proposed["currency"], int(proposed["overlap_confirmed"]),
              int(proposed["cross_scope_confirmed"]), "excluded" if proposed["excluded"] else "pending")
    try:
        connection.execute(
            "INSERT INTO import_record_reviews(record_id, scope_id, account_id, category_id, tax_category_id, transaction_date, description, "
            "direction, amount_minor, currency, overlap_confirmed, cross_scope_confirmed, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(record_id) DO UPDATE SET account_id = excluded.account_id, category_id = excluded.category_id, "
            "tax_category_id = excluded.tax_category_id, "
            "transaction_date = excluded.transaction_date, "
            "description = excluded.description, direction = excluded.direction, amount_minor = excluded.amount_minor, "
            "currency = excluded.currency, overlap_confirmed = excluded.overlap_confirmed, "
            "cross_scope_confirmed = excluded.cross_scope_confirmed, status = excluded.status, "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')",
            (record_id, scope_id, *values))
        # Field names and scope-owned identifiers only; corrected values (dates, amounts, text) are not copied.
        if changed:
            _audit(connection, "staged_row_reviewed", "import_record", record_id,
                   {"scope_id": scope_id, "batch_id": row["batch_id"], "changed_fields": changed, "account_id": proposed["account_id"],
                    "category_id": proposed["category_id"], "tax_category_id": proposed["tax_category_id"], "status": values[-1], "overlap_confirmed": proposed["overlap_confirmed"],
                    "cross_scope_confirmed": proposed["cross_scope_confirmed"]})
        if remember:
            remember_rule(connection, scope_id, rule_key, proposed["category_id"])
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    return review_record(connection, scope_id, record_id)
