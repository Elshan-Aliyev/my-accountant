import hashlib
import sqlite3

import pytest

import accounting.db as db
from accounting.db import connect, migrate
from accounting.recovery import create_recovery_set, verify_recovery_set

PERSONAL, BUSINESS = "default-personal", "default-business"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def v6_database(tmp_path, monkeypatch):
    real = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", 6)
    path = tmp_path / "v6.sqlite3"
    connection = connect(path)
    migrate(connection)
    connection.executescript(
        "INSERT INTO import_batches(id,scope_id,selected_folder,status) VALUES ('b','default-personal','x','completed');"
        f"INSERT INTO source_documents(id,scope_id,sha256,file_name,original_path,size_bytes,detected_format) VALUES ('d','default-personal','{'a' * 64}','s.csv','x',1,'csv');"
        f"INSERT INTO import_batch_files(id,batch_id,document_id,relative_path,original_path,sha256,status) VALUES ('f','b','d','s.csv','x','{'a' * 64}','parsed');"
        "INSERT INTO import_records(id,batch_file_id,source_locator,extraction_method,description,record_json) VALUES ('r','f','row:2','csv','Synthetic Coffee','{}');"
        "INSERT INTO import_record_reviews(record_id,scope_id) VALUES ('r','default-personal');")
    connection.commit()
    monkeypatch.setattr(db, "SCHEMA_VERSION", real)
    return connection, path


def versions(connection):
    return [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY version")]


def test_fresh_database_reaches_version_7_with_categorization_schema():
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    assert db.SCHEMA_VERSION >= 7 and versions(connection) == list(range(1, db.SCHEMA_VERSION + 1))
    assert "name_key" in {r[1] for r in connection.execute("PRAGMA table_info(expense_categories)")}
    assert "category_id" in {r[1] for r in connection.execute("PRAGMA table_info(import_record_reviews)")}
    assert {"id", "scope_id", "match_key", "category_id", "is_active"} <= {r[1] for r in connection.execute("PRAGMA table_info(vendor_rules)")}


def test_populated_version_6_database_migrates_without_changing_data(tmp_path, monkeypatch):
    connection, _ = v6_database(tmp_path, monkeypatch)
    tables = ("import_records", "import_record_reviews", "transactions", "audit_events", "bank_accounts")
    columns = {t: [d[0] for d in connection.execute(f"SELECT * FROM {t} LIMIT 0").description] for t in tables}
    before = {t: [tuple(r) for r in connection.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables}
    migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == list(range(1, db.SCHEMA_VERSION + 1))
    assert len(list((tmp_path / "backups").glob(f"*pre-v{db.SCHEMA_VERSION}*.json"))) == 1
    assert {t: [tuple(r[c] for c in columns[t]) for r in connection.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables} == before
    assert [tuple(r) for r in connection.execute("SELECT category_id FROM import_record_reviews")] == [(None,)]
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_failure_before_commit_leaves_database_byte_identical(tmp_path, monkeypatch):
    connection, path = v6_database(tmp_path, monkeypatch)
    before = sha(path)
    monkeypatch.setattr(db, "_verify_categorization_schema", lambda conn: (_ for _ in ()).throw(RuntimeError("injected")))
    with pytest.raises(RuntimeError, match="injected"):
        migrate(connection, backup_dir=tmp_path / "backups")
    assert versions(connection) == [1, 2, 3, 4, 5, 6]
    assert connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='vendor_rules'").fetchone()[0] == 0
    connection.close()
    assert sha(path) == before


def test_database_guards_categories_rules_and_review_scope(tmp_path, monkeypatch):
    connection, _ = v6_database(tmp_path, monkeypatch)
    migrate(connection, backup_dir=tmp_path / "backups")
    add = "INSERT INTO expense_categories(id,scope_id,name,name_key) VALUES (?,?,?,?)"
    connection.execute(add, ("c-p", PERSONAL, "Meals", "meals"))
    connection.execute(add, ("c-b", BUSINESS, "Meals", "meals"))  # the same name in another scope is fine
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(add, ("c-p2", PERSONAL, "MEALS", "meals"))  # case-insensitive uniqueness per scope
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("DELETE FROM expense_categories WHERE id='c-p'")
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE expense_categories SET scope_id=? WHERE id='c-p'", (BUSINESS,))
    with pytest.raises(sqlite3.IntegrityError, match="scope"):  # a Personal row cannot use a Business category
        connection.execute("UPDATE import_record_reviews SET category_id='c-b' WHERE record_id='r'")
    connection.execute("UPDATE import_record_reviews SET category_id='c-p' WHERE record_id='r'")
    rule = "INSERT INTO vendor_rules(id,scope_id,match_key,category_id) VALUES (?,?,?,?)"
    with pytest.raises(sqlite3.IntegrityError):  # composite FK: rule and category share a scope
        connection.execute(rule, ("v-x", PERSONAL, "synthetic coffee", "c-b"))
    connection.execute(rule, ("v-1", PERSONAL, "synthetic coffee", "c-p"))
    with pytest.raises(sqlite3.IntegrityError):  # one active rule per description
        connection.execute(rule, ("v-2", PERSONAL, "synthetic coffee", "c-p"))
    for statement in ("DELETE FROM vendor_rules", "UPDATE vendor_rules SET match_key='other'", f"UPDATE vendor_rules SET scope_id='{BUSINESS}'"):
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(statement)
    connection.execute("UPDATE vendor_rules SET is_active=0 WHERE id='v-1'")
    connection.execute(rule, ("v-2", PERSONAL, "synthetic coffee", "c-p"))  # a replacement after deactivation


def test_recovery_sets_work_on_the_version_7_schema(tmp_path, monkeypatch):
    connection, path = v6_database(tmp_path, monkeypatch)
    migrate(connection, backup_dir=tmp_path / "backups")
    connection.close()
    manifest = create_recovery_set(path, tmp_path / "evidence", tmp_path / "sets", "v7")
    assert manifest["database"]["schema_versions"] == list(range(1, db.SCHEMA_VERSION + 1))
    assert verify_recovery_set(tmp_path / "sets" / manifest["set_name"])["status"] == "verified"
