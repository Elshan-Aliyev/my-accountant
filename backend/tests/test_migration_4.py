import hashlib
import sqlite3

import pytest

import accounting.backup as backup
import accounting.db as db
from accounting.db import connect, migrate
from accounting.imports import process_batch, scan_folder
from accounting.recovery import create_recovery_set, verify_recovery_set

PERSONAL, BUSINESS = "default-personal", "default-business"
STATEMENT = b"Date,Description,Account Number,Debit CAD,Credit CAD\n2025-12-01,Synthetic Migration Rent,TEST-M4,250.00,\n"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def v3_database(tmp_path, monkeypatch, legacy_accounts=(("legacy-acct", PERSONAL, "Chequing 1"),)):
    """A populated database at schema 3, as Increment 3 builds left it."""
    real_version = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", 3)
    path = tmp_path / "v3.sqlite3"
    connection = connect(path)
    migrate(connection)
    folder = tmp_path / "src"
    folder.mkdir()
    (folder / "statement.csv").write_bytes(STATEMENT)
    process_batch(connection, scan_folder(connection, str(folder), PERSONAL)["id"])
    for account_id, scope, identifier in legacy_accounts:
        connection.execute("INSERT INTO bank_accounts(id,scope_id,institution_name,account_identifier,currency,is_active) VALUES (?,?,'Synthetic Bank',?,'CAD',1)",
                           (account_id, scope, identifier))
    if legacy_accounts:
        connection.execute("INSERT INTO transactions(id,scope_id,account_id,description,original_amount_minor) VALUES ('legacy-tx',?,?,'Synthetic legacy',100)",
                           (legacy_accounts[0][1], legacy_accounts[0][0]))
    connection.commit()
    monkeypatch.setattr(db, "SCHEMA_VERSION", real_version)
    return connection, path


