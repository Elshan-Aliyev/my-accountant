"""SQLite connection and versioned schema migrations."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections.abc import Callable
from pathlib import Path

from accounting.backup import create_verified_backup

SCHEMA_VERSION = 18
CROSS_SCOPE_ERROR = "cross_scope_duplicate"
CROSS_SCOPE_MESSAGE = "This file requires review before it can be imported in this accounting scope."


def _migration_1(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """BEGIN IMMEDIATE;
        CREATE TABLE accounting_scopes (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            scope_type TEXT NOT NULL CHECK (scope_type IN ('personal', 'business')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        );

        CREATE TABLE bank_accounts (
            id TEXT PRIMARY KEY,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            institution_name TEXT,
            account_identifier TEXT NOT NULL,
            currency TEXT NOT NULL DEFAULT 'CAD',
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            UNIQUE(scope_id, account_identifier),
            UNIQUE(id, scope_id)
        );

        CREATE TABLE expense_categories (
            id TEXT PRIMARY KEY,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            tax_category TEXT,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            UNIQUE(scope_id, name),
            UNIQUE(id, scope_id)
        );

        CREATE TABLE transactions (
            id TEXT PRIMARY KEY,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            account_id TEXT,
            transaction_date TEXT,
            payment_source TEXT,
            description TEXT NOT NULL DEFAULT '',
            category_id TEXT REFERENCES expense_categories(id) ON DELETE SET NULL,
            tax_category TEXT,
            original_amount_minor INTEGER CHECK (original_amount_minor IS NULL OR (typeof(original_amount_minor) = 'integer' AND original_amount_minor >= 0)),
            original_currency TEXT NOT NULL DEFAULT 'CAD',
            original_amount_kind TEXT NOT NULL DEFAULT 'unknown'
                CHECK (original_amount_kind IN ('debit', 'credit', 'unknown')),
            withdrawal_hst_minor INTEGER CHECK (withdrawal_hst_minor IS NULL OR (typeof(withdrawal_hst_minor) = 'integer' AND withdrawal_hst_minor >= 0)),
            deposit_hst_minor INTEGER CHECK (deposit_hst_minor IS NULL OR (typeof(deposit_hst_minor) = 'integer' AND deposit_hst_minor >= 0)),
            withdrawal_ex_hst_minor INTEGER CHECK (withdrawal_ex_hst_minor IS NULL OR (typeof(withdrawal_ex_hst_minor) = 'integer' AND withdrawal_ex_hst_minor >= 0)),
            deposit_ex_hst_minor INTEGER CHECK (deposit_ex_hst_minor IS NULL OR (typeof(deposit_ex_hst_minor) = 'integer' AND deposit_ex_hst_minor >= 0)),
            hst_amount_minor INTEGER CHECK (hst_amount_minor IS NULL OR typeof(hst_amount_minor) = 'integer'),
            hst_treatment TEXT NOT NULL DEFAULT 'undetermined'
                CHECK (hst_treatment IN ('included', 'additional', 'exempt', 'zero_rated', 'undetermined')),
            net_amount_minor INTEGER CHECK (net_amount_minor IS NULL OR typeof(net_amount_minor) = 'integer'),
            extraction_confidence REAL CHECK (extraction_confidence BETWEEN 0 AND 1),
            classification_confidence REAL CHECK (classification_confidence BETWEEN 0 AND 1),
            review_required INTEGER NOT NULL DEFAULT 1 CHECK (review_required IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            FOREIGN KEY(account_id, scope_id) REFERENCES bank_accounts(id, scope_id) ON DELETE RESTRICT,
            FOREIGN KEY(category_id, scope_id) REFERENCES expense_categories(id, scope_id) ON DELETE RESTRICT,
            CHECK (withdrawal_hst_minor IS NULL OR deposit_hst_minor IS NULL OR withdrawal_hst_minor = 0 OR deposit_hst_minor = 0),
            CHECK (withdrawal_ex_hst_minor IS NULL OR deposit_ex_hst_minor IS NULL OR withdrawal_ex_hst_minor = 0 OR deposit_ex_hst_minor = 0)
        );

        CREATE TABLE application_settings (
            key TEXT PRIMARY KEY,
            value_json TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        );

        CREATE TABLE audit_events (
            id TEXT PRIMARY KEY,
            occurred_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            actor TEXT NOT NULL CHECK (length(trim(actor)) > 0),
            action TEXT NOT NULL CHECK (length(trim(action)) > 0),
            entity_type TEXT NOT NULL CHECK (length(trim(entity_type)) > 0),
            entity_id TEXT NOT NULL CHECK (length(trim(entity_id)) > 0),
            before_json TEXT,
            after_json TEXT
        );

        CREATE INDEX transactions_scope_date_idx ON transactions(scope_id, transaction_date);
        CREATE INDEX accounts_scope_idx ON bank_accounts(scope_id);

        CREATE TRIGGER audit_events_no_update
        BEFORE UPDATE ON audit_events BEGIN
            SELECT RAISE(ABORT, 'audit events are immutable');
        END;

        CREATE TRIGGER audit_events_no_delete
        BEFORE DELETE ON audit_events BEGIN
            SELECT RAISE(ABORT, 'audit events are immutable');
        END;
        """
    )


_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {1: _migration_1}


def _migration_2(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """BEGIN IMMEDIATE;
        CREATE TABLE import_batches (
            id TEXT PRIMARY KEY,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            selected_folder TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scanning'
                CHECK (status IN ('scanning', 'ready', 'processing', 'completed', 'partial', 'failed')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            completed_at TEXT
        );

        CREATE TABLE source_documents (
            id TEXT PRIMARY KEY,
            sha256 TEXT NOT NULL UNIQUE CHECK (length(sha256) = 64),
            file_name TEXT NOT NULL,
            original_path TEXT NOT NULL,
            size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
            detected_format TEXT NOT NULL CHECK (detected_format IN ('csv', 'xls', 'xlsx', 'pdf', 'jpeg')),
            page_count INTEGER CHECK (page_count IS NULL OR page_count >= 0),
            first_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        );

        CREATE TABLE import_batch_files (
            id TEXT PRIMARY KEY,
            batch_id TEXT NOT NULL REFERENCES import_batches(id) ON DELETE CASCADE,
            document_id TEXT REFERENCES source_documents(id) ON DELETE RESTRICT,
            duplicate_of TEXT REFERENCES import_batch_files(id) ON DELETE RESTRICT,
            relative_path TEXT NOT NULL,
            original_path TEXT NOT NULL,
            sha256 TEXT,
            detected_format TEXT,
            status TEXT NOT NULL CHECK (status IN ('discovered', 'processing', 'parsed', 'review', 'duplicate', 'rejected', 'failed')),
            error_code TEXT,
            error_message TEXT,
            record_count INTEGER NOT NULL DEFAULT 0 CHECK (record_count >= 0),
            discovered_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            UNIQUE(batch_id, relative_path)
        );

        CREATE TABLE import_records (
            id TEXT PRIMARY KEY,
            batch_file_id TEXT NOT NULL REFERENCES import_batch_files(id) ON DELETE CASCADE,
            source_locator TEXT NOT NULL,
            extracted_text TEXT NOT NULL DEFAULT '',
            extraction_method TEXT NOT NULL CHECK (extraction_method IN ('csv', 'xls', 'xlsx', 'pdf_text', 'ocr')),
            transaction_date TEXT,
            payment_source TEXT,
            description TEXT,
            account_identifier TEXT,
            debit_minor INTEGER CHECK (debit_minor IS NULL OR (typeof(debit_minor) = 'integer' AND debit_minor >= 0)),
            credit_minor INTEGER CHECK (credit_minor IS NULL OR (typeof(credit_minor) = 'integer' AND credit_minor >= 0)),
            currency TEXT,
            overlap_fingerprint TEXT,
            record_json TEXT NOT NULL,
            review_reasons_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            CHECK (debit_minor IS NULL OR credit_minor IS NULL OR debit_minor = 0 OR credit_minor = 0)
        );

        CREATE TABLE import_record_overlap_candidates (
            id TEXT PRIMARY KEY,
            record_id TEXT NOT NULL REFERENCES import_records(id) ON DELETE CASCADE,
            candidate_record_id TEXT NOT NULL REFERENCES import_records(id) ON DELETE CASCADE,
            match_kind TEXT NOT NULL DEFAULT 'same_scope_account_date_description_amount',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            CHECK (record_id <> candidate_record_id),
            UNIQUE(record_id, candidate_record_id)
        );

        CREATE INDEX import_batches_scope_date_idx ON import_batches(scope_id, created_at);
        CREATE INDEX import_files_batch_status_idx ON import_batch_files(batch_id, status);
        CREATE INDEX import_records_file_idx ON import_records(batch_file_id);
        CREATE INDEX import_records_overlap_fingerprint_idx ON import_records(overlap_fingerprint);

        INSERT INTO accounting_scopes(id, name, scope_type)
            VALUES ('default-personal', 'Personal', 'personal');
        INSERT INTO accounting_scopes(id, name, scope_type)
            VALUES ('default-business', 'Business', 'business');
        """
    )


_MIGRATIONS[2] = _migration_2

_SCOPE_TRIGGER_BODY = """
    SELECT RAISE(ABORT, 'source document belongs to another accounting scope')
    WHERE NEW.document_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM source_documents d JOIN import_batches b ON b.id = NEW.batch_id
        WHERE d.id = NEW.document_id AND d.scope_id = b.scope_id);
    SELECT RAISE(ABORT, 'duplicate reference belongs to another accounting scope')
    WHERE NEW.duplicate_of IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM import_batch_files p
        JOIN import_batches pb ON pb.id = p.batch_id
        JOIN import_batches b ON b.id = NEW.batch_id
        WHERE p.id = NEW.duplicate_of AND pb.scope_id = b.scope_id);
"""


def _file_name(path: str) -> str:
    return re.split(r"[\\/]", path)[-1] or path


def _migration_3(connection: sqlite3.Connection) -> None:
    """Give each accounting scope its own source-document identity (table rebuild).

    Runs with foreign-key enforcement switched off by ``migrate`` and inside one write transaction,
    following SQLite's documented table-rebuild procedure.
    """
    connection.execute("BEGIN IMMEDIATE")
    connection.execute(
        """CREATE TABLE source_documents_v3 (
            id TEXT PRIMARY KEY,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
            file_name TEXT NOT NULL,
            original_path TEXT NOT NULL,
            size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
            detected_format TEXT NOT NULL CHECK (detected_format IN ('csv', 'xls', 'xlsx', 'pdf', 'jpeg')),
            page_count INTEGER CHECK (page_count IS NULL OR page_count >= 0),
            first_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            UNIQUE(scope_id, sha256),
            UNIQUE(id, scope_id)
        )"""
    )
    documents = connection.execute(
        "SELECT id,sha256,file_name,original_path,size_bytes,detected_format,page_count,first_seen_at "
        "FROM source_documents ORDER BY rowid"
    ).fetchall()
    for doc_id, sha256, file_name, original_path, size_bytes, detected_format, page_count, first_seen_at in documents:
        references = connection.execute(
            "SELECT b.scope_id, f.original_path, f.discovered_at FROM import_batch_files f "
            "JOIN import_batches b ON b.id = f.batch_id WHERE f.document_id = ? "
            "ORDER BY f.discovered_at, b.created_at, f.rowid",
            (doc_id,),
        ).fetchall()
        if not references:
            raise RuntimeError(
                f"Source document {doc_id} has no import reference, so its accounting scope cannot be "
                "determined; migration 3 needs manual review"
            )
        owner_scope = references[0][0]
        connection.execute(
            "INSERT INTO source_documents_v3(id,scope_id,sha256,file_name,original_path,size_bytes,detected_format,page_count,first_seen_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (doc_id, owner_scope, sha256, file_name, original_path, size_bytes, detected_format, page_count, first_seen_at),
        )
        copied = {owner_scope}
        for scope_id, reference_path, discovered_at in references:
            if scope_id in copied:
                continue
            copied.add(scope_id)
            scoped_id = str(uuid.uuid4())
            # The other scope gets its own document row built only from its own batch-file provenance.
            connection.execute(
                "INSERT INTO source_documents_v3(id,scope_id,sha256,file_name,original_path,size_bytes,detected_format,page_count,first_seen_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (scoped_id, scope_id, sha256, _file_name(reference_path), reference_path, size_bytes, detected_format, page_count, discovered_at),
            )
            connection.execute(
                "UPDATE import_batch_files SET document_id = ? WHERE document_id = ? "
                "AND batch_id IN (SELECT id FROM import_batches WHERE scope_id = ?)",
                (scoped_id, doc_id, scope_id),
            )
    connection.execute("DROP TABLE source_documents")
    connection.execute("ALTER TABLE source_documents_v3 RENAME TO source_documents")
    connection.execute("CREATE INDEX source_documents_sha256_idx ON source_documents(sha256)")
    connection.execute(
        "UPDATE import_batch_files SET duplicate_of = NULL WHERE duplicate_of IS NOT NULL AND "
        "(SELECT scope_id FROM import_batches WHERE id = import_batch_files.batch_id) <> "
        "(SELECT b.scope_id FROM import_batch_files p JOIN import_batches b ON b.id = p.batch_id "
        "WHERE p.id = import_batch_files.duplicate_of)"
    )
    repair_cross_scope_skips(connection)
    connection.execute(f"CREATE TRIGGER import_batch_files_scope_insert BEFORE INSERT ON import_batch_files BEGIN {_SCOPE_TRIGGER_BODY} END")
    connection.execute(
        "CREATE TRIGGER import_batch_files_scope_update BEFORE UPDATE OF batch_id, document_id, duplicate_of "
        f"ON import_batch_files BEGIN {_SCOPE_TRIGGER_BODY} END"
    )
    connection.execute(
        "CREATE TRIGGER source_documents_scope_immutable BEFORE UPDATE OF scope_id ON source_documents "
        "WHEN NEW.scope_id IS NOT OLD.scope_id BEGIN SELECT RAISE(ABORT, 'document scope is immutable'); END"
    )
    connection.execute(
        "CREATE TRIGGER import_batches_scope_immutable BEFORE UPDATE OF scope_id ON import_batches "
        "WHEN NEW.scope_id IS NOT OLD.scope_id BEGIN SELECT RAISE(ABORT, 'import batch scope is immutable'); END"
    )
    _verify_document_rebuild(connection)


def _verify_rebuilt_table(connection: sqlite3.Connection, table: str, version: int) -> None:
    """Refuse to commit a table rebuild unless the rebuilt table is intact and every reference to or from it holds.

    Only the rebuilt table, its indexes and the tables that reference it can change in a rebuild, so the
    checks are limited to those (found from the schema). The whole database was already integrity- and
    foreign-key-checked on its verified pre-migration backup; repeating that per migration on a large database
    exceeded the desktop shell's 25-second startup deadline.
    """
    referencing = [row[0] for row in connection.execute(
        "SELECT m.name FROM sqlite_master m WHERE m.type = 'table' "
        "AND EXISTS (SELECT 1 FROM pragma_foreign_key_list(m.name) f WHERE f.\"table\" = ?)", (table,))]
    violations = []
    for name in dict.fromkeys([table, *referencing]):
        violations += connection.execute(f'PRAGMA foreign_key_check("{name}")').fetchall()
    if violations:
        raise RuntimeError(f"migration {version} produced {len(violations)} foreign-key violations")
    integrity = connection.execute(f'PRAGMA integrity_check("{table}")').fetchone()[0]
    if integrity != "ok":
        raise RuntimeError(f"migration {version} integrity_check returned {integrity!r}")


def _verify_document_rebuild(connection: sqlite3.Connection) -> None:
    """Refuse to commit migration 3 unless references, integrity and scope ownership are all consistent."""
    _verify_rebuilt_table(connection, "source_documents", 3)
    cross_scope = connection.execute(
        "SELECT COUNT(*) FROM import_batch_files f JOIN import_batches b ON b.id = f.batch_id "
        "LEFT JOIN source_documents d ON d.id = f.document_id "
        "LEFT JOIN import_batch_files p ON p.id = f.duplicate_of LEFT JOIN import_batches pb ON pb.id = p.batch_id "
        "WHERE (f.document_id IS NOT NULL AND d.scope_id IS NOT b.scope_id) "
        "OR (f.duplicate_of IS NOT NULL AND pb.scope_id IS NOT b.scope_id)"
    ).fetchone()[0]
    if cross_scope:
        raise RuntimeError(f"migration 3 left {cross_scope} cross-scope file references")


def repair_cross_scope_skips(connection: sqlite3.Connection) -> int:
    """Make files that older versions skipped only because another scope had the same hash retryable.

    A skipped file is a ``duplicate`` row whose (now scope-owned) document has no non-duplicate import in
    its own scope. The earliest such row per document becomes ``failed`` and retryable; later rows for the
    same document stay duplicates of it, so a retry stages the statement once per scope. Idempotent.
    """
    skipped = connection.execute(
        "SELECT f.id, f.batch_id, f.document_id, b.scope_id FROM import_batch_files f "
        "JOIN import_batches b ON b.id = f.batch_id WHERE f.status = 'duplicate' "
        "AND f.document_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM import_batch_files g "
        "WHERE g.document_id = f.document_id AND g.status <> 'duplicate') "
        "ORDER BY f.discovered_at, f.rowid"
    ).fetchall()
    retryable: dict[str, str] = {}
    for file_id, batch_id, document_id, scope_id in skipped:
        if document_id in retryable:
            connection.execute("UPDATE import_batch_files SET duplicate_of = ? WHERE id = ?", (retryable[document_id], file_id))
            continue
        retryable[document_id] = file_id
        connection.execute(
            "UPDATE import_batch_files SET status = 'failed', record_count = 0, duplicate_of = NULL, "
            "error_code = ?, error_message = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?",
            (CROSS_SCOPE_ERROR, CROSS_SCOPE_MESSAGE, file_id),
        )
        connection.execute("UPDATE import_batches SET status = 'partial' WHERE id = ? AND status = 'completed'", (batch_id,))
        connection.execute(
            "INSERT INTO audit_events(id,actor,action,entity_type,entity_id,before_json,after_json) "
            "VALUES (?, 'system', 'repaired_cross_scope_skip', 'import_batch_file', ?, ?, ?)",
            (str(uuid.uuid4()), file_id, json.dumps({"status": "duplicate"}),
             # The repaired file's own (already scope-validated) batch scope; nothing from another scope.
             json.dumps({"status": "failed", "error_code": CROSS_SCOPE_ERROR, "scope_id": scope_id})),
        )
    return len(retryable)


_MIGRATIONS[3] = _migration_3

ACCOUNT_TYPES = ("chequing", "savings", "credit_card", "cash", "other")


def account_name_key(name: str) -> str:
    """Uniqueness key for account names within a scope: whitespace collapsed, case-insensitive."""
    return " ".join(name.split()).casefold()


def account_number_key(number: str) -> str:
    """Matching key for an account number: spaces and dashes removed, upper case (the same rule as ``ACCOUNT_NUMBER_SQL``)."""
    return number.replace(" ", "").replace("-", "").upper()


def account_number_sql(column: str) -> str:
    """The SQL form of ``account_number_key`` for a staged row's printed account identifier."""
    return f"upper(replace(replace({column}, ' ', ''), '-', ''))"


def _migration_4(connection: sqlite3.Connection) -> None:
    """Turn ``bank_accounts`` into scope-owned financial accounts (table rebuild, same table name).

    The name is kept so the existing ``transactions(account_id, scope_id)`` composite foreign key, which
    already stops a transaction from using another scope's account, keeps working unchanged. Existing rows
    are reshaped, never invented: the old required ``account_identifier`` becomes the name, and the column
    is kept (now optional) so no data is lost.
    """
    connection.execute("BEGIN IMMEDIATE")
    types = ", ".join(f"'{value}'" for value in ACCOUNT_TYPES)
    connection.execute(
        f"""CREATE TABLE bank_accounts_v4 (
            id TEXT PRIMARY KEY,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 80),
            name_key TEXT NOT NULL CHECK (length(name_key) BETWEEN 1 AND 80),
            account_type TEXT NOT NULL CHECK (account_type IN ({types})),
            currency TEXT NOT NULL CHECK (length(currency) = 3 AND currency GLOB '[A-Z][A-Z][A-Z]'),
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            institution_name TEXT,
            account_identifier TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            UNIQUE(scope_id, name_key),
            UNIQUE(scope_id, account_identifier),
            UNIQUE(id, scope_id)
        )"""
    )
    seen: set[tuple[str, str]] = set()
    for account_id, scope_id, institution, identifier, currency, is_active in connection.execute(
            "SELECT id, scope_id, institution_name, account_identifier, currency, is_active FROM bank_accounts ORDER BY rowid").fetchall():
        name = " ".join(str(identifier).split())
        key = account_name_key(name)
        if not key or (scope_id, key) in seen or len(name) > 80:
            raise RuntimeError(f"Account {account_id} cannot be given a unique name automatically; migration 4 needs manual review")
        seen.add((scope_id, key))
        connection.execute(
            "INSERT INTO bank_accounts_v4(id,scope_id,name,name_key,account_type,currency,is_active,institution_name,account_identifier) "
            "VALUES (?,?,?,?,'other',?,?,?,?)",
            (account_id, scope_id, name, key, str(currency).upper(), is_active, institution, identifier),
        )
    connection.execute("DROP TABLE bank_accounts")
    connection.execute("ALTER TABLE bank_accounts_v4 RENAME TO bank_accounts")
    connection.execute("CREATE INDEX accounts_scope_idx ON bank_accounts(scope_id)")
    connection.execute(
        "CREATE TRIGGER bank_accounts_scope_immutable BEFORE UPDATE OF scope_id ON bank_accounts "
        "WHEN NEW.scope_id IS NOT OLD.scope_id BEGIN SELECT RAISE(ABORT, 'account scope is immutable'); END"
    )
    connection.execute(
        "CREATE TRIGGER bank_accounts_no_delete BEFORE DELETE ON bank_accounts "
        "BEGIN SELECT RAISE(ABORT, 'accounts are deactivated, never deleted'); END"
    )
    _verify_account_rebuild(connection)


def _verify_account_rebuild(connection: sqlite3.Connection) -> None:
    """Refuse to commit migration 4 unless references and integrity are intact."""
    _verify_rebuilt_table(connection, "bank_accounts", 4)


_MIGRATIONS[4] = _migration_4


def _migration_5(connection: sqlite3.Connection) -> None:
    """Review state for staged rows: account assignment, corrections, confirmations and status.

    Additive only. A missing review row means "pending, nothing assigned or corrected", so no rows are
    created for existing data. Staged values in ``import_records`` are never changed; corrections are kept
    here as overrides beside them.
    """
    connection.executescript(
        """BEGIN IMMEDIATE;
        CREATE TABLE import_record_reviews (
            record_id TEXT PRIMARY KEY REFERENCES import_records(id) ON DELETE RESTRICT,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            account_id TEXT,
            transaction_date TEXT CHECK (transaction_date IS NULL OR (length(transaction_date) = 10 AND date(transaction_date) = transaction_date)),
            description TEXT CHECK (description IS NULL OR length(trim(description)) BETWEEN 1 AND 500),
            direction TEXT CHECK (direction IS NULL OR direction IN ('debit', 'credit')),
            amount_minor INTEGER CHECK (amount_minor IS NULL OR (typeof(amount_minor) = 'integer' AND amount_minor > 0)),
            currency TEXT CHECK (currency IS NULL OR (length(currency) = 3 AND currency GLOB '[A-Z][A-Z][A-Z]')),
            overlap_confirmed INTEGER NOT NULL DEFAULT 0 CHECK (overlap_confirmed IN (0, 1)),
            cross_scope_confirmed INTEGER NOT NULL DEFAULT 0 CHECK (cross_scope_confirmed IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'excluded', 'posted')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            -- A staged row can only be assigned an account of its own scope.
            FOREIGN KEY(account_id, scope_id) REFERENCES bank_accounts(id, scope_id) ON DELETE RESTRICT
        );
        CREATE INDEX import_record_reviews_account_idx ON import_record_reviews(account_id);

        CREATE TRIGGER import_record_reviews_scope_insert BEFORE INSERT ON import_record_reviews BEGIN
            SELECT RAISE(ABORT, 'review scope must match the staged row scope')
            WHERE NOT EXISTS (SELECT 1 FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id
                              JOIN import_batches b ON b.id = f.batch_id
                              WHERE r.id = NEW.record_id AND b.scope_id = NEW.scope_id);
        END;
        CREATE TRIGGER import_record_reviews_scope_immutable BEFORE UPDATE OF record_id, scope_id ON import_record_reviews
        WHEN NEW.record_id IS NOT OLD.record_id OR NEW.scope_id IS NOT OLD.scope_id BEGIN
            SELECT RAISE(ABORT, 'review record and scope are immutable');
        END;
        """
    )
    _verify_review_schema(connection)


def _verify_review_schema(connection: sqlite3.Connection) -> None:
    violations = connection.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"migration 5 produced {len(violations)} foreign-key violations")


