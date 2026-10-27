import sqlite3

import pytest

from accounting.db import SCHEMA_VERSION, _migration_1, migrate

ALL_VERSIONS = list(range(1, SCHEMA_VERSION + 1))
ACCOUNT_INSERT = "INSERT INTO bank_accounts(id, scope_id, name, name_key, account_type, currency) VALUES (?, ?, ?, ?, 'chequing', 'CAD')"


def initialized_db() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    return connection


def test_migration_creates_sprint_one_schema_and_is_idempotent():
    connection = initialized_db()
    migrate(connection)
    tables = {
        row[0]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {
        "schema_migrations",
        "accounting_scopes",
        "bank_accounts",
        "expense_categories",
        "transactions",
        "application_settings",
        "audit_events",
        "import_batches",
        "source_documents",
        "import_batch_files",
        "import_records",
    } <= tables
    assert [row[0] for row in connection.execute("SELECT version FROM schema_migrations")] == ALL_VERSIONS


def test_sprint_one_database_migrates_forward_without_losing_existing_rows(tmp_path):
    database_path = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT 'legacy')"
    )
    _migration_1(connection)
    connection.execute(
        "INSERT INTO accounting_scopes(id,name,scope_type) VALUES ('legacy-personal','Legacy Personal','personal')"
    )
    connection.execute(
        "INSERT INTO transactions(id,scope_id,description,original_amount_minor) VALUES ('legacy-tx','legacy-personal','kept',1234)"
    )
    connection.execute("INSERT INTO schema_migrations(version) VALUES (1)")
    connection.commit()

    migrate(connection, backup_dir=tmp_path / "backups")
    assert [row[0] for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")] == ALL_VERSIONS
    assert len(list((tmp_path / "backups").glob("*.json"))) == 1
    preserved = connection.execute(
        "SELECT scope_id,description,original_amount_minor FROM transactions WHERE id='legacy-tx'"
    ).fetchone()
    assert tuple(preserved) == ("legacy-personal", "kept", 1234)
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    connection.close()


def test_personal_and_business_records_are_separate_by_scope():
    connection = initialized_db()
    connection.executemany(
        "INSERT INTO accounting_scopes(id, name, scope_type) VALUES (?, ?, ?)",
        [("personal", "Personal", "personal"), ("business", "Business", "business")],
    )
    connection.executemany(
        ACCOUNT_INSERT,
        [("p-account", "personal", "Checking", "checking"), ("b-account", "business", "Checking", "checking")],
    )
    connection.executemany(
        "INSERT INTO transactions(id, scope_id, account_id, description) VALUES (?, ?, ?, ?)",
        [("p-tx", "personal", "p-account", "Personal purchase"),
         ("b-tx", "business", "b-account", "Business purchase")],
    )
    personal_rows = connection.execute(
        "SELECT id FROM transactions WHERE scope_id = ?", ("personal",)
    ).fetchall()
    assert [row["id"] for row in personal_rows] == ["p-tx"]


def test_transaction_scope_cannot_reference_account_in_another_scope():
    connection = initialized_db()
    connection.executemany(
        "INSERT INTO accounting_scopes(id, name, scope_type) VALUES (?, ?, ?)",
        [("personal", "Personal", "personal"), ("business", "Business", "business")],
    )
    connection.execute(ACCOUNT_INSERT, ("p-account", "personal", "Checking", "checking"))
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO transactions(id, scope_id, account_id) VALUES (?, ?, ?)",
            ("bad-tx", "business", "p-account"),
        )


def test_transaction_scope_cannot_reference_category_in_another_scope():
    connection = initialized_db()
    connection.executemany(
        "INSERT INTO accounting_scopes(id, name, scope_type) VALUES (?, ?, ?)",
        [("personal", "Personal", "personal"), ("business", "Business", "business")],
    )
    connection.execute(
        "INSERT INTO expense_categories(id, scope_id, name) VALUES (?, ?, ?)",
        ("p-category", "personal", "Meals"),
    )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO transactions(id, scope_id, category_id) VALUES (?, ?, ?)",
            ("bad-tx", "business", "p-category"),
        )


def test_monetary_values_reject_fractional_minor_units():
    connection = initialized_db()
    connection.execute(
        "INSERT INTO accounting_scopes(id, name, scope_type) VALUES (?, ?, ?)",
        ("personal", "Personal", "personal"),
    )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO transactions(id, scope_id, original_amount_minor) VALUES (?, ?, ?)",
            ("fractional", "personal", 123.45),
        )


def test_audit_events_are_append_only_and_settings_are_keyed():
    connection = initialized_db()
    connection.execute(
        "INSERT INTO application_settings(key, value_json) VALUES (?, ?)",
        ("locale", '"en-CA"'),
    )
    connection.execute(
        "INSERT INTO audit_events(id, actor, action, entity_type, entity_id) "
        "VALUES (?, ?, ?, ?, ?)",
        ("event-1", "user", "created", "scope", "personal"),
    )
    with pytest.raises(sqlite3.IntegrityError, match="audit events are immutable"):
        connection.execute("UPDATE audit_events SET action = 'changed' WHERE id = 'event-1'")
    with pytest.raises(sqlite3.IntegrityError, match="audit events are immutable"):
        connection.execute("DELETE FROM audit_events WHERE id = 'event-1'")
    assert connection.execute(
        "SELECT value_json FROM application_settings WHERE key = 'locale'"
    ).fetchone()[0] == '"en-CA"'

