"""SQLite connection and versioned schema migrations."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable

SCHEMA_VERSION = 2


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


def connect(database: str | Path = "accounting.sqlite3") -> sqlite3.Connection:
    """Open a SQLite database with foreign keys and row access enabled."""
    path = str(database)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def migrate(connection: sqlite3.Connection) -> None:
    """Apply all pending migrations atomically and reject newer databases."""
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT "
        "(strftime('%Y-%m-%dT%H:%M:%fZ','now')))"
    )
    applied = {row[0] for row in connection.execute("SELECT version FROM schema_migrations")}
    current = max(applied, default=0)
    if current > SCHEMA_VERSION:
        raise RuntimeError(f"Database schema {current} is newer than supported {SCHEMA_VERSION}")
    for version in range(current + 1, SCHEMA_VERSION + 1):
        migration = _MIGRATIONS[version]
        try:
            migration(connection)
            connection.execute("INSERT INTO schema_migrations(version) VALUES (?)", (version,))
            connection.commit()
        except Exception:
            connection.rollback()
            raise

