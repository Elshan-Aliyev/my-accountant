import hashlib
import sqlite3

import pytest

import accounting.backup as backup
import accounting.db as db
from accounting.db import connect, migrate
from accounting.imports import process_batch, scan_folder
from accounting.recovery import create_recovery_set, verify_recovery_set

PERSONAL, BUSINESS = "default-personal", "default-business"
STATEMENT = b"Date,Description,Account Number,Debit CAD,Credit CAD\n2026-01-05,Synthetic Five Rent,TEST-M5,90.00,\n"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def v4_database(tmp_path, monkeypatch):
    real = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", 4)
    path = tmp_path / "v4.sqlite3"
    connection = connect(path)
    migrate(connection)
    folder = tmp_path / "src"
    folder.mkdir()
    (folder / "statement.csv").write_bytes(STATEMENT)
    process_batch(connection, scan_folder(connection, str(folder), PERSONAL)["id"])
    connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('p-acct',?,'Synthetic','synthetic','chequing','CAD')", (PERSONAL,))
    connection.commit()
    monkeypatch.setattr(db, "SCHEMA_VERSION", real)
    return connection, path


def versions(connection):
    return [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY version")]


def test_fresh_database_reaches_version_5_with_review_table():
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    assert db.SCHEMA_VERSION >= 5 and versions(connection) == list(range(1, db.SCHEMA_VERSION + 1))
    columns = [r[1] for r in connection.execute("PRAGMA table_info(import_record_reviews)")]
    assert {"record_id", "scope_id", "account_id", "transaction_date", "description", "direction", "amount_minor",
            "currency", "overlap_confirmed", "cross_scope_confirmed", "status"} <= set(columns)
    fks = connection.execute("PRAGMA foreign_key_list(import_record_reviews)").fetchall()
    assert any(fk[2] == "bank_accounts" and fk[3] == "scope_id" for fk in fks)  # composite (account_id, scope_id)


def test_populated_version_4_database_migrates_without_changing_data(tmp_path, monkeypatch):
    connection, path = v4_database(tmp_path, monkeypatch)
    tables = ("import_batches", "import_batch_files", "import_records", "source_documents", "bank_accounts", "transactions", "audit_events")
    columns = {t: [d[0] for d in connection.execute(f"SELECT * FROM {t} LIMIT 0").description] for t in tables}
    before = {t: [tuple(r) for r in connection.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables}
    migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == list(range(1, db.SCHEMA_VERSION + 1))
    assert len(list((tmp_path / "backups").glob(f"*pre-v{db.SCHEMA_VERSION}*.json"))) == 1
    # Later migrations only add columns; every value that existed is unchanged.
    assert {t: [tuple(r[c] for c in columns[t]) for r in connection.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables} == before
    assert connection.execute("SELECT COUNT(*) FROM import_record_reviews").fetchone()[0] == 0  # nothing invented
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    connection.close()


def test_failure_before_commit_and_backup_failure_leave_database_byte_identical(tmp_path, monkeypatch):
    connection, path = v4_database(tmp_path, monkeypatch)
    before = sha(path)
    monkeypatch.setattr(db, "_verify_review_schema", lambda conn: (_ for _ in ()).throw(RuntimeError("injected")))
    with pytest.raises(RuntimeError, match="injected"):
        migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == [1, 2, 3, 4]
    assert connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='import_record_reviews'").fetchone()[0] == 0
    monkeypatch.setattr(backup, "_verify_backup", lambda *a, **k: (_ for _ in ()).throw(backup.BackupVerificationError("injected")))
    with pytest.raises(backup.BackupVerificationError):
        migrate(connection, backup_dir=tmp_path / "backups2")
    assert versions(connection) == [1, 2, 3, 4]
    connection.close()
    assert sha(path) == before


def test_database_rejects_cross_scope_reviews_and_accounts(tmp_path, monkeypatch):
    connection, path = v4_database(tmp_path, monkeypatch)
    migrate(connection, backup_dir=tmp_path / "backups")
    connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('b-acct',?,'Biz','biz','chequing','CAD')", (BUSINESS,))
    record = connection.execute("SELECT id FROM import_records").fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError):  # a Personal row cannot use a Business account
        connection.execute("INSERT INTO import_record_reviews(record_id,scope_id,account_id) VALUES (?,?, 'b-acct')", (record, PERSONAL))
    with pytest.raises(sqlite3.IntegrityError, match="scope"):  # the review must carry the row's own scope
        connection.execute("INSERT INTO import_record_reviews(record_id,scope_id) VALUES (?,?)", (record, BUSINESS))
    connection.execute("INSERT INTO import_record_reviews(record_id,scope_id,account_id) VALUES (?,?, 'p-acct')", (record, PERSONAL))
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE import_record_reviews SET scope_id=? WHERE record_id=?", (BUSINESS, record))
    for bad in ("direction='sideways'", "amount_minor=0", "amount_minor=1.5", "currency='cad'", "status='done'", "overlap_confirmed=2"):
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(f"UPDATE import_record_reviews SET {bad} WHERE record_id=?", (record,))


def test_recovery_sets_work_on_the_version_5_schema(tmp_path, monkeypatch):
    connection, path = v4_database(tmp_path, monkeypatch)
    migrate(connection, backup_dir=tmp_path / "backups")
    connection.close()
    manifest = create_recovery_set(path, tmp_path / "evidence", tmp_path / "sets", "v5")
    assert manifest["database"]["schema_versions"] == list(range(1, db.SCHEMA_VERSION + 1))
    assert verify_recovery_set(tmp_path / "sets" / manifest["set_name"])["status"] == "verified"
