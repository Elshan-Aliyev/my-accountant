import hashlib
import json
import sqlite3

import pytest

import accounting.backup as backup
import accounting.db as db
from accounting.db import SCHEMA_VERSION, _migration_1, _migration_2, connect, migrate, repair_cross_scope_skips
from accounting.imports import CROSS_SCOPE_MESSAGE, list_batch_records, process_batch

PERSONAL, BUSINESS = "default-personal", "default-business"
CSV = "Date,Description,Account Number,Debit CAD,Credit CAD\n2025-05-01,Synthetic Legacy,TEST-555,10.00,\n"


def sha256_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def legacy_v2_database(path):
    """A database at schema v2, exactly as Sprint 2 builds created it."""
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL "
        "DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')))"
    )
    for version, migration in ((1, _migration_1), (2, _migration_2)):
        migration(connection)
        connection.execute("INSERT INTO schema_migrations(version) VALUES (?)", (version,))
        connection.commit()
    return connection


def add_batch(connection, batch_id, scope, created_at, status="completed"):
    connection.execute(
        "INSERT INTO import_batches(id,scope_id,selected_folder,status,created_at,completed_at) VALUES (?,?,?,?,?,?)",
        (batch_id, scope, f"C:/synthetic/{batch_id}", status, created_at, created_at),
    )


def add_file(connection, file_id, batch_id, document_id, status, path, discovered_at, sha, duplicate_of=None, records=0):
    connection.execute(
        "INSERT INTO import_batch_files(id,batch_id,document_id,duplicate_of,relative_path,original_path,sha256,detected_format,status,record_count,discovered_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (file_id, batch_id, document_id, duplicate_of, path.name, str(path), sha, "csv", status, records, discovered_at),
    )


def legacy_scenario(tmp_path):
    """Old-style data: one statement imported in Personal, then skipped in Business by the global hash check."""
    files = tmp_path / "files"
    files.mkdir()
    personal_path, business_path, business_again_path, personal_again_path = (
        files / "personal-private.csv", files / "business.csv", files / "business-again.csv", files / "personal-again.csv")
    for path in (personal_path, business_path, business_again_path, personal_again_path):
        path.write_text(CSV, encoding="utf-8")
    other_path = files / "business-only.csv"
    other_path.write_text(CSV.replace("TEST-555", "TEST-556"), encoding="utf-8")
    sha_x, sha_y = sha256_file(personal_path), sha256_file(other_path)

    connection = legacy_v2_database(tmp_path / "legacy.sqlite3")
    connection.execute(
        "INSERT INTO source_documents(id,sha256,file_name,original_path,size_bytes,detected_format,first_seen_at) VALUES "
        "('doc-x',?,'personal-private.csv',?,?, 'csv','2026-01-01T00:00:00.000Z'),"
        "('doc-y',?,'business-only.csv',?,?, 'csv','2026-01-05T00:00:00.000Z')",
        (sha_x, str(personal_path), personal_path.stat().st_size, sha_y, str(other_path), other_path.stat().st_size),
    )
    add_batch(connection, "p1", PERSONAL, "2026-01-01T00:00:00.000Z")
    add_file(connection, "pf1", "p1", "doc-x", "parsed", personal_path, "2026-01-01T00:00:00.000Z", sha_x, records=1)
    connection.execute(
        "INSERT INTO import_records(id,batch_file_id,source_locator,extraction_method,transaction_date,description,account_identifier,debit_minor,currency,record_json) "
        "VALUES ('rec-p1','pf1','row:2','csv','2025-05-01','Synthetic Legacy','TEST-555',1000,'CAD','{}')"
    )
    add_batch(connection, "b1", BUSINESS, "2026-01-02T00:00:00.000Z")
    add_file(connection, "bf1", "b1", "doc-x", "duplicate", business_path, "2026-01-02T00:00:00.000Z", sha_x, duplicate_of="pf1")
    add_batch(connection, "b2", BUSINESS, "2026-01-03T00:00:00.000Z")
    add_file(connection, "bf2", "b2", "doc-x", "duplicate", business_again_path, "2026-01-03T00:00:00.000Z", sha_x, duplicate_of="pf1")
    add_batch(connection, "p2", PERSONAL, "2026-01-04T00:00:00.000Z")
    add_file(connection, "pf2", "p2", "doc-x", "duplicate", personal_again_path, "2026-01-04T00:00:00.000Z", sha_x, duplicate_of="pf1")
    add_batch(connection, "b3", BUSINESS, "2026-01-05T00:00:00.000Z")
    add_file(connection, "bfy", "b3", "doc-y", "parsed", other_path, "2026-01-05T00:00:00.000Z", sha_y, records=0)
    connection.commit()
    return connection