_MIGRATIONS[5] = _migration_5


def _migration_6(connection: sqlite3.Connection) -> None:
    """Posting: each transaction links to the staged row it came from, and each batch is posted at most once.

    Additive only (no rebuild). ``transactions`` is empty in every known database; existing rows keep a NULL
    source. ``import_batch_postings`` is the batch's posted state and the idempotency key for retries.
    """
    connection.executescript(
        """BEGIN IMMEDIATE;
        ALTER TABLE transactions ADD COLUMN source_record_id TEXT REFERENCES import_records(id) ON DELETE RESTRICT;
        CREATE UNIQUE INDEX transactions_source_record_uq ON transactions(source_record_id) WHERE source_record_id IS NOT NULL;
        -- Effective-value duplicate checks look staged rows up by date.
        CREATE INDEX import_records_date_idx ON import_records(transaction_date);

        CREATE TABLE import_batch_postings (
            batch_id TEXT PRIMARY KEY REFERENCES import_batches(id) ON DELETE RESTRICT,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            posted_count INTEGER NOT NULL CHECK (typeof(posted_count) = 'integer' AND posted_count > 0),
            excluded_count INTEGER NOT NULL CHECK (typeof(excluded_count) = 'integer' AND excluded_count >= 0),
            posted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        );

        CREATE TRIGGER transactions_source_scope_insert BEFORE INSERT ON transactions
        WHEN NEW.source_record_id IS NOT NULL BEGIN
            SELECT RAISE(ABORT, 'transaction scope must match the staged row scope')
            WHERE NOT EXISTS (SELECT 1 FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id
                              JOIN import_batches b ON b.id = f.batch_id
                              WHERE r.id = NEW.source_record_id AND b.scope_id = NEW.scope_id);
        END;
        CREATE TRIGGER transactions_source_immutable BEFORE UPDATE OF source_record_id, scope_id ON transactions
        WHEN NEW.source_record_id IS NOT OLD.source_record_id OR NEW.scope_id IS NOT OLD.scope_id BEGIN
            SELECT RAISE(ABORT, 'transaction source and scope are immutable');
        END;
        CREATE TRIGGER transactions_posted_no_delete BEFORE DELETE ON transactions
        WHEN OLD.source_record_id IS NOT NULL BEGIN
            SELECT RAISE(ABORT, 'posted transactions cannot be deleted');
        END;

        CREATE TRIGGER import_batch_postings_scope_insert BEFORE INSERT ON import_batch_postings BEGIN
            SELECT RAISE(ABORT, 'posting scope must match the batch scope')
            WHERE NOT EXISTS (SELECT 1 FROM import_batches WHERE id = NEW.batch_id AND scope_id = NEW.scope_id);
        END;
        CREATE TRIGGER import_batch_postings_no_update BEFORE UPDATE ON import_batch_postings BEGIN
            SELECT RAISE(ABORT, 'postings are immutable');
        END;
        CREATE TRIGGER import_batch_postings_no_delete BEFORE DELETE ON import_batch_postings BEGIN
            SELECT RAISE(ABORT, 'postings are immutable');
        END;

        -- Once a row is posted, or its batch is, its review can no longer change.
        CREATE TRIGGER import_record_reviews_frozen_update BEFORE UPDATE ON import_record_reviews
        WHEN OLD.status = 'posted' OR EXISTS (
            SELECT 1 FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id
            JOIN import_batch_postings p ON p.batch_id = f.batch_id WHERE r.id = OLD.record_id) BEGIN
            SELECT RAISE(ABORT, 'posted reviews cannot be changed');
        END;
        CREATE TRIGGER import_record_reviews_frozen_insert BEFORE INSERT ON import_record_reviews
        WHEN EXISTS (
            SELECT 1 FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id
            JOIN import_batch_postings p ON p.batch_id = f.batch_id WHERE r.id = NEW.record_id) BEGIN
            SELECT RAISE(ABORT, 'posted reviews cannot be changed');
        END;
        """
    )
    _verify_posting_schema(connection)