def versions(connection):
    return [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY version")]


def rows(connection, table):
    return connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()


def test_fresh_database_reaches_version_4_with_account_model():
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    assert db.SCHEMA_VERSION >= 4 and versions(connection) == list(range(1, db.SCHEMA_VERSION + 1))
    columns = {r[1]: r for r in connection.execute("PRAGMA table_info(bank_accounts)")}
    assert {"id", "scope_id", "name", "name_key", "account_type", "currency", "is_active", "created_at", "updated_at"} <= set(columns)
    assert columns["account_identifier"][3] == 0  # no longer required: no account numbers are needed
    fks = connection.execute("PRAGMA foreign_key_list(transactions)").fetchall()
    assert any(fk[2] == "bank_accounts" and fk[3] == "scope_id" for fk in fks)  # composite (account_id, scope_id)
    names = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE tbl_name='bank_accounts'")}
    assert {"bank_accounts_scope_immutable", "accounts_scope_idx"} <= names
    assert "bank_accounts_no_delete" not in names
    assert connection.execute("SELECT COUNT(*) FROM bank_accounts").fetchone()[0] == 0  # nothing invented
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_populated_version_3_database_migrates_without_changing_other_data(tmp_path, monkeypatch):
    connection, path = v3_database(tmp_path, monkeypatch)
    untouched = ("import_batches", "import_batch_files", "import_records", "source_documents", "transactions", "accounting_scopes")
    columns = {table: [d[0] for d in connection.execute(f'SELECT * FROM "{table}" LIMIT 0').description] for table in untouched}
    before = {table: [tuple(r) for r in rows(connection, table)] for table in untouched}
    migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == list(range(1, db.SCHEMA_VERSION + 1))
    assert len(list((tmp_path / "backups").glob(f"*pre-v{db.SCHEMA_VERSION}*.json"))) == 1
    # Later migrations may add columns (migration 6: transactions.source_record_id); existing values never change.
    assert {table: [tuple(r[c] for c in columns[table]) for r in rows(connection, table)] for table in untouched} == before
    account = connection.execute("SELECT * FROM bank_accounts").fetchone()
    assert (account["id"], account["scope_id"], account["name"], account["name_key"], account["account_type"],
            account["currency"], account["is_active"], account["account_identifier"], account["institution_name"]) == (
        "legacy-acct", PERSONAL, "Chequing 1", "chequing 1", "other", "CAD", 1, "Chequing 1", "Synthetic Bank")
    assert connection.execute("SELECT COUNT(*) FROM bank_accounts").fetchone()[0] == 1
    assert connection.execute("SELECT account_id FROM transactions WHERE id='legacy-tx'").fetchone()[0] == "legacy-acct"
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    connection.close()


def test_failure_after_rebuild_leaves_database_byte_identical(tmp_path, monkeypatch):
    connection, path = v3_database(tmp_path, monkeypatch)
    before = sha(path)
    reached = {}

    def failing_check(conn):
        reached["name_column"] = "name" in [r[1] for r in conn.execute("PRAGMA table_info(bank_accounts)")]
        raise RuntimeError("injected failure before commit")

    monkeypatch.setattr(db, "_verify_account_rebuild", failing_check)
    with pytest.raises(RuntimeError, match="injected"):
        migrate(connection, backup_dir=tmp_path / "backups")
    assert reached == {"name_column": True}
    assert versions(connection) == [1, 2, 3]
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    connection.close()
    assert sha(path) == before


def test_backup_failure_prevents_migration_4(tmp_path, monkeypatch):
    connection, path = v3_database(tmp_path, monkeypatch)
    before = sha(path)
    monkeypatch.setattr(backup, "_verify_backup", lambda *a, **k: (_ for _ in ()).throw(backup.BackupVerificationError("injected")))
    with pytest.raises(backup.BackupVerificationError):
        migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == [1, 2, 3]
    connection.close()
    assert sha(path) == before


def test_legacy_names_that_collide_after_normalisation_stop_the_migration(tmp_path, monkeypatch):
    connection, path = v3_database(tmp_path, monkeypatch, legacy_accounts=(
        ("a1", PERSONAL, "Main Chequing"), ("a2", PERSONAL, "main  chequing")))
    before = sha(path)
    with pytest.raises(RuntimeError, match="manual review"):
        migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == [1, 2, 3]
    connection.close()
    assert sha(path) == before


def test_database_enforces_account_ownership_and_lifecycle():
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    insert = ("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES (?,?,?,?,?,?)")
    connection.execute(insert, ("p1", PERSONAL, "Main", "main", "chequing", "CAD"))
    connection.execute(insert, ("b1", BUSINESS, "Main", "main", "chequing", "CAD"))  # same name, other scope
    for bad in (("p2", PERSONAL, "Main", "main", "savings", "CAD"),          # duplicate name in scope
                ("p3", PERSONAL, "X", "x", "brokerage", "CAD"),             # unsupported type
                ("p4", PERSONAL, "Y", "y", "cash", "cad"),                  # malformed currency
                ("p5", PERSONAL, "Z", "z", "cash", "CAD1"),
                ("p6", "no-such-scope", "W", "w", "cash", "CAD")):
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(insert, bad)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE bank_accounts SET is_active=2 WHERE id='p1'")
    with pytest.raises(sqlite3.IntegrityError, match="scope"):
        connection.execute("UPDATE bank_accounts SET scope_id=? WHERE id='p1'", (BUSINESS,))
    connection.execute("INSERT INTO transactions(id,scope_id,account_id) VALUES ('t0',?, 'p1')", (PERSONAL,))
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("DELETE FROM bank_accounts WHERE id='p1'")
    with pytest.raises(sqlite3.IntegrityError):  # a Business transaction cannot use a Personal account
        connection.execute("INSERT INTO transactions(id,scope_id,account_id) VALUES ('t1',?, 'p1')", (BUSINESS,))
    connection.execute("INSERT INTO transactions(id,scope_id,account_id) VALUES ('t2',?, 'b1')", (BUSINESS,))


def test_recovery_sets_work_on_the_version_4_schema(tmp_path, monkeypatch):
    connection, path = v3_database(tmp_path, monkeypatch)
    migrate(connection, backup_dir=tmp_path / "backups")
    connection.close()
    manifest = create_recovery_set(path, tmp_path / "evidence", tmp_path / "sets", "v4")
    assert manifest["database"]["schema_versions"] == list(range(1, db.SCHEMA_VERSION + 1))
    assert verify_recovery_set(tmp_path / "sets" / manifest["set_name"])["status"] == "verified"