def snapshot(connection, table):
    return [tuple(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]


def test_fresh_database_migrates_to_v3_without_backup():
    connection = sqlite3.connect(":memory:")
    migrate(connection)
    assert SCHEMA_VERSION >= 3
    assert [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY version")] == list(range(1, SCHEMA_VERSION + 1))
    columns = [r[1] for r in connection.execute("PRAGMA table_info(source_documents)")]
    assert "scope_id" in columns
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 0  # unchanged from the caller's setting


def test_populated_v2_database_is_backed_up_verified_and_migrated(tmp_path):
    connection = legacy_scenario(tmp_path)
    source = tmp_path / "legacy.sqlite3"
    before_hash = sha256_file(source)
    records_before = snapshot(connection, "import_records")

    migrate(connection, backup_dir=tmp_path / "backups")

    backups = sorted((tmp_path / "backups").glob("*.sqlite3"))
    assert len(backups) == 1 and f"pre-v{SCHEMA_VERSION}" in backups[0].name  # labelled with the target version
    manifest = json.loads(backups[0].with_suffix(".json").read_text(encoding="utf-8"))
    assert manifest["source_sha256"] == before_hash
    assert manifest["backup_sha256"] == sha256_file(backups[0])
    assert manifest["integrity_check"] == "ok" and manifest["foreign_key_violations"] == 0
    assert manifest["schema_versions"] == [1, 2]
    restored = sqlite3.connect(f"file:{backups[0]}?mode=ro", uri=True)
    assert [r[0] for r in restored.execute("SELECT version FROM schema_migrations")] == [1, 2]
    assert restored.execute("SELECT COUNT(*) FROM import_batch_files").fetchone()[0] == 5
    restored.close()

    assert [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY version")] == list(range(1, SCHEMA_VERSION + 1))
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert snapshot(connection, "import_records") == records_before

    docs = {row["id"]: row for row in connection.execute("SELECT * FROM source_documents")}
    assert docs["doc-x"]["scope_id"] == PERSONAL and docs["doc-x"]["file_name"] == "personal-private.csv"
    assert docs["doc-y"]["scope_id"] == BUSINESS
    business_copy = [row for key, row in docs.items() if key not in ("doc-x", "doc-y")]
    assert len(business_copy) == 1
    business_doc = business_copy[0]
    assert business_doc["scope_id"] == BUSINESS and business_doc["sha256"] == docs["doc-x"]["sha256"]
    assert business_doc["file_name"] == "business.csv"
    assert business_doc["original_path"].endswith("business.csv")
    assert business_doc["first_seen_at"] == "2026-01-02T00:00:00.000Z"

    files = {row["id"]: row for row in connection.execute("SELECT * FROM import_batch_files")}
    assert files["pf1"]["status"] == "parsed" and files["pf1"]["document_id"] == "doc-x"
    assert (files["pf2"]["status"], files["pf2"]["document_id"], files["pf2"]["duplicate_of"]) == ("duplicate", "doc-x", "pf1")
    assert files["bf1"]["status"] == "failed"
    assert files["bf1"]["error_code"] == "cross_scope_duplicate"
    assert files["bf1"]["error_message"] == CROSS_SCOPE_MESSAGE
    assert files["bf1"]["document_id"] == business_doc["id"] and files["bf1"]["duplicate_of"] is None
    assert (files["bf2"]["status"], files["bf2"]["document_id"], files["bf2"]["duplicate_of"]) == ("duplicate", business_doc["id"], "bf1")
    assert files["bfy"]["status"] == "parsed" and files["bfy"]["document_id"] == "doc-y"

    batches = dict(connection.execute("SELECT id, status FROM import_batches").fetchall())
    assert batches == {"p1": "completed", "b1": "partial", "b2": "completed", "p2": "completed", "b3": "completed"}
    repair_events = connection.execute("SELECT after_json FROM audit_events WHERE action='repaired_cross_scope_skip'").fetchall()
    assert len(repair_events) == 1
    assert json.loads(repair_events[0][0]) == {"status": "failed", "error_code": "cross_scope_duplicate", "scope_id": BUSINESS}
    assert connection.execute("SELECT entity_id FROM audit_events WHERE action='repaired_cross_scope_skip'").fetchone()[0] == "bf1"
    assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0

    retried = process_batch(connection, "b1")
    assert retried["record_count"] == 1 and retried["files"][0]["status"] == "review"
    items = list_batch_records(connection, BUSINESS, "b1")["items"]
    assert len(items) == 1 and "cross_scope_duplicate" in items[0]["review_reasons"]
    assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0
    connection.close()


def test_legacy_repair_is_idempotent_and_touches_nothing_else(tmp_path):
    connection = legacy_scenario(tmp_path)
    migrate(connection, backup_dir=tmp_path / "backups")
    tables = ("import_batches", "import_batch_files", "source_documents", "import_records", "audit_events")
    before = {table: snapshot(connection, table) for table in tables}
    assert repair_cross_scope_skips(connection) == 0
    connection.commit()
    assert {table: snapshot(connection, table) for table in tables} == before


def test_existing_database_without_backup_location_is_not_migrated(tmp_path):
    connection = legacy_scenario(tmp_path)
    source = tmp_path / "legacy.sqlite3"
    before_hash = sha256_file(source)
    with pytest.raises(RuntimeError, match="backup"):
        migrate(connection)
    assert sha256_file(source) == before_hash
    assert [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2]


def test_backup_verification_failure_prevents_migration(tmp_path, monkeypatch):
    connection = legacy_scenario(tmp_path)
    source = tmp_path / "legacy.sqlite3"
    before_hash = sha256_file(source)

    def failing_verify(*args, **kwargs):
        raise backup.BackupVerificationError("injected verification failure")

    monkeypatch.setattr(backup, "_verify_backup", failing_verify)
    with pytest.raises(backup.BackupVerificationError):
        migrate(connection, backup_dir=tmp_path / "backups")
    assert sha256_file(source) == before_hash
    assert [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2]
    assert "scope_id" not in [r[1] for r in connection.execute("PRAGMA table_info(source_documents)")]
    assert not list((tmp_path / "backups").glob("*.json"))


def test_backup_never_overwrites_an_existing_file(tmp_path, monkeypatch):
    connection = legacy_scenario(tmp_path)
    target = tmp_path / "backups"
    target.mkdir()
    monkeypatch.setattr(backup, "_backup_name", lambda source, label: "fixed.sqlite3")
    (target / "fixed.sqlite3").write_bytes(b"existing verified backup")
    with pytest.raises(FileExistsError):
        migrate(connection, backup_dir=target)
    assert (target / "fixed.sqlite3").read_bytes() == b"existing verified backup"
    assert [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2]


def test_failure_after_rebuild_rolls_back_to_byte_identical_database(tmp_path, monkeypatch):
    connection = legacy_scenario(tmp_path)
    source = tmp_path / "legacy.sqlite3"
    before_hash = sha256_file(source)

    def failing_check(conn):
        assert conn.execute("SELECT COUNT(*) FROM source_documents").fetchone()[0] == 3  # rebuilt and populated
        raise RuntimeError("injected failure before commit")

    monkeypatch.setattr(db, "_verify_document_rebuild", failing_check)
    with pytest.raises(RuntimeError, match="injected failure"):
        migrate(connection, backup_dir=tmp_path / "backups")
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert [r[0] for r in connection.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2]
    assert "scope_id" not in [r[1] for r in connection.execute("PRAGMA table_info(source_documents)")]
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    connection.close()
    assert sha256_file(source) == before_hash


def test_document_without_any_import_reference_stops_migration(tmp_path):
    connection = legacy_scenario(tmp_path)
    connection.execute(
        "INSERT INTO source_documents(id,sha256,file_name,original_path,size_bytes,detected_format) VALUES ('orphan',?,'o.csv','o',1,'csv')",
        ("f" * 64,))
    connection.commit()
    source = tmp_path / "legacy.sqlite3"
    before_hash = sha256_file(source)
    with pytest.raises(RuntimeError, match="no import reference"):
        migrate(connection, backup_dir=tmp_path / "backups")
    connection.close()
    assert sha256_file(source) == before_hash


def test_service_backup_location_is_explicit_and_never_inside_tests_by_accident(tmp_path, monkeypatch):
    from accounting.main import backup_directory

    monkeypatch.setenv("ACCOUNTING_BACKUP_DIR", str(tmp_path / "override"))
    assert backup_directory(tmp_path / "app" / "accounting.sqlite3") == (tmp_path / "override").resolve()
    monkeypatch.delenv("ACCOUNTING_BACKUP_DIR")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert backup_directory(tmp_path / "app" / "accounting.sqlite3") == tmp_path / "local" / "Accounting Intelligence Backups" / "pre-migration"


def test_migrated_database_reopens_and_accepts_scope_owned_imports(tmp_path):
    connection = legacy_scenario(tmp_path)
    migrate(connection, backup_dir=tmp_path / "backups")
    connection.close()
    connection = connect(tmp_path / "legacy.sqlite3")
    migrate(connection, backup_dir=tmp_path / "backups")  # nothing pending: no second backup
    assert len(list((tmp_path / "backups").glob("*.sqlite3"))) == 1
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    connection.close()