def _verify_posting_schema(connection: sqlite3.Connection) -> None:
    violations = connection.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"migration 6 produced {len(violations)} foreign-key violations")


_MIGRATIONS[6] = _migration_6


def _migration_7(connection: sqlite3.Connection) -> None:
    """Categorization: scope-owned expense categories, a category per staged-row review, exact vendor rules.

    Additive only. ``expense_categories`` gains a case-insensitive ``name_key`` (no code wrote categories before,
    but any existing rows get their key here). Categories and rules are deactivated, never deleted. A rule maps one
    normalized description to one category of the same scope; at most one rule per description is active.
    """
    connection.executescript(
        """BEGIN IMMEDIATE;
        ALTER TABLE expense_categories ADD COLUMN name_key TEXT;
        ALTER TABLE import_record_reviews ADD COLUMN category_id TEXT REFERENCES expense_categories(id) ON DELETE RESTRICT;
        CREATE TABLE vendor_rules (
            id TEXT PRIMARY KEY,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            match_key TEXT NOT NULL CHECK (length(match_key) BETWEEN 1 AND 500),
            category_id TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            FOREIGN KEY(category_id, scope_id) REFERENCES expense_categories(id, scope_id) ON DELETE RESTRICT
        );
        CREATE UNIQUE INDEX vendor_rules_active_key_uq ON vendor_rules(scope_id, match_key) WHERE is_active = 1;

        CREATE TRIGGER expense_categories_no_delete BEFORE DELETE ON expense_categories BEGIN
            SELECT RAISE(ABORT, 'categories are deactivated, never deleted');
        END;
        CREATE TRIGGER expense_categories_scope_immutable BEFORE UPDATE OF scope_id ON expense_categories
        WHEN NEW.scope_id IS NOT OLD.scope_id BEGIN
            SELECT RAISE(ABORT, 'category scope is immutable');
        END;
        CREATE TRIGGER import_record_reviews_category_scope_insert BEFORE INSERT ON import_record_reviews
        WHEN NEW.category_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM expense_categories WHERE id = NEW.category_id AND scope_id = NEW.scope_id) BEGIN
            SELECT RAISE(ABORT, 'review category must belong to the review scope');
        END;
        CREATE TRIGGER import_record_reviews_category_scope_update BEFORE UPDATE OF category_id ON import_record_reviews
        WHEN NEW.category_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM expense_categories WHERE id = NEW.category_id AND scope_id = NEW.scope_id) BEGIN
            SELECT RAISE(ABORT, 'review category must belong to the review scope');
        END;
        CREATE TRIGGER vendor_rules_no_delete BEFORE DELETE ON vendor_rules BEGIN
            SELECT RAISE(ABORT, 'vendor rules are deactivated, never deleted');
        END;
        CREATE TRIGGER vendor_rules_identity_immutable BEFORE UPDATE OF scope_id, match_key ON vendor_rules
        WHEN NEW.scope_id IS NOT OLD.scope_id OR NEW.match_key IS NOT OLD.match_key BEGIN
            SELECT RAISE(ABORT, 'a vendor rule keeps its scope and description');
        END;
        """
    )
    for category_id, name in connection.execute("SELECT id, name FROM expense_categories WHERE name_key IS NULL").fetchall():
        connection.execute("UPDATE expense_categories SET name_key = ? WHERE id = ?", (account_name_key(name), category_id))
    connection.execute("CREATE UNIQUE INDEX expense_categories_name_key_uq ON expense_categories(scope_id, name_key)")
    _verify_categorization_schema(connection)


