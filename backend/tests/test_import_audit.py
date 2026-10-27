import json
import sqlite3

import pytest

from accounting.db import connect, migrate
from accounting.imports import ImportErrorDetail, process_batch, recover_interrupted_batches, scan_folder

PERSONAL, BUSINESS = "default-personal", "default-business"
STATEMENT = (
    "Date,Description,Account Number,Debit CAD,Credit CAD\n"
    "2025-08-01,Synthetic Audit Rent,TEST-AUD,500.00,\n"
    "2025-08-02,Synthetic Audit Refund,TEST-AUD,,7.25\n"
)


def database(tmp_path=None):
    connection = connect(tmp_path / "audit.sqlite3") if tmp_path else sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    return connection


def folder_with(tmp_path, name, files):
    folder = tmp_path / name
    folder.mkdir()
    for file_name, content in files.items():
        (folder / file_name).write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
    return folder


def events(connection, action=None):
    sql = "SELECT actor, action, entity_type, entity_id, before_json, after_json FROM audit_events"
    rows = connection.execute(sql + (" WHERE action=?" if action else "") + " ORDER BY occurred_at, rowid", ((action,) if action else ())).fetchall()
    return [{"actor": r[0], "action": r[1], "entity_type": r[2], "entity_id": r[3],
             "before": json.loads(r[4]) if r[4] else None, "after": json.loads(r[5]) if r[5] else None} for r in rows]


def file_id(connection, batch_id, name):
    return connection.execute("SELECT id FROM import_batch_files WHERE batch_id=? AND relative_path=?", (batch_id, name)).fetchone()[0]


def test_scan_records_one_scoped_summary_and_duplicate_events(tmp_path):
    connection = database()
    folder = folder_with(tmp_path, "private-folder-name", {
        "a-statement.csv": STATEMENT, "b-copy.csv": STATEMENT, "c-notes.txt": "x", "d-tool.exe": b"MZ\x90\x00",
    })
    batch = scan_folder(connection, str(folder), PERSONAL)
    scanned = events(connection, "import_scanned")
    assert len(scanned) == 1
    event = scanned[0]
    assert (event["actor"], event["entity_type"], event["entity_id"]) == ("user", "import_batch", batch["id"])
    assert event["after"] == {
        "scope_id": PERSONAL, "outcome": "success", "file_count": 4,
        "status_counts": {"discovered": 1, "duplicate": 1, "rejected": 2},
        "issue_codes": {"executable_rejected": 1, "unsupported_extension": 1},
    }
    duplicates = events(connection, "import_file_duplicate")
    assert len(duplicates) == 1
    assert duplicates[0]["entity_id"] == file_id(connection, batch["id"], "b-copy.csv")
    assert duplicates[0]["after"] == {"scope_id": PERSONAL, "batch_id": batch["id"], "outcome": "duplicate",
                                      "duplicate_of": file_id(connection, batch["id"], "a-statement.csv")}


def test_processing_records_file_and_batch_outcomes(tmp_path):
    connection = database()
    batch = scan_folder(connection, str(folder_with(tmp_path, "f", {"statement.csv": STATEMENT, "odd.csv": "Date,Description,Debit CAD\nnot-a-date,Synthetic Odd,1.00\n"})), PERSONAL)
    result = process_batch(connection, batch["id"])
    file_events = {e["entity_id"]: e["after"] for e in events(connection, "import_file_processed")}
    assert file_events[file_id(connection, batch["id"], "statement.csv")] == {
        "scope_id": PERSONAL, "batch_id": batch["id"], "attempt": "initial", "outcome": "parsed", "record_count": 2,
        "review_reason_codes": [], "evidence": "written"}
    assert file_events[file_id(connection, batch["id"], "odd.csv")]["outcome"] == "review"
    assert file_events[file_id(connection, batch["id"], "odd.csv")]["review_reason_codes"] == ["unrecognized_date"]
    batch_events = events(connection, "import_batch_processed")
    assert len(batch_events) == 1 and batch_events[0]["entity_id"] == batch["id"]
    assert batch_events[0]["after"] == {"scope_id": PERSONAL, "attempt": "initial", "outcome": result["status"],
                                        "files_processed": 2, "record_count": 3}


