"""The To do list of one scope: counts of what is waiting for the user, and the getting-started steps.

Read-only, and every count comes from the same code the screens use, so a count always matches what the user
finds when they follow it:
- ``rows_to_review`` / ``imports_to_finish``: staged rows still pending (not posted or excluded), and their imports;
- ``uncategorized``: posted transactions without a category (removed copies left out);
- ``rule_fillable``: uncategorized ones the active vendor rules cover (``ledger_categories.rule_matches``);
- ``flagged``: flagged for review; ``likely_duplicates`` / ``possible_duplicates``: duplicate groups;
- ``transfer_candidates``: suggested transfers; ``redundant_rules``: active rules a shorter rule already covers.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from accounting.categories import list_rules
from accounting.duplicates import find_duplicates
from accounting.ledger_categories import rule_matches
from accounting.transfers import candidate_count

NOT_FOUND = "Scope not found"
_PENDING = ("FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id JOIN import_batches b ON b.id = f.batch_id "
            "LEFT JOIN import_record_reviews v ON v.record_id = r.id WHERE b.scope_id = ? AND COALESCE(v.status, 'pending') = 'pending'")


class TodoError(LookupError):
    """The scope does not exist (HTTP 404)."""


def todo(connection: sqlite3.Connection, scope_id: str) -> dict[str, Any]:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise TodoError(NOT_FOUND)
    one = lambda sql: connection.execute(sql, (scope_id,)).fetchone()[0]  # noqa: E731
    rows, imports = connection.execute(f"SELECT COUNT(*), COUNT(DISTINCT b.id) {_PENDING}", (scope_id,)).fetchone()
    groups = find_duplicates(connection, scope_id)["groups"]
    likely = sum(group["confidence"] == "likely" for group in groups)
    return {
        "scope_id": scope_id,
        "getting_started": {
            "has_account": bool(one("SELECT EXISTS (SELECT 1 FROM bank_accounts WHERE scope_id = ?)")),
            "has_import": bool(one("SELECT EXISTS (SELECT 1 FROM import_batches WHERE scope_id = ?)")),
            "has_posted": bool(one("SELECT EXISTS (SELECT 1 FROM transactions WHERE scope_id = ?)")),
        },
        "counts": {
            "rows_to_review": rows, "imports_to_finish": imports,
            "uncategorized": one("SELECT COUNT(*) FROM transactions WHERE scope_id = ? AND category_id IS NULL AND removed_at IS NULL"),
            "rule_fillable": rule_matches(connection, scope_id)["total"],
            "flagged": one("SELECT COUNT(*) FROM transactions WHERE scope_id = ? AND flagged = 1 AND removed_at IS NULL"),
            "likely_duplicates": likely, "possible_duplicates": len(groups) - likely,
            "transfer_candidates": candidate_count(connection, scope_id),
            "redundant_rules": sum(1 for rule in list_rules(connection, scope_id) if rule["is_active"] and rule.get("covered_by")),
        },
    }