def _verify_categorization_schema(connection: sqlite3.Connection) -> None:
    # Only these tables changed; a whole-database check would cost the 25 s startup budget on large databases.
    violations = []
    for table in ("expense_categories", "import_record_reviews", "vendor_rules"):
        violations += connection.execute(f'PRAGMA foreign_key_check("{table}")').fetchall()
    if violations:
        raise RuntimeError(f"migration 7 produced {len(violations)} foreign-key violations")


_MIGRATIONS[7] = _migration_7


def _migration_8(connection: sqlite3.Connection) -> None:
    """HST foundation: scope-owned tax categories, a tax choice per staged-row review, tax provenance on transactions.

    Additive only. A tax category's treatment and rate never change (a different rate is a different category),
    so a posted transaction's rate stays explainable. Existing transactions keep ``hst_treatment='undetermined'``
    and no tax category: nothing is classified retroactively.
    """
    connection.executescript(
        """BEGIN IMMEDIATE;
        CREATE TABLE tax_categories (
            id TEXT PRIMARY KEY,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 80),
            name_key TEXT NOT NULL,
            treatment TEXT NOT NULL CHECK (treatment IN ('included', 'zero_rated', 'exempt')),
            rate_bp INTEGER CHECK (rate_bp IS NULL OR (typeof(rate_bp) = 'integer' AND rate_bp BETWEEN 1 AND 5000)),
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            CHECK ((treatment = 'included') = (rate_bp IS NOT NULL)),
            UNIQUE(id, scope_id)
        );
        CREATE UNIQUE INDEX tax_categories_name_key_uq ON tax_categories(scope_id, name_key);
        CREATE TRIGGER tax_categories_no_delete BEFORE DELETE ON tax_categories BEGIN
            SELECT RAISE(ABORT, 'tax categories are deactivated, never deleted');
        END;
        CREATE TRIGGER tax_categories_fixed BEFORE UPDATE OF scope_id, treatment, rate_bp ON tax_categories
        WHEN NEW.scope_id IS NOT OLD.scope_id OR NEW.treatment IS NOT OLD.treatment OR NEW.rate_bp IS NOT OLD.rate_bp BEGIN
            SELECT RAISE(ABORT, 'a tax category keeps its scope, treatment and rate');
        END;

        ALTER TABLE import_record_reviews ADD COLUMN tax_category_id TEXT REFERENCES tax_categories(id) ON DELETE RESTRICT;
        CREATE TRIGGER import_record_reviews_tax_scope_insert BEFORE INSERT ON import_record_reviews
        WHEN NEW.tax_category_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM tax_categories WHERE id = NEW.tax_category_id AND scope_id = NEW.scope_id) BEGIN
            SELECT RAISE(ABORT, 'review tax category must belong to the review scope');
        END;
        CREATE TRIGGER import_record_reviews_tax_scope_update BEFORE UPDATE OF tax_category_id ON import_record_reviews
        WHEN NEW.tax_category_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM tax_categories WHERE id = NEW.tax_category_id AND scope_id = NEW.scope_id) BEGIN
            SELECT RAISE(ABORT, 'review tax category must belong to the review scope');
        END;

        ALTER TABLE transactions ADD COLUMN tax_category_id TEXT REFERENCES tax_categories(id) ON DELETE RESTRICT;
        ALTER TABLE transactions ADD COLUMN tax_rate_bp INTEGER CHECK (tax_rate_bp IS NULL OR (typeof(tax_rate_bp) = 'integer' AND tax_rate_bp BETWEEN 1 AND 5000));
        CREATE TRIGGER transactions_tax_scope_insert BEFORE INSERT ON transactions
        WHEN NEW.tax_category_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM tax_categories WHERE id = NEW.tax_category_id AND scope_id = NEW.scope_id) BEGIN
            SELECT RAISE(ABORT, 'transaction tax category must belong to the transaction scope');
        END;
        """
    )
    _verify_tax_schema(connection)