def test_genuine_parse_failure_is_labelled_parse_failed(tmp_path, monkeypatch):
    import accounting.imports as importer

    connection = database()
    batch = scan_folder(connection, str(folder_with(tmp_path, "f", {"statement.csv": STATEMENT})), PERSONAL)
    monkeypatch.setattr(importer, "_parse_document", lambda fmt, data: (_ for _ in ()).throw(ValueError("C:/secret/path detail")))
    result = process_batch(connection, batch["id"])
    file_events = events(connection, "import_file_processed")
    assert [e["after"]["outcome"] for e in file_events] == ["failed"]
    assert file_events[0]["after"]["reason_code"] == "parse_failed"
    assert file_events[0]["after"]["record_count"] == 0
    assert result["files"][0]["error_code"] == "parse_failed"
    assert "secret" not in json.dumps([events(connection), result])
    assert events(connection, "import_batch_processed")[0]["after"]["outcome"] == "partial"


def test_staging_write_failure_is_a_state_failure_not_a_parse_failure(tmp_path):
    connection = database()
    batch = scan_folder(connection, str(folder_with(tmp_path, "f", {"statement.csv": STATEMENT})), PERSONAL)
    connection.execute("CREATE TRIGGER injected BEFORE INSERT ON import_records BEGIN SELECT RAISE(ABORT,'injected'); END")
    connection.commit()
    result = process_batch(connection, batch["id"])
    file_events = events(connection, "import_file_processed")
    assert [(e["after"]["outcome"], e["after"]["reason_code"]) for e in file_events] == [("failed", "state_write_failed")]
    assert result["files"][0]["status"] == "failed" and result["files"][0]["error_code"] == "state_write_failed"
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 0
    assert "injected" not in json.dumps([events(connection), result])


BLOCK_SUCCESS_EVENTS = (
    "CREATE TRIGGER block_success BEFORE INSERT ON audit_events "
    "WHEN NEW.action='import_file_processed' AND json_extract(NEW.after_json,'$.outcome') <> 'failed' "
    "BEGIN SELECT RAISE(ABORT,'audit store unavailable'); END"
)


def test_success_audit_failure_rolls_back_staging_and_is_labelled_audit_write_failed(tmp_path):
    connection = database()
    batch = scan_folder(connection, str(folder_with(tmp_path, "f", {"statement.csv": STATEMENT})), PERSONAL)
    connection.execute(BLOCK_SUCCESS_EVENTS)
    connection.commit()
    result = process_batch(connection, batch["id"])
    file = result["files"][0]
    assert (file["status"], file["error_code"]) == ("failed", "audit_write_failed")
    assert file["error_message"] == "The import could not be recorded in the audit log; retry is available."
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 0  # no success state survives
    outcomes = [(e["after"]["outcome"], e["after"].get("reason_code")) for e in events(connection, "import_file_processed")]
    assert outcomes == [("failed", "audit_write_failed")]
    assert "audit store unavailable" not in json.dumps([events(connection), result])

    connection.execute("DROP TRIGGER block_success")
    connection.commit()
    retried = process_batch(connection, batch["id"])
    assert retried["files"][0]["status"] == "parsed" and retried["files"][0]["error_code"] is None
    outcomes = [(e["after"]["attempt"], e["after"]["outcome"]) for e in events(connection, "import_file_processed")]
    assert outcomes == [("initial", "failed"), ("retry", "parsed")]
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 2


