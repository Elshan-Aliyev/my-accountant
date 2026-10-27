import json
import logging
import sqlite3
import time

import pytest

from accounting.db import migrate
from accounting.imports import (
    CROSS_SCOPE_MESSAGE,
    get_scoped_record,
    list_batch_documents,
    list_batch_records,
    list_overlap_candidates,
    process_batch,
    recover_interrupted_batches,
    scan_folder,
)

PERSONAL, BUSINESS = "default-personal", "default-business"
STATEMENT = (
    "Date,Description,Account Number,Debit CAD,Credit CAD\n"
    "2025-04-01,Synthetic Rent,TEST-777,800.00,\n"
    "2025-04-02,Synthetic Refund,TEST-777,,12.50\n"
)


def database() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    return connection


def write_statement(folder, name, content=STATEMENT):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(content, encoding="utf-8")
    return folder


def import_folder(connection, folder, scope):
    return process_batch(connection, scan_folder(connection, str(folder), scope)["id"])


def staged_reasons(connection, scope, batch_id):
    items = list_batch_records(connection, scope, batch_id, page_size=200)["items"]
    return [set(item["review_reasons"]) for item in items]


def count(connection, sql, *params):
    return connection.execute(sql, params).fetchone()[0]


@pytest.mark.parametrize("first,second", [(PERSONAL, BUSINESS), (BUSINESS, PERSONAL)])
def test_same_statement_is_staged_independently_in_the_other_scope(tmp_path, first, second):
    connection = database()
    original = import_folder(connection, write_statement(tmp_path / "first", "statement.csv"), first)
    assert original["status"] == "completed" and original["record_count"] == 2

    other = import_folder(connection, write_statement(tmp_path / "second", "statement.csv"), second)
    assert other["record_count"] == 2
    assert other["status"] == "partial"
    file = other["files"][0]
    assert file["status"] == "review"
    assert file["error_code"] == "cross_scope_duplicate"
    assert file["error_message"] == CROSS_SCOPE_MESSAGE
    assert all("cross_scope_duplicate" in reasons for reasons in staged_reasons(connection, second, other["id"]))
    assert not any("cross_scope_duplicate" in reasons for reasons in staged_reasons(connection, first, original["id"]))

    documents = connection.execute("SELECT id, scope_id FROM source_documents ORDER BY scope_id").fetchall()
    assert {row["scope_id"] for row in documents} == {PERSONAL, BUSINESS}
    first_doc = list_batch_documents(connection, first, original["id"])[0]["document_id"]
    second_doc = list_batch_documents(connection, second, other["id"])[0]["document_id"]
    assert first_doc != second_doc
    assert count(connection, "SELECT COUNT(*) FROM transactions") == 0


def test_same_scope_reimport_remains_a_duplicate_without_new_rows(tmp_path):
    connection = database()
    import_folder(connection, write_statement(tmp_path / "a", "statement.csv"), PERSONAL)
    again = import_folder(connection, write_statement(tmp_path / "b", "copy.csv"), PERSONAL)
    assert again["files"][0]["status"] == "duplicate"
    assert again["record_count"] == 0
    assert count(connection, "SELECT COUNT(*) FROM import_records") == 2
    assert count(connection, "SELECT COUNT(*) FROM source_documents") == 1
    assert count(connection, "SELECT COUNT(*) FROM transactions") == 0


def test_import_order_and_repeats_are_deterministic_per_scope(tmp_path):
    connection = database()
    sequence = [PERSONAL, PERSONAL, BUSINESS, BUSINESS, PERSONAL, BUSINESS]
    statuses = []
    for index, scope in enumerate(sequence):
        result = import_folder(connection, write_statement(tmp_path / f"run{index}", "statement.csv"), scope)
        statuses.append(result["files"][0]["status"])
    assert statuses == ["parsed", "duplicate", "review", "duplicate", "duplicate", "duplicate"]
    per_scope = dict(connection.execute(
        "SELECT b.scope_id, COUNT(*) FROM import_records r JOIN import_batch_files f ON f.id=r.batch_file_id "
        "JOIN import_batches b ON b.id=f.batch_id GROUP BY b.scope_id").fetchall())
    assert per_scope == {PERSONAL: 2, BUSINESS: 2}
    assert dict(connection.execute("SELECT scope_id, COUNT(*) FROM source_documents GROUP BY scope_id").fetchall()) == {PERSONAL: 1, BUSINESS: 1}
    assert count(connection, "SELECT COUNT(*) FROM transactions") == 0