def _verify_tax_schema(connection: sqlite3.Connection) -> None:
    violations = []
    for table in ("tax_categories", "import_record_reviews", "transactions"):
        violations += connection.execute(f'PRAGMA foreign_key_check("{table}")').fetchall()
    if violations:
        raise RuntimeError(f"migration 8 produced {len(violations)} foreign-key violations")


_MIGRATIONS[8] = _migration_8


def _migration_9(connection: sqlite3.Connection) -> None:
    """Transfers: the user's decision that a posted withdrawal and deposit are one transfer (or are not).

    Additive only. Posted transactions are never changed; a link only records the decision, and existing data
    gets no links (no transfer is assumed for history). Decisions are never deleted: undoing one marks it
    ``withdrawn``, which is final. A transaction is in at most one confirmed transfer, and a pair has at most one
    active (confirmed or dismissed) decision.
    """
    connection.executescript(
        """BEGIN IMMEDIATE;
        CREATE TABLE transfer_links (
            id TEXT PRIMARY KEY,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            out_transaction_id TEXT NOT NULL REFERENCES transactions(id) ON DELETE RESTRICT,
            in_transaction_id TEXT NOT NULL REFERENCES transactions(id) ON DELETE RESTRICT,
            status TEXT NOT NULL CHECK (status IN ('confirmed', 'dismissed', 'withdrawn')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            CHECK (out_transaction_id <> in_transaction_id)
        );
        CREATE UNIQUE INDEX transfer_links_confirmed_out_uq ON transfer_links(out_transaction_id) WHERE status = 'confirmed';
        CREATE UNIQUE INDEX transfer_links_confirmed_in_uq ON transfer_links(in_transaction_id) WHERE status = 'confirmed';
        CREATE UNIQUE INDEX transfer_links_active_pair_uq ON transfer_links(out_transaction_id, in_transaction_id)
            WHERE status IN ('confirmed', 'dismissed');
        CREATE INDEX transfer_links_scope_idx ON transfer_links(scope_id, status);

        CREATE TRIGGER transfer_links_insert BEFORE INSERT ON transfer_links BEGIN
            SELECT RAISE(ABORT, 'a transfer decision starts confirmed or dismissed') WHERE NEW.status = 'withdrawn';
            SELECT RAISE(ABORT, 'both transactions must belong to the transfer scope')
            WHERE NOT EXISTS (SELECT 1 FROM transactions WHERE id = NEW.out_transaction_id AND scope_id = NEW.scope_id)
               OR NOT EXISTS (SELECT 1 FROM transactions WHERE id = NEW.in_transaction_id AND scope_id = NEW.scope_id);
        END;
        CREATE TRIGGER transfer_links_fixed BEFORE UPDATE OF scope_id, out_transaction_id, in_transaction_id ON transfer_links
        WHEN NEW.scope_id IS NOT OLD.scope_id OR NEW.out_transaction_id IS NOT OLD.out_transaction_id
          OR NEW.in_transaction_id IS NOT OLD.in_transaction_id BEGIN
            SELECT RAISE(ABORT, 'a transfer decision keeps its scope and transactions');
        END;
        CREATE TRIGGER transfer_links_status BEFORE UPDATE OF status ON transfer_links
        WHEN NEW.status IS NOT OLD.status AND NOT (OLD.status IN ('confirmed', 'dismissed') AND NEW.status = 'withdrawn') BEGIN
            SELECT RAISE(ABORT, 'a transfer decision can only be withdrawn');
        END;
        CREATE TRIGGER transfer_links_no_delete BEFORE DELETE ON transfer_links BEGIN
            SELECT RAISE(ABORT, 'transfer decisions are withdrawn, never deleted');
        END;
        """
    )
    _verify_transfer_schema(connection)