def test_unrecordable_failure_leaves_file_processing_for_recovery(tmp_path):
    connection = database(tmp_path)
    batch = scan_folder(connection, str(folder_with(tmp_path, "f", {"statement.csv": STATEMENT})), PERSONAL)
    connection.execute("CREATE TRIGGER block_all BEFORE INSERT ON audit_events WHEN NEW.action='import_file_processed' "
                       "BEGIN SELECT RAISE(ABORT,'audit store unavailable'); END")
    connection.commit()
    with pytest.raises(sqlite3.IntegrityError):
        process_batch(connection, batch["id"])
    # Neither a success nor a failure could be recorded, so no outcome was committed for the file.
    assert connection.execute("SELECT status FROM import_batch_files WHERE batch_id=?", (batch["id"],)).fetchone()[0] == "processing"
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 0
    assert events(connection, "import_file_processed") == []
    connection.execute("DROP TRIGGER block_all")
    connection.commit()
    connection.close()

    connection = database(tmp_path)
    assert recover_interrupted_batches(connection)["recovered_file_count"] == 1
    retried = process_batch(connection, batch["id"])
    assert retried["files"][0]["status"] == "parsed"
    assert [(e["after"]["attempt"], e["after"]["outcome"]) for e in events(connection, "import_file_processed")] == [("retry", "parsed")]
    connection.close()


def test_retries_are_labelled_and_no_op_requests_write_nothing(tmp_path):
    connection = database()
    batch = scan_folder(connection, str(folder_with(tmp_path, "f", {"statement.csv": STATEMENT})), PERSONAL)
    connection.execute("CREATE TRIGGER injected BEFORE INSERT ON import_records BEGIN SELECT RAISE(ABORT,'injected'); END")
    connection.commit()
    process_batch(connection, batch["id"])
    connection.execute("DROP TRIGGER injected")
    connection.commit()
    retried = process_batch(connection, batch["id"])
    assert retried["status"] == "completed"
    outcomes = [(e["after"]["attempt"], e["after"]["outcome"]) for e in events(connection, "import_file_processed")]
    assert outcomes == [("initial", "failed"), ("retry", "parsed")]
    assert [(e["after"]["attempt"], e["after"]["outcome"]) for e in events(connection, "import_batch_processed")] == [("initial", "partial"), ("retry", "completed")]
    count = len(events(connection))
    with pytest.raises(ImportErrorDetail):
        process_batch(connection, batch["id"])  # completed batch: rejected, no state change
    assert len(events(connection)) == count


def test_partial_batch_with_nothing_to_retry_writes_no_events(tmp_path):
    connection = database()
    batch = scan_folder(connection, str(folder_with(tmp_path, "f", {"odd.csv": "Date,Description,Debit CAD\nnot-a-date,Synthetic Odd,1.00\n"})), PERSONAL)
    assert process_batch(connection, batch["id"])["status"] == "partial"
    count = len(events(connection))
    assert process_batch(connection, batch["id"])["status"] == "partial"
    assert len(events(connection)) == count


def test_cross_scope_review_is_recorded_without_other_scope_details(tmp_path):
    connection = database()
    personal = process_batch(connection, scan_folder(connection, str(folder_with(tmp_path, "personal-secret", {"personal-secret.csv": STATEMENT})), PERSONAL)["id"])
    business = process_batch(connection, scan_folder(connection, str(folder_with(tmp_path, "biz", {"biz.csv": STATEMENT})), BUSINESS)["id"])
    business_file = file_id(connection, business["id"], "biz.csv")
    event = next(e for e in events(connection, "import_file_processed") if e["entity_id"] == business_file)
    assert event["after"]["outcome"] == "review" and event["after"]["reason_code"] == "cross_scope_duplicate"
    assert "cross_scope_duplicate" in event["after"]["review_reason_codes"]
    personal_ids = {personal["id"], file_id(connection, personal["id"], "personal-secret.csv")}
    personal_ids.update(r[0] for r in connection.execute("SELECT id FROM source_documents WHERE scope_id=?", (PERSONAL,)))
    business_events = [e for e in events(connection) if e["after"] and e["after"].get("scope_id") == BUSINESS]
    assert business_events and all(e["after"]["scope_id"] == BUSINESS for e in business_events)
    serialized = json.dumps(business_events)
    assert [value for value in personal_ids if value in serialized] == []


