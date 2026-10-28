import hashlib
import sqlite3

import pytest

import accounting.backup as backup
import accounting.db as db
from accounting.db import connect, migrate
from accounting.imports import process_batch, scan_folder
from accounting.recovery import create_recovery_set, verify_recovery_set

PERSONAL, BUSINESS = "default-personal", "default-business"
STATEMENT = b"Date,Description,Account Number,Debit CAD,Credit CAD\n2026-01-06,Synthetic Six Rent,TEST-M6,90.00,\n"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def v5_database(tmp_path, monkeypatch):
    real = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", 5)
    path = tmp_path / "v5.sqlite3"
    connection = connect(path)
    migrate(connection)
    folder = tmp_path / "src"
    folder.mkdir()
    (folder / "statement.csv").write_bytes(STATEMENT)
    batch_id = scan_folder(connection, str(folder), PERSONAL)["id"]
    process_batch(connection, batch_id)
    connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('p-acct',?,'Synthetic','synthetic','chequing','CAD')", (PERSONAL,))
    record = connection.execute("SELECT id FROM import_records").fetchone()[0]
    connection.execute("INSERT INTO import_record_reviews(record_id,scope_id,account_id) VALUES (?,?,'p-acct')", (record, PERSONAL))
    connection.commit()
    monkeypatch.setattr(db, "SCHEMA_VERSION", real)
    return connection, path, batch_id, record


def versions(connection):
    return [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY version")]


def test_fresh_database_reaches_version_6_with_posting_schema():
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    assert db.SCHEMA_VERSION >= 6 and versions(connection) == list(range(1, db.SCHEMA_VERSION + 1))
    columns = [r[1] for r in connection.execute("PRAGMA table_info(transactions)")]
    assert "source_record_id" in columns
    assert any(fk[2] == "import_records" and fk[3] == "source_record_id" for fk in connection.execute("PRAGMA foreign_key_list(transactions)"))
    posting = {r[1] for r in connection.execute("PRAGMA table_info(import_batch_postings)")}
    assert {"batch_id", "scope_id", "posted_count", "excluded_count", "posted_at"} <= posting


def test_populated_version_5_database_migrates_without_changing_data(tmp_path, monkeypatch):
    connection, path, _, _ = v5_database(tmp_path, monkeypatch)
    tables = ("import_batches", "import_batch_files", "import_records", "import_record_reviews", "source_documents",
              "bank_accounts", "audit_events")
    columns = {t: [d[0] for d in connection.execute(f"SELECT * FROM {t} LIMIT 0").description] for t in tables}
    before = {t: [tuple(r) for r in connection.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables}
    migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == list(range(1, db.SCHEMA_VERSION + 1))
    assert len(list((tmp_path / "backups").glob(f"*pre-v{db.SCHEMA_VERSION}*.json"))) == 1
    # Later migrations may add columns (migration 7: import_record_reviews.category_id); existing values never change.
    assert {t: [tuple(r[col] for col in columns[t]) for r in connection.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables} == before
    assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM import_batch_postings").fetchone()[0] == 0
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_failure_before_commit_and_backup_failure_leave_database_byte_identical(tmp_path, monkeypatch):
    connection, path, _, _ = v5_database(tmp_path, monkeypatch)
    before = sha(path)
    monkeypatch.setattr(db, "_verify_posting_schema", lambda conn: (_ for _ in ()).throw(RuntimeError("injected")))
    with pytest.raises(RuntimeError, match="injected"):
        migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == [1, 2, 3, 4, 5]
    assert connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='import_batch_postings'").fetchone()[0] == 0
    assert "source_record_id" not in [r[1] for r in connection.execute("PRAGMA table_info(transactions)")]
    monkeypatch.setattr(backup, "_verify_backup", lambda *a, **k: (_ for _ in ()).throw(backup.BackupVerificationError("injected")))
    with pytest.raises(backup.BackupVerificationError):
        migrate(connection, backup_dir=tmp_path / "backups2")
    assert versions(connection) == [1, 2, 3, 4, 5]
    connection.close()
    assert sha(path) == before


def _transaction(connection, tx_id, scope, record, account="p-acct"):
    connection.execute(
        "INSERT INTO transactions(id,scope_id,account_id,transaction_date,description,source_record_id) VALUES (?,?,?,?,?,?)",
        (tx_id, scope, account, "2026-01-06", "Synthetic Six Rent", record))


def test_database_guards_posted_transactions_and_postings(tmp_path, monkeypatch):
    connection, _, batch_id, record = v5_database(tmp_path, monkeypatch)
    migrate(connection, backup_dir=tmp_path / "backups")
    connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('b-acct',?,'Biz','biz','chequing','CAD')", (BUSINESS,))
    with pytest.raises(sqlite3.IntegrityError, match="scope"):  # a Personal staged row cannot become a Business transaction
        _transaction(connection, "t-x", BUSINESS, record, "b-acct")
    _transaction(connection, "t-1", PERSONAL, record)
    with pytest.raises(sqlite3.IntegrityError):  # one transaction per staged row
        _transaction(connection, "t-2", PERSONAL, record)
    for change in ("source_record_id = NULL", f"scope_id = '{BUSINESS}'"):
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(f"UPDATE transactions SET {change} WHERE id = 't-1'")
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("DELETE FROM transactions WHERE id = 't-1'")
    with pytest.raises(sqlite3.IntegrityError, match="scope"):
        connection.execute("INSERT INTO import_batch_postings(batch_id,scope_id,posted_count,excluded_count) VALUES (?,?,1,0)", (batch_id, BUSINESS))
    with pytest.raises(sqlite3.IntegrityError):  # an empty posting is not a posting
        connection.execute("INSERT INTO import_batch_postings(batch_id,scope_id,posted_count,excluded_count) VALUES (?,?,0,0)", (batch_id, PERSONAL))
    connection.execute("UPDATE import_record_reviews SET status = 'posted' WHERE record_id = ?", (record,))
    with pytest.raises(sqlite3.IntegrityError):  # a posted review is frozen
        connection.execute("UPDATE import_record_reviews SET description = 'changed' WHERE record_id = ?", (record,))
    connection.execute("INSERT INTO import_batch_postings(batch_id,scope_id,posted_count,excluded_count) VALUES (?,?,1,0)", (batch_id, PERSONAL))
    for statement in ("UPDATE import_batch_postings SET posted_count = 2", "DELETE FROM import_batch_postings"):
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(statement)
    with pytest.raises(sqlite3.IntegrityError):  # nothing in a posted batch can be reviewed any more
        connection.execute("UPDATE import_record_reviews SET overlap_confirmed = 1 WHERE record_id = ?", (record,))


def test_recovery_sets_work_on_the_version_6_schema(tmp_path, monkeypatch):
    connection, path, _, record = v5_database(tmp_path, monkeypatch)
    migrate(connection, backup_dir=tmp_path / "backups")
    _transaction(connection, "t-1", PERSONAL, record)
    connection.commit()
    connection.close()
    manifest = create_recovery_set(path, tmp_path / "evidence", tmp_path / "sets", "v6")
    assert manifest["database"]["schema_versions"] == list(range(1, db.SCHEMA_VERSION + 1))
    assert verify_recovery_set(tmp_path / "sets" / manifest["set_name"])["status"] == "verified"