def _verify_transfer_schema(connection: sqlite3.Connection) -> None:
    if connection.execute('PRAGMA foreign_key_check("transfer_links")').fetchall():
        raise RuntimeError("migration 9 produced foreign-key violations")


_MIGRATIONS[9] = _migration_9


def _migration_10(connection: sqlite3.Connection) -> None:
    """Account numbers as printed on statements, so staged rows can be matched to the account they belong to.

    Additive only. Both columns start empty for every existing account: the legacy ``account_identifier`` is
    kept as it is and is not copied, so no account is matched until the user enters its number. The key (spaces
    and dashes removed, upper case) is unique within a scope, so a printed number matches at most one account.
    """
    connection.executescript(
        """BEGIN IMMEDIATE;
        ALTER TABLE bank_accounts ADD COLUMN account_number TEXT
            CHECK (account_number IS NULL OR length(trim(account_number)) BETWEEN 4 AND 40);
        ALTER TABLE bank_accounts ADD COLUMN account_number_key TEXT;
        CREATE UNIQUE INDEX bank_accounts_number_uq ON bank_accounts(scope_id, account_number_key)
            WHERE account_number_key IS NOT NULL;
        CREATE TRIGGER bank_accounts_number_insert BEFORE INSERT ON bank_accounts
        WHEN (NEW.account_number IS NULL) <> (NEW.account_number_key IS NULL) BEGIN
            SELECT RAISE(ABORT, 'an account number and its key are set together');
        END;
        CREATE TRIGGER bank_accounts_number_update BEFORE UPDATE OF account_number, account_number_key ON bank_accounts
        WHEN (NEW.account_number IS NULL) <> (NEW.account_number_key IS NULL) BEGIN
            SELECT RAISE(ABORT, 'an account number and its key are set together');
        END;
        """
    )