def test_audit_events_contain_no_paths_contents_or_account_data(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCOUNTING_API_TOKEN", "do-not-log-this-token")
    connection = database()
    folder = folder_with(tmp_path, "private-folder-name", {"private-file-name.csv": STATEMENT})
    process_batch(connection, scan_folder(connection, str(folder), PERSONAL)["id"])
    with pytest.raises(FileNotFoundError):
        scan_folder(connection, str(tmp_path / "missing-private-folder"), PERSONAL)
    text = json.dumps(events(connection))
    for forbidden in (str(folder), str(tmp_path), "private-folder-name", "private-file-name", "missing-private-folder",
                      "Synthetic Audit", "TEST-AUD", "500.00", "do-not-log-this-token"):
        assert forbidden not in text, forbidden
    failed = events(connection, "import_scan_failed")
    assert len(failed) == 1
    assert failed[0]["entity_type"] == "accounting_scope" and failed[0]["entity_id"] == PERSONAL
    assert failed[0]["after"] == {"scope_id": PERSONAL, "outcome": "failed", "reason_code": "folder_not_found"}


def test_unknown_scope_writes_no_event(tmp_path):
    connection = database()
    with pytest.raises(ImportErrorDetail):
        scan_folder(connection, str(folder_with(tmp_path, "f", {"statement.csv": STATEMENT})), "no-such-scope")
    assert events(connection) == []
    assert connection.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0] == 0


def test_audit_write_failure_never_leaves_a_silent_success(tmp_path):
    connection = database()
    connection.execute("CREATE TRIGGER block_scan_audit BEFORE INSERT ON audit_events WHEN NEW.action='import_scanned' BEGIN SELECT RAISE(ABORT,'audit unavailable'); END")
    connection.commit()
    with pytest.raises(sqlite3.IntegrityError):
        scan_folder(connection, str(folder_with(tmp_path, "f", {"statement.csv": STATEMENT})), PERSONAL)
    assert connection.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM source_documents").fetchone()[0] == 0

    connection.execute("DROP TRIGGER block_scan_audit")
    connection.execute("CREATE TRIGGER block_batch_audit BEFORE INSERT ON audit_events WHEN NEW.action='import_batch_processed' BEGIN SELECT RAISE(ABORT,'audit unavailable'); END")
    connection.commit()
    batch = scan_folder(connection, str(folder_with(tmp_path, "g", {"statement.csv": STATEMENT})), PERSONAL)
    with pytest.raises(sqlite3.IntegrityError):
        process_batch(connection, batch["id"])
    assert connection.execute("SELECT status FROM import_batches WHERE id=?", (batch["id"],)).fetchone()[0] == "processing"
    assert events(connection, "import_batch_processed") == []


def test_recovery_event_is_scoped(tmp_path, monkeypatch):
    import accounting.imports as importer

    connection = database(tmp_path)
    batch = scan_folder(connection, str(folder_with(tmp_path, "f", {"statement.csv": STATEMENT})), BUSINESS)
    monkeypatch.setattr(importer, "_parse_document", lambda fmt, data: (_ for _ in ()).throw(SystemExit("simulated")))
    with pytest.raises(SystemExit):
        process_batch(connection, batch["id"])
    connection.close()
    connection = database(tmp_path)
    recover_interrupted_batches(connection)
    recovered = events(connection, "recovered_interrupted_import")
    assert len(recovered) == 1
    assert recovered[0]["entity_id"] == batch["id"]
    assert recovered[0]["after"] == {"scope_id": BUSINESS, "outcome": "failed", "status": "partial", "recovered_file_count": 1}
    connection.close()
