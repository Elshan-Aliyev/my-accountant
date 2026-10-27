import os
import sqlite3

import pytest
from fastapi import HTTPException

from accounting.db import connect, migrate
from accounting.imports import (
    ImportErrorDetail,
    get_scoped_record,
    list_batch_documents,
    list_batch_records,
    list_overlap_candidates,
    process_batch,
    recover_interrupted_batches,
    scan_folder,
)
from accounting.main import database_path, require_local_token
from accounting.runtime import acquire_instance_lock


def test_database_path_uses_app_data_not_current_directory(tmp_path, monkeypatch):
    data_dir = tmp_path / "AppData" / "Accounting"
    monkeypatch.delenv("ACCOUNTING_DB_PATH", raising=False)
    monkeypatch.setenv("ACCOUNTING_APP_DATA_DIR", str(data_dir))
    assert database_path() == data_dir / "accounting.sqlite3"
    assert data_dir.is_dir()


def test_api_requires_runtime_bearer_token(monkeypatch):
    monkeypatch.setenv("ACCOUNTING_API_TOKEN", "test-token")
    require_local_token("Bearer test-token")
    with pytest.raises(HTTPException) as wrong:
        require_local_token("Bearer wrong")
    assert wrong.value.status_code == 401
    with pytest.raises(HTTPException) as missing:
        require_local_token(None)
    assert missing.value.status_code == 401


def test_exclusive_backend_lock_prevents_second_worker(tmp_path):
    path = tmp_path / "backend.lock"
    first = acquire_instance_lock(path)
    try:
        with pytest.raises(RuntimeError, match="already owns"):
            acquire_instance_lock(path)
    finally:
        first.close()
    second = acquire_instance_lock(path)
    second.close()


def test_records_documents_filters_pagination_and_scope_are_inspectable(tmp_path):
    folder = tmp_path / "input"
    folder.mkdir()
    (folder / "statement.csv").write_text(
        "Date,Description,Account Number,Amount CAD\n"
        "2025-01-02,Coffee,1234,-1.25\n"
        "03/04/2025,Uncertain date,1234,-2.00\n",
        encoding="utf-8",
    )
    connection = connect(tmp_path / "audit.sqlite3")
    migrate(connection)
    batch = scan_folder(connection, str(folder), "default-personal")
    process_batch(connection, batch["id"])

    first_page = list_batch_records(connection, "default-personal", batch["id"], page=1, page_size=1)
    second_page = list_batch_records(connection, "default-personal", batch["id"], page=2, page_size=1)
    reviewed = list_batch_records(connection, "default-personal", batch["id"], review_status="needs_review")
    ambiguous = list_batch_records(connection, "default-personal", batch["id"], review_reason="ambiguous_date")
    assert first_page["total"] == 2 and len(first_page["items"]) == 1
    assert second_page["items"][0]["id"] != first_page["items"][0]["id"]
    assert len(reviewed["items"]) == 1 and reviewed["items"][0]["needs_review"]
    assert len(ambiguous["items"]) == 1
    item = first_page["items"][0]
    assert item["file_name"] == "statement.csv"
    assert len(item["sha256"]) == 64
    assert item["source_locator"].startswith("row:")
    assert item["extracted_text"]
    assert item["source_status"] == "available"
    assert list_batch_documents(connection, "default-personal", batch["id"])[0]["document_id"]
    assert get_scoped_record(connection, "default-personal", item["id"])["id"] == item["id"]
    with pytest.raises(ImportErrorDetail, match="not found"):
        get_scoped_record(connection, "default-business", item["id"])
    with pytest.raises(ImportErrorDetail, match="not found"):
        list_batch_records(connection, "default-business", batch["id"])
    with pytest.raises(ImportErrorDetail, match="not found"):
        get_scoped_record(connection, "default-personal", str(folder / "statement.csv"))
    connection.close()


def test_overlap_candidate_endpoint_data_is_scope_constrained(tmp_path):
    folders = [tmp_path / "one", tmp_path / "two"]
    for index, folder in enumerate(folders):
        folder.mkdir()
        (folder / "statement.csv").write_text(
            "Date,Description,Account Number,Amount CAD,Note\n"
            f"2025-01-02,Coffee,1234,-1.25,copy-{index}\n",
            encoding="utf-8",
        )
    connection = connect(tmp_path / "overlap.sqlite3")
    migrate(connection)
    batches = []
    for folder in folders:
        batch = scan_folder(connection, str(folder), "default-personal")
        batches.append(batch)
        process_batch(connection, batch["id"])
    candidates = list_overlap_candidates(connection, "default-personal", batches[1]["id"])
    assert len(candidates) == 1
    assert candidates[0]["record_file_name"] == candidates[0]["other_file_name"] == "statement.csv"
    assert candidates[0]["match_reason"] == "same_scope_account_date_description_amount"
    with pytest.raises(ImportErrorDetail, match="not found"):
        list_overlap_candidates(connection, "default-business", batches[1]["id"])
    connection.close()


