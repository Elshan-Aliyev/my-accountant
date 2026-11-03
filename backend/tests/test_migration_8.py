import hashlib
import sqlite3

import pytest

import accounting.db as db
from accounting.db import connect, migrate
from accounting.recovery import create_recovery_set, verify_recovery_set

PERSONAL, BUSINESS = "default-personal", "default-business"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def v7_database(tmp_path, monkeypatch):
    real = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", 7)
    path = tmp_path / "v7.sqlite3"
    connection = connect(path)
    migrate(connection)
    connection.executescript(
        "INSERT INTO import_batches(id,scope_id,selected_folder,status) VALUES ('b','default-personal','x','completed');"
        f"INSERT INTO source_documents(id,scope_id,sha256,file_name,original_path,size_bytes,detected_format) VALUES ('d','default-personal','{'a' * 64}','s.csv','x',1,'csv');"
        f"INSERT INTO import_batch_files(id,batch_id,document_id,relative_path,original_path,sha256,status) VALUES ('f','b','d','s.csv','x','{'a' * 64}','parsed');"
        "INSERT INTO import_records(id,batch_file_id,source_locator,extraction_method,description,debit_minor,record_json) VALUES ('r','f','row:2','csv','Synthetic Hardware',11300,'{}');"
        "INSERT INTO import_record_reviews(record_id,scope_id) VALUES ('r','default-personal');"
        "INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('a','default-personal','Synthetic','synthetic','chequing','CAD');"
        "INSERT INTO transactions(id,scope_id,account_id,transaction_date,description,withdrawal_hst_minor,deposit_hst_minor,source_record_id) "
        "VALUES ('t','default-personal','a','2026-01-01','Synthetic Hardware',11300,0,'r');")
    connection.commit()
    monkeypatch.setattr(db, "SCHEMA_VERSION", real)
    return connection, path


def versions(connection):
    return [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY version")]


def test_fresh_database_reaches_version_8_with_tax_schema():
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    assert versions(connection) == list(range(1, db.SCHEMA_VERSION + 1))
    assert {"id", "scope_id", "name", "name_key", "treatment", "rate_bp", "is_active"} <= {r[1] for r in connection.execute("PRAGMA table_info(tax_categories)")}
    assert "tax_category_id" in {r[1] for r in connection.execute("PRAGMA table_info(import_record_reviews)")}
    assert {"tax_category_id", "tax_rate_bp"} <= {r[1] for r in connection.execute("PRAGMA table_info(transactions)")}


def test_existing_data_is_preserved_and_nothing_is_classified(tmp_path, monkeypatch):
    connection, _ = v7_database(tmp_path, monkeypatch)
    tables = ("import_records", "import_record_reviews", "transactions", "audit_events")
    columns = {t: [d[0] for d in connection.execute(f"SELECT * FROM {t} LIMIT 0").description] for t in tables}
    before = {t: [tuple(r) for r in connection.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables}
    migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == list(range(1, db.SCHEMA_VERSION + 1))
    assert len(list((tmp_path / "backups").glob(f"*pre-v{db.SCHEMA_VERSION}*.json"))) == 1
    assert {t: [tuple(r[c] for c in columns[t]) for r in connection.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables} == before
    # The existing transaction stays undetermined: no tax is invented for history.
    assert tuple(connection.execute("SELECT hst_treatment, tax_category_id, tax_rate_bp, hst_amount_minor FROM transactions").fetchone()) == ("undetermined", None, None, None)
    assert connection.execute("SELECT COUNT(*) FROM tax_categories").fetchone()[0] == 0
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_failure_before_commit_leaves_database_byte_identical(tmp_path, monkeypatch):
    connection, path = v7_database(tmp_path, monkeypatch)
    before = sha(path)
    monkeypatch.setattr(db, "_verify_tax_schema", lambda conn: (_ for _ in ()).throw(RuntimeError("injected")))
    with pytest.raises(RuntimeError, match="injected"):
        migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == list(range(1, 8))
    assert connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='tax_categories'").fetchone()[0] == 0
    connection.close()
    assert sha(path) == before


def test_database_guards_tax_categories(tmp_path, monkeypatch):
    connection, _ = v7_database(tmp_path, monkeypatch)
    migrate(connection, backup_dir=tmp_path / "backups")
    add = "INSERT INTO tax_categories(id,scope_id,name,name_key,treatment,rate_bp) VALUES (?,?,?,?,?,?)"
    connection.execute(add, ("x-p", PERSONAL, "HST 13%", "hst 13%", "included", 1300))
    connection.execute(add, ("x-b", BUSINESS, "HST 13%", "hst 13%", "included", 1300))  # same name in another scope
    for bad in (("x1", PERSONAL, "hst 13%", "hst 13%", "included", 1300),   # case-insensitive duplicate
                ("x2", PERSONAL, "No rate", "no rate", "included", None),     # included needs a rate
                ("x3", PERSONAL, "Zero", "zero", "zero_rated", 1300),         # zero-rated has no rate
                ("x4", PERSONAL, "Huge", "huge", "included", 5001),
                ("x5", PERSONAL, "Added", "added", "additional", 1300),       # not supported
                ("x6", PERSONAL, "Float", "float", "included", 13.5)):
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(add, bad)
    for statement in ("DELETE FROM tax_categories WHERE id='x-p'", f"UPDATE tax_categories SET scope_id='{BUSINESS}' WHERE id='x-p'",
                      "UPDATE tax_categories SET rate_bp=1500 WHERE id='x-p'", "UPDATE tax_categories SET treatment='exempt', rate_bp=NULL WHERE id='x-p'"):
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(statement)
    connection.execute("UPDATE tax_categories SET name='HST 13% ON', name_key='hst 13% on' WHERE id='x-p'")  # renaming is fine
    with pytest.raises(sqlite3.IntegrityError, match="scope"):
        connection.execute("UPDATE import_record_reviews SET tax_category_id='x-b' WHERE record_id='r'")
    with pytest.raises(sqlite3.IntegrityError, match="posted reviews"):
        connection.execute("UPDATE import_record_reviews SET tax_category_id='x-p' WHERE record_id='r'")


def test_recovery_sets_work_on_the_version_8_schema(tmp_path, monkeypatch):
    connection, path = v7_database(tmp_path, monkeypatch)
    migrate(connection, backup_dir=tmp_path / "backups")
    connection.close()
    manifest = create_recovery_set(path, tmp_path / "evidence", tmp_path / "sets", "v8")
    assert manifest["database"]["schema_versions"] == list(range(1, db.SCHEMA_VERSION + 1))
    assert verify_recovery_set(tmp_path / "sets" / manifest["set_name"])["status"] == "verified"