_MIGRATIONS[10] = _migration_10


def _migration_11(connection: sqlite3.Connection) -> None:
    """The built-in merchant list: whether a scope uses it, and entries a scope has switched off.

    Additive only, and empty: the list is off in every scope until the user turns it on. A scope's settings and
    exclusions are its own; the list's entries themselves live in code (``merchant_list.ENTRIES``).
    """
    connection.executescript(
        """BEGIN IMMEDIATE;
        CREATE TABLE merchant_list_settings (
            scope_id TEXT PRIMARY KEY REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        );
        CREATE TABLE merchant_list_exclusions (
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            merchant_key TEXT NOT NULL CHECK (length(merchant_key) BETWEEN 1 AND 100),
            excluded INTEGER NOT NULL CHECK (excluded IN (0, 1)),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            PRIMARY KEY (scope_id, merchant_key)
        );
        """
    )


_MIGRATIONS[11] = _migration_11


def _migration_12(connection: sqlite3.Connection) -> None:
    """A scope's own changes to the merchant list: another category for a built-in merchant, or a merchant it added.

    Additive only, and empty. A row whose key is a built-in entry replaces that entry's category in this scope; any
    other row is a merchant the user added. Rows are settings: removing one resets or drops the entry (audited).
    """
    connection.executescript(
        """BEGIN IMMEDIATE;
        CREATE TABLE merchant_list_entries (
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            merchant_key TEXT NOT NULL CHECK (length(merchant_key) BETWEEN 1 AND 100),
            category_id TEXT NOT NULL,
            match TEXT NOT NULL CHECK (match IN ('prefix', 'exact')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            PRIMARY KEY (scope_id, merchant_key),
            FOREIGN KEY(category_id, scope_id) REFERENCES expense_categories(id, scope_id) ON DELETE RESTRICT
        );
        """
    )


_MIGRATIONS[12] = _migration_12


def _migration_13(connection: sqlite3.Connection) -> None:
    """Allow deletion of unused bank accounts; foreign keys still protect staged and posted history."""
    connection.executescript(
        """BEGIN IMMEDIATE;
        DROP TRIGGER bank_accounts_no_delete;
        """
    )


_MIGRATIONS[13] = _migration_13


def _migration_14(connection: sqlite3.Connection) -> None:
    """Allow unresolved rows to remain reviewable after ready rows are posted individually."""
    connection.executescript(
        """BEGIN IMMEDIATE;
        DROP TRIGGER import_record_reviews_frozen_update;
        DROP TRIGGER import_record_reviews_frozen_insert;

        CREATE TRIGGER import_record_reviews_frozen_update BEFORE UPDATE ON import_record_reviews
        BEGIN
            SELECT RAISE(ABORT, 'review scope cannot be changed') WHERE NEW.scope_id IS NOT OLD.scope_id;
            SELECT RAISE(ABORT, 'tax category scope must match review scope')
            WHERE NEW.tax_category_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM tax_categories tc WHERE tc.id=NEW.tax_category_id AND tc.scope_id=NEW.scope_id);
            SELECT RAISE(ABORT, 'posted reviews cannot be changed')
            WHERE OLD.status = 'posted' OR EXISTS (
                SELECT 1 FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id
                JOIN import_batch_postings p ON p.batch_id = f.batch_id WHERE r.id = OLD.record_id) OR (
                NEW.record_id IS OLD.record_id AND NEW.scope_id IS OLD.scope_id
                AND EXISTS (SELECT 1 FROM transactions t WHERE t.source_record_id = OLD.record_id)
                AND NOT (OLD.status = 'pending' AND NEW.status = 'posted'
                    AND OLD.account_id IS NEW.account_id AND OLD.category_id IS NEW.category_id
                    AND OLD.tax_category_id IS NEW.tax_category_id AND OLD.transaction_date IS NEW.transaction_date
                    AND OLD.description IS NEW.description AND OLD.direction IS NEW.direction
                    AND OLD.amount_minor IS NEW.amount_minor AND OLD.currency IS NEW.currency
                    AND OLD.overlap_confirmed IS NEW.overlap_confirmed
                    AND OLD.cross_scope_confirmed IS NEW.cross_scope_confirmed AND OLD.created_at IS NEW.created_at));
        END;
        CREATE TRIGGER import_record_reviews_frozen_insert BEFORE INSERT ON import_record_reviews
        WHEN EXISTS (SELECT 1 FROM transactions t WHERE t.source_record_id = NEW.record_id) OR EXISTS (
            SELECT 1 FROM import_records r JOIN import_batch_files f ON f.id = r.batch_file_id
            JOIN import_batch_postings p ON p.batch_id = f.batch_id WHERE r.id = NEW.record_id) BEGIN
            SELECT RAISE(ABORT, 'posted reviews cannot be changed');
        END;
        """
    )


_MIGRATIONS[14] = _migration_14