def test_cross_scope_import_discloses_nothing_from_the_other_scope(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    connection = database()
    private_folder = write_statement(tmp_path / "personal-private-folder", "personal-private-name.csv")
    personal = import_folder(connection, private_folder, PERSONAL)
    time.sleep(0.02)  # keep millisecond timestamps distinct between scopes
    business_folder = write_statement(tmp_path / "business", "business-statement.csv")
    scanned = scan_folder(connection, str(business_folder), BUSINESS)
    business = process_batch(connection, scanned["id"])

    personal_values = {personal["id"], personal["created_at"], str(private_folder), "personal-private-name.csv", "personal-private-folder"}
    for row in connection.execute(
        "SELECT f.id, f.discovered_at, f.document_id, d.first_seen_at FROM import_batch_files f "
        "JOIN source_documents d ON d.id=f.document_id WHERE f.batch_id=?", (personal["id"],)):
        personal_values.update(value for value in row if value)
    for row in connection.execute("SELECT id FROM import_records r WHERE r.batch_file_id IN (SELECT id FROM import_batch_files WHERE batch_id=?)", (personal["id"],)):
        personal_values.add(row["id"])

    records = list_batch_records(connection, BUSINESS, business["id"], page_size=200)
    exposed = [
        scanned, business, list_batch_documents(connection, BUSINESS, business["id"]), records,
        list_overlap_candidates(connection, BUSINESS, business["id"]),
        [get_scoped_record(connection, BUSINESS, item["id"]) for item in records["items"]],
        [dict(row) for row in connection.execute("SELECT * FROM import_batch_files WHERE batch_id=?", (business["id"],))],
        [dict(row) for row in connection.execute("SELECT * FROM source_documents WHERE scope_id=?", (BUSINESS,))],
    ]
    serialized = json.dumps(exposed, default=str)
    leaked = sorted(value for value in personal_values if value in serialized)
    assert leaked == []
    assert all(value not in caplog.text for value in personal_values)
    assert connection.execute("SELECT duplicate_of FROM import_batch_files WHERE batch_id=?", (business["id"],)).fetchone()[0] is None


def test_database_rejects_cross_scope_document_and_duplicate_links(tmp_path):
    connection = database()
    personal = import_folder(connection, write_statement(tmp_path / "p", "statement.csv"), PERSONAL)
    business = import_folder(connection, write_statement(tmp_path / "b", "other.csv", STATEMENT.replace("TEST-777", "TEST-888")), BUSINESS)
    personal_file = connection.execute("SELECT id, document_id, sha256 FROM import_batch_files WHERE batch_id=?", (personal["id"],)).fetchone()
    business_file = connection.execute("SELECT id, document_id FROM import_batch_files WHERE batch_id=?", (business["id"],)).fetchone()

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO import_batch_files(id,batch_id,document_id,relative_path,original_path,status) VALUES ('x1',?,?,'x.csv','x','discovered')",
            (business["id"], personal_file["document_id"]))
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO import_batch_files(id,batch_id,document_id,duplicate_of,relative_path,original_path,status) VALUES ('x2',?,?,?,'y.csv','y','duplicate')",
            (business["id"], business_file["document_id"], personal_file["id"]))
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE import_batch_files SET document_id=? WHERE id=?", (personal_file["document_id"], business_file["id"]))
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE import_batch_files SET duplicate_of=? WHERE id=?", (personal_file["id"], business_file["id"]))
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO source_documents(id,scope_id,sha256,file_name,original_path,size_bytes,detected_format) VALUES ('d-dup',?,?,'a.csv','a',1,'csv')",
            (PERSONAL, personal_file["sha256"]))
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE source_documents SET scope_id=? WHERE id=?", (BUSINESS, personal_file["document_id"]))
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE import_batches SET scope_id=? WHERE id=?", (BUSINESS, personal["id"]))
    connection.execute(
        "INSERT INTO source_documents(id,scope_id,sha256,file_name,original_path,size_bytes,detected_format) VALUES ('d-ok',?,?,'a.csv','a',1,'csv')",
        (BUSINESS, personal_file["sha256"]))
    assert count(connection, "SELECT COUNT(*) FROM source_documents WHERE sha256=?", personal_file["sha256"]) == 2


def test_overlap_detection_is_independent_of_cross_scope_file_matches(tmp_path):
    connection = database()
    import_folder(connection, write_statement(tmp_path / "p", "statement.csv"), PERSONAL)
    same_file = import_folder(connection, write_statement(tmp_path / "b1", "statement.csv"), BUSINESS)
    assert same_file["overlap_candidate_count"] == 0
    assert all(reasons == {"cross_scope_duplicate"} for reasons in staged_reasons(connection, BUSINESS, same_file["id"]))

    overlapping = STATEMENT.splitlines()[0] + "\n" + STATEMENT.splitlines()[1] + "\n2025-04-09,Synthetic Other,TEST-777,5.00,\n"
    overlap = import_folder(connection, write_statement(tmp_path / "b2", "overlap.csv", overlapping), BUSINESS)
    assert overlap["overlap_candidate_count"] == 1
    assert overlap["files"][0]["status"] == "review" and overlap["status"] == "partial"
    assert overlap["files"][0]["error_code"] is None
    reasons = staged_reasons(connection, BUSINESS, overlap["id"])
    assert {"overlap_candidate"} in reasons and not any("cross_scope_duplicate" in r for r in reasons)
    assert len(list_overlap_candidates(connection, BUSINESS, overlap["id"])) == 1
    assert count(connection, "SELECT COUNT(*) FROM transactions") == 0


def test_interrupted_cross_scope_import_recovers_and_retries_without_duplicates(tmp_path, monkeypatch):
    import accounting.imports as importer

    db_path = tmp_path / "retry.sqlite3"
    from accounting.db import connect
    connection = connect(db_path)
    migrate(connection)
    import_folder(connection, write_statement(tmp_path / "p", "statement.csv"), PERSONAL)
    batch = scan_folder(connection, str(write_statement(tmp_path / "b", "statement.csv")), BUSINESS)

    real_parser = importer._parse_document
    monkeypatch.setattr(importer, "_parse_document", lambda fmt, data: (_ for _ in ()).throw(SystemExit("simulated termination")))
    with pytest.raises(SystemExit):
        process_batch(connection, batch["id"])
    connection.close()

    connection = connect(db_path)
    assert recover_interrupted_batches(connection)["recovered_file_count"] == 1
    monkeypatch.setattr(importer, "_parse_document", real_parser)
    retried = process_batch(connection, batch["id"])
    assert retried["record_count"] == 2
    assert retried["status"] == "partial" and retried["files"][0]["status"] == "review"
    assert retried["files"][0]["error_code"] == "cross_scope_duplicate"
    again = process_batch(connection, batch["id"])
    assert again["record_count"] == 2
    assert count(connection, "SELECT COUNT(*) FROM import_records") == 4
    assert count(connection, "SELECT COUNT(*) FROM transactions") == 0
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    connection.close()