def test_recovery_preserves_completed_file_and_is_idempotent(tmp_path, monkeypatch):
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    first = input_dir / "a.csv"
    second = input_dir / "b.csv"
    first.write_text("Date,Description,Account Number,Amount CAD\n2025-01-02,First,1234,-1.00\n", encoding="utf-8")
    second.write_text("Date,Description,Account Number,Amount CAD\n2025-01-03,Second,1234,-2.00\n", encoding="utf-8")
    db_path = tmp_path / "recover.sqlite3"
    connection = connect(db_path)
    migrate(connection)
    batch = scan_folder(connection, str(input_dir), "default-personal")
    import accounting.imports as importer
    real_parser = importer._parse_document

    def crash_on_second(file_format, data):
        if b"Second" in data:
            raise SystemExit("simulated process termination during parse")
        return real_parser(file_format, data)

    monkeypatch.setattr(importer, "_parse_document", crash_on_second)
    with pytest.raises(SystemExit):
        process_batch(connection, batch["id"])
    connection.close()  # simulates OS closing SQLite handles after process termination

    connection = connect(db_path)
    recovered = recover_interrupted_batches(connection)
    assert recovered == {"recovered_batch_count": 1, "recovered_file_count": 1}
    assert recover_interrupted_batches(connection) == {"recovered_batch_count": 0, "recovered_file_count": 0}
    statuses = {row["relative_path"]: row["status"] for row in connection.execute(
        "SELECT relative_path,status FROM import_batch_files WHERE batch_id=?", (batch["id"],)
    )}
    assert statuses == {"a.csv": "parsed", "b.csv": "failed"}
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 1
    monkeypatch.setattr(importer, "_parse_document", real_parser)
    retried = process_batch(connection, batch["id"])
    assert retried["record_count"] == 2
    retried_file = next(item for item in retried["files"] if item["relative_path"] == "b.csv")
    assert retried_file["status"] == "parsed"
    assert retried_file["error_code"] is None and retried_file["error_message"] is None
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 2
    assert connection.execute("SELECT COUNT(*) FROM audit_events WHERE action='recovered_interrupted_import'").fetchone()[0] == 1
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    connection.close()


def test_recovery_rolls_back_uncommitted_rows_before_retry(tmp_path):
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    source = input_dir / "statement.csv"
    source.write_text("Date,Description,Account Number,Amount CAD\n2025-01-02,First,1234,-1.00\n", encoding="utf-8")
    db_path = tmp_path / "crash-after-insert.sqlite3"

    class CrashAfterInsertConnection(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            if sql.startswith("UPDATE import_batch_files SET status=?,record_count=?"):
                raise SystemExit("simulated termination after row insert")
            return super().execute(sql, parameters)

    connection = sqlite3.connect(db_path, factory=CrashAfterInsertConnection)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    migrate(connection)
    batch = scan_folder(connection, str(input_dir), "default-personal")
    with pytest.raises(SystemExit):
        process_batch(connection, batch["id"])
    connection.close()

    connection = connect(db_path)
    recover_interrupted_batches(connection)
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 0
    retried = process_batch(connection, batch["id"])
    assert retried["record_count"] == 1
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 1
    connection.close()


def test_recovery_after_file_commit_before_batch_summary(tmp_path):
    input_dir = tmp_path / "input-final-summary"
    input_dir.mkdir()
    source = input_dir / "statement.csv"
    source.write_text(
        "Date,Description,Account Number,Amount CAD\n2025-01-02,Committed,1234,-3.00\n",
        encoding="utf-8",
    )
    db_path = tmp_path / "crash-before-summary.sqlite3"

    class CrashBeforeSummaryConnection(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            if sql.startswith("UPDATE import_batches SET status=?,completed_at="):
                raise SystemExit("simulated termination before batch summary")
            return super().execute(sql, parameters)

    connection = sqlite3.connect(db_path, factory=CrashBeforeSummaryConnection)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    migrate(connection)
    batch = scan_folder(connection, str(input_dir), "default-personal")
    with pytest.raises(SystemExit):
        process_batch(connection, batch["id"])
    connection.close()

    connection = connect(db_path)
    assert recover_interrupted_batches(connection) == {
        "recovered_batch_count": 1,
        "recovered_file_count": 0,
    }
    assert recover_interrupted_batches(connection) == {
        "recovered_batch_count": 0,
        "recovered_file_count": 0,
    }
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 1
    assert connection.execute("SELECT status FROM import_batch_files WHERE batch_id=?", (batch["id"],)).fetchone()[0] == "parsed"
    retried = process_batch(connection, batch["id"])
    assert retried["status"] == "completed"
    assert retried["record_count"] == 1
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 1
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    connection.close()