def _migration_15(connection: sqlite3.Connection) -> None:
    """Register editing: where each category came from, a review flag, business/personal use, and edits.

    Additive only. ``category_source`` is ``user``, ``rule`` or ``builtin`` (the merchant list), NULL when
    uncategorized; existing rows take it from their history: the last category change by the user wins, else
    the source recorded when posted, else ``user`` (categorized before sources were recorded). ``use_type``
    NULL means the scope's own type. The ``posted_*`` columns stay NULL until the first edit, which copies the
    values as posted into them, so the original is never lost.
    """
    connection.executescript(
        """BEGIN IMMEDIATE;
        ALTER TABLE transactions ADD COLUMN category_source TEXT CHECK (category_source IS NULL OR category_source IN ('user', 'rule', 'builtin'));
        ALTER TABLE transactions ADD COLUMN use_type TEXT CHECK (use_type IS NULL OR use_type IN ('business', 'personal'));
        ALTER TABLE transactions ADD COLUMN flagged INTEGER NOT NULL DEFAULT 0 CHECK (flagged IN (0, 1));
        ALTER TABLE transactions ADD COLUMN flag_note TEXT CHECK (flag_note IS NULL OR length(flag_note) <= 500);
        ALTER TABLE transactions ADD COLUMN edited_at TEXT;
        ALTER TABLE transactions ADD COLUMN posted_date TEXT;
        ALTER TABLE transactions ADD COLUMN posted_description TEXT;
        ALTER TABLE transactions ADD COLUMN posted_amount_minor INTEGER;
        ALTER TABLE transactions ADD COLUMN posted_direction TEXT CHECK (posted_direction IS NULL OR posted_direction IN ('debit', 'credit'));
        -- The backfill (and any later look-up of one transaction's history) must not scan the whole history per row.
        CREATE INDEX audit_events_entity_idx ON audit_events(entity_type, entity_id, action);
        UPDATE transactions SET category_source = CASE
            WHEN EXISTS (SELECT 1 FROM audit_events e WHERE e.entity_type = 'transaction' AND e.entity_id = transactions.id
                         AND e.action = 'transaction_category_changed') THEN 'user'
            ELSE COALESCE((SELECT json_extract(e.after_json, '$.category_source') FROM audit_events e
                           WHERE e.entity_type = 'transaction' AND e.entity_id = transactions.id AND e.action = 'transaction_posted'
                           AND json_extract(e.after_json, '$.category_source') IN ('user', 'rule', 'builtin')
                           ORDER BY e.rowid DESC LIMIT 1), 'user') END
        WHERE category_id IS NOT NULL;
        """
    )


_MIGRATIONS[15] = _migration_15


def _migration_16(connection: sqlite3.Connection) -> None:
    """Duplicates: a posted transaction can be removed (hidden, never deleted) and groups can be marked not duplicates.

    Additive only. A removed transaction keeps every value and its source, so it still counts when a statement is
    imported again, and it can be restored; everything that reads the ledger leaves it out. A dismissal records
    that two transactions are not duplicates of each other (IDs in sorted order), so they are not suggested again.
    """
    connection.executescript(
        """BEGIN IMMEDIATE;
        ALTER TABLE transactions ADD COLUMN removed_at TEXT;
        ALTER TABLE transactions ADD COLUMN removed_reason TEXT CHECK (removed_reason IS NULL OR removed_reason IN ('duplicate'));
        CREATE TABLE duplicate_dismissals (
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            first_id TEXT NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
            second_id TEXT NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            PRIMARY KEY (first_id, second_id),
            CHECK (first_id < second_id)
        );
        """
    )


_MIGRATIONS[16] = _migration_16


def _migration_17(connection: sqlite3.Connection) -> None:
    """Index deposits by amount, so transfer suggestions look up a withdrawal's matching deposits instead of scanning."""
    connection.executescript(
        """BEGIN IMMEDIATE;
        CREATE INDEX transactions_deposit_amount_idx ON transactions(scope_id, deposit_hst_minor, original_currency);
        """
    )


_MIGRATIONS[17] = _migration_17


def _migration_18(connection: sqlite3.Connection) -> None:
    """AI rule check: runs (with progress), the suggestions they produced and the user's decisions, and what accepted
    suggestions taught (``alias`` / ``prefix`` patterns; one accepted 3 times is promoted to a definitive check)."""
    connection.executescript(
        """BEGIN IMMEDIATE;
        CREATE TABLE ai_runs (
            id TEXT PRIMARY KEY,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            model TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed')),
            total_steps INTEGER NOT NULL DEFAULT 0,
            done_steps INTEGER NOT NULL DEFAULT 0,
            suggestion_count INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            finished_at TEXT
        );
        CREATE TABLE ai_suggestions (
            id TEXT PRIMARY KEY,
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            run_id TEXT NOT NULL REFERENCES ai_runs(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK (kind IN ('ai_new_rule', 'ai_align')),
            dedupe_key TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'rejected', 'stale')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            decided_at TEXT
        );
        CREATE INDEX ai_suggestions_scope_status_idx ON ai_suggestions(scope_id, status);
        CREATE TABLE ai_learned (
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            kind TEXT NOT NULL CHECK (kind IN ('alias', 'prefix')),
            signature TEXT NOT NULL,
            pattern TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            accepted INTEGER NOT NULL DEFAULT 0,
            promoted_at TEXT,
            PRIMARY KEY (scope_id, kind, signature)
        );
        -- Merchants already asked about, so each run moves on to others (cleared once every merchant was asked).
        CREATE TABLE ai_asked (
            scope_id TEXT NOT NULL REFERENCES accounting_scopes(id) ON DELETE RESTRICT,
            merchant_key TEXT NOT NULL,
            asked_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            PRIMARY KEY (scope_id, merchant_key)
        );
        """
    )


_MIGRATIONS[18] = _migration_18
# Migrations that rebuild a table must run with foreign-key enforcement off (set outside the transaction).
_REBUILD_MIGRATIONS = {3, 4}


def connect(database: str | Path = "accounting.sqlite3") -> sqlite3.Connection:
    """Open a SQLite database with foreign keys and row access enabled."""
    path = str(database)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def migrate(connection: sqlite3.Connection, backup_dir: str | Path | None = None) -> None:
    """Apply all pending migrations atomically and reject newer databases.

    Upgrading an existing database first requires a verified backup in ``backup_dir``; without one the
    database is left untouched.
    """
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT "
        "(strftime('%Y-%m-%dT%H:%M:%fZ','now')))"
    )
    connection.commit()
    applied = {row[0] for row in connection.execute("SELECT version FROM schema_migrations")}
    current = max(applied, default=0)
    if current > SCHEMA_VERSION:
        raise RuntimeError(f"Database schema {current} is newer than supported {SCHEMA_VERSION}")
    pending = range(current + 1, SCHEMA_VERSION + 1)
    if current and pending:
        if backup_dir is None:
            raise RuntimeError("A verified pre-migration backup location is required to upgrade an existing database")
        create_verified_backup(connection, Path(backup_dir), f"pre-v{SCHEMA_VERSION}")
    for version in pending:
        migration = _MIGRATIONS[version]
        rebuild = version in _REBUILD_MIGRATIONS
        foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()[0]
        if rebuild:
            connection.execute("PRAGMA foreign_keys = OFF")  # only effective outside a transaction
        try:
            migration(connection)
            connection.execute("INSERT INTO schema_migrations(version) VALUES (?)", (version,))
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            if rebuild:
                connection.execute(f"PRAGMA foreign_keys = {'ON' if foreign_keys else 'OFF'}")

