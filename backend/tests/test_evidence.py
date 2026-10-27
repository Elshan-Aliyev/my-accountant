import hashlib
import json
import os
import sqlite3
from pathlib import Path

import pytest

import accounting.evidence as evidence
from accounting.db import connect, migrate
from accounting.evidence import EvidenceError, evidence_path, evidence_status
from accounting.imports import ImportErrorDetail, process_batch, recover_interrupted_batches, scan_folder

PERSONAL, BUSINESS = "default-personal", "default-business"
STATEMENT = (
    "Date,Description,Account Number,Debit CAD,Credit CAD\n"
    "2025-09-01,Synthetic Evidence Rent,TEST-EVI,610.00,\n"
    "2025-09-02,Synthetic Evidence Refund,TEST-EVI,,3.30\n"
).encode("utf-8")


def database(tmp_path=None):
    connection = connect(tmp_path / "evidence.sqlite3") if tmp_path else sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    return connection


def root():
    return Path(os.environ["ACCOUNTING_EVIDENCE_DIR"])


def folder_with(tmp_path, name, files):
    folder = tmp_path / name
    folder.mkdir(parents=True)
    for file_name, content in files.items():
        (folder / file_name).write_bytes(content)
    return folder


def import_folder(connection, folder, scope):
    return process_batch(connection, scan_folder(connection, str(folder), scope)["id"])


def documents(connection, scope):
    return connection.execute("SELECT id, sha256 FROM source_documents WHERE scope_id=? ORDER BY rowid", (scope,)).fetchall()


def events(connection, action):
    return [json.loads(r[0]) for r in connection.execute("SELECT after_json FROM audit_events WHERE action=? ORDER BY rowid", (action,))]


def evidence_files():
    return sorted(p for p in root().rglob("*") if p.is_file()) if root().exists() else []


def test_original_bytes_are_preserved_with_matching_hash(tmp_path):
    connection = database()
    result = import_folder(connection, folder_with(tmp_path, "src", {"statement.csv": STATEMENT}), PERSONAL)
    assert result["status"] == "completed"
    (doc_id, sha256), = documents(connection, PERSONAL)
    stored = evidence_path(root(), PERSONAL, doc_id)
    assert stored.read_bytes() == STATEMENT
    assert hashlib.sha256(stored.read_bytes()).hexdigest() == sha256
    assert stored.is_relative_to(root() / PERSONAL)
    assert evidence_status(connection, root(), PERSONAL, doc_id) == {"document_id": doc_id, "status": "verified"}
    assert (tmp_path / "src" / "statement.csv").read_bytes() == STATEMENT  # source untouched
    assert evidence_files() == [stored]


def test_evidence_survives_restart(tmp_path):
    connection = database(tmp_path)
    import_folder(connection, folder_with(tmp_path, "src", {"statement.csv": STATEMENT}), PERSONAL)
    (doc_id, _), = documents(connection, PERSONAL)
    connection.close()
    (tmp_path / "src" / "statement.csv").unlink()  # the user moves or deletes the original
    connection = database(tmp_path)
    assert evidence_status(connection, root(), PERSONAL, doc_id)["status"] == "verified"
    connection.close()


def test_same_scope_duplicates_add_no_evidence_copies(tmp_path):
    connection = database()
    import_folder(connection, folder_with(tmp_path, "a", {"statement.csv": STATEMENT, "copy.csv": STATEMENT}), PERSONAL)
    import_folder(connection, folder_with(tmp_path, "b", {"again.csv": STATEMENT}), PERSONAL)
    assert len(evidence_files()) == 1


def test_cross_scope_duplicates_get_separate_scope_owned_evidence(tmp_path):
    connection = database()
    import_folder(connection, folder_with(tmp_path, "p", {"statement.csv": STATEMENT}), PERSONAL)
    business = import_folder(connection, folder_with(tmp_path, "b", {"statement.csv": STATEMENT}), BUSINESS)
    assert business["files"][0]["status"] == "review" and business["files"][0]["error_code"] == "cross_scope_duplicate"
    (personal_doc, _), = documents(connection, PERSONAL)
    (business_doc, _), = documents(connection, BUSINESS)
    personal_file, business_file = evidence_path(root(), PERSONAL, personal_doc), evidence_path(root(), BUSINESS, business_doc)
    assert personal_file != business_file and personal_file.read_bytes() == business_file.read_bytes() == STATEMENT
    assert business_file.is_relative_to(root() / BUSINESS) and personal_file.is_relative_to(root() / PERSONAL)
    for caller, foreign in ((BUSINESS, personal_doc), (PERSONAL, business_doc)):
        with pytest.raises(ImportErrorDetail, match="Import resource not found"):
            evidence_status(connection, root(), caller, foreign)
    with pytest.raises(ImportErrorDetail, match="Import resource not found"):
        evidence_status(connection, root(), BUSINESS, hashlib.sha256(STATEMENT).hexdigest())  # a hash is not an ID
    business_events = [e for e in events(connection, "import_evidence_preserved") if e["scope_id"] == BUSINESS]
    assert len(business_events) == 1 and business_events[0]["document_id"] == business_doc
    assert personal_doc not in json.dumps(business_events)


def test_same_name_files_never_collide(tmp_path):
    connection = database()
    import_folder(connection, folder_with(tmp_path, "a", {"statement.csv": STATEMENT}), PERSONAL)
    other = STATEMENT.replace(b"TEST-EVI", b"TEST-EV2")
    import_folder(connection, folder_with(tmp_path, "b", {"statement.csv": other}), PERSONAL)
    stored = {p.read_bytes() for p in evidence_files()}
    assert stored == {STATEMENT, other}


@pytest.mark.parametrize("scope_id,document_id", [
    ("../escape", "doc"), ("default-personal", "../../escape"), ("default-personal", "..\\escape"),
    ("default-personal", "C:\\Windows\\x"), ("", "doc"), ("default-personal", "a/b"),
])
def test_unsafe_storage_identifiers_are_rejected(scope_id, document_id):
    with pytest.raises(EvidenceError) as rejected:
        evidence_path(root(), scope_id, document_id)
    assert rejected.value.code == "evidence_identifier_invalid"


def test_source_changed_after_scan_writes_no_evidence(tmp_path):
    connection = database()
    folder = folder_with(tmp_path, "src", {"statement.csv": STATEMENT})
    batch = scan_folder(connection, str(folder), PERSONAL)
    (folder / "statement.csv").write_bytes(STATEMENT + b"2025-09-03,Synthetic Tamper,TEST-EVI,1.00,\n")
    result = process_batch(connection, batch["id"])
    assert result["files"][0]["status"] == "failed" and result["files"][0]["error_code"] == "source_changed"
    assert evidence_files() == [] and events(connection, "import_evidence_preserved") == []


def test_unreadable_source_fails_safely(tmp_path):
    connection = database()
    folder = folder_with(tmp_path, "src", {"statement.csv": STATEMENT})
    batch = scan_folder(connection, str(folder), PERSONAL)
    (folder / "statement.csv").unlink()
    result = process_batch(connection, batch["id"])
    assert (result["files"][0]["status"], result["files"][0]["error_code"]) == ("failed", "source_unreadable")
    assert evidence_files() == []


def test_unavailable_evidence_directory_fails_the_file_not_silently(tmp_path, monkeypatch):
    blocker = tmp_path / "not-a-directory"
    blocker.write_bytes(b"x")
    monkeypatch.setenv("ACCOUNTING_EVIDENCE_DIR", str(blocker / "evidence"))
    connection = database()
    result = import_folder(connection, folder_with(tmp_path, "src", {"statement.csv": STATEMENT}), PERSONAL)
    file = result["files"][0]
    assert (file["status"], file["error_code"]) == ("failed", "evidence_dir_unavailable")
    assert result["record_count"] == 0 and result["status"] == "partial"
    assert events(connection, "import_evidence_preserved") == []
    assert [e["reason_code"] for e in events(connection, "import_file_processed")] == ["evidence_dir_unavailable"]


def test_write_failure_and_hash_mismatch_are_never_reported_as_preserved(tmp_path, monkeypatch):
    connection = database()
    folder = folder_with(tmp_path, "src", {"statement.csv": STATEMENT})
    batch = scan_folder(connection, str(folder), PERSONAL)
    real_write = evidence._write_temp

    monkeypatch.setattr(evidence, "_write_temp", lambda path, data: (_ for _ in ()).throw(OSError("disk full at C:/secret")))
    result = process_batch(connection, batch["id"])
    assert result["files"][0]["error_code"] == "evidence_write_failed" and result["record_count"] == 0

    def corrupt_write(path, data):
        with open(path, "xb") as handle:
            handle.write(data[:-1] + b"#")
    monkeypatch.setattr(evidence, "_write_temp", corrupt_write)
    result = process_batch(connection, batch["id"])
    assert result["files"][0]["error_code"] == "evidence_integrity_failed" and result["record_count"] == 0
    assert evidence_files() == []  # failed attempts removed only their own temporary files
    assert events(connection, "import_evidence_preserved") == []
    assert "secret" not in json.dumps([result, events(connection, "import_file_processed")])

    monkeypatch.setattr(evidence, "_write_temp", real_write)
    retried = process_batch(connection, batch["id"])
    assert retried["files"][0]["status"] == "parsed" and retried["record_count"] == 2
    assert [e["outcome"] for e in events(connection, "import_evidence_preserved")] == ["written"]


def test_existing_evidence_that_does_not_match_is_never_overwritten(tmp_path):
    connection = database()
    folder = folder_with(tmp_path, "src", {"statement.csv": STATEMENT})
    batch = scan_folder(connection, str(folder), PERSONAL)
    (doc_id, _), = documents(connection, PERSONAL)
    target = evidence_path(root(), PERSONAL, doc_id)
    target.parent.mkdir(parents=True)
    target.write_bytes(b"something else entirely")
    result = process_batch(connection, batch["id"])
    assert result["files"][0]["error_code"] == "evidence_integrity_failed"
    assert target.read_bytes() == b"something else entirely"
    assert evidence_status(connection, root(), PERSONAL, doc_id)["status"] == "mismatch"


def test_database_failure_after_copy_keeps_verified_evidence_and_retry_reuses_it(tmp_path):
    connection = database()
    batch = scan_folder(connection, str(folder_with(tmp_path, "src", {"statement.csv": STATEMENT})), PERSONAL)
    connection.execute("CREATE TRIGGER injected BEFORE INSERT ON import_records BEGIN SELECT RAISE(ABORT,'injected'); END")
    connection.commit()
    failed = process_batch(connection, batch["id"])
    assert failed["files"][0]["error_code"] == "state_write_failed"
    (doc_id, _), = documents(connection, PERSONAL)
    stored = evidence_path(root(), PERSONAL, doc_id)
    assert stored.read_bytes() == STATEMENT  # verified evidence is kept, never cleaned up
    failure = events(connection, "import_file_processed")[0]
    assert failure["evidence"] == "written"
    connection.execute("DROP TRIGGER injected")
    connection.commit()
    retried = process_batch(connection, batch["id"])
    assert retried["files"][0]["status"] == "parsed"
    assert [e["outcome"] for e in events(connection, "import_evidence_preserved")] == ["verified_existing"]
    assert evidence_files() == [stored]


def test_crash_after_copy_recovers_and_reuses_verified_evidence(tmp_path, monkeypatch):
    import accounting.imports as importer

    connection = database(tmp_path)
    batch = scan_folder(connection, str(folder_with(tmp_path, "src", {"statement.csv": STATEMENT})), BUSINESS)
    real_parse = importer._parse_document
    monkeypatch.setattr(importer, "_parse_document", lambda fmt, data: (_ for _ in ()).throw(SystemExit("simulated crash")))
    with pytest.raises(SystemExit):
        process_batch(connection, batch["id"])
    connection.close()
    (doc_id, _), = [tuple(r) for r in sqlite3.connect(tmp_path / "evidence.sqlite3").execute("SELECT id, sha256 FROM source_documents")]
    assert evidence_path(root(), BUSINESS, doc_id).read_bytes() == STATEMENT

    connection = database(tmp_path)
    recover_interrupted_batches(connection)
    monkeypatch.setattr(importer, "_parse_document", real_parse)
    retried = process_batch(connection, batch["id"])
    assert retried["files"][0]["status"] == "parsed" and retried["record_count"] == 2
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 2
    assert [e["outcome"] for e in events(connection, "import_evidence_preserved")] == ["verified_existing"]
    assert len(evidence_files()) == 1
    connection.close()


def test_evidence_audit_payloads_hold_no_paths_or_contents(tmp_path):
    connection = database()
    folder = folder_with(tmp_path, "private-folder", {"private-name.csv": STATEMENT})
    import_folder(connection, folder, PERSONAL)
    (doc_id, sha256), = documents(connection, PERSONAL)
    preserved = events(connection, "import_evidence_preserved")
    assert preserved == [{"scope_id": PERSONAL, "batch_id": preserved[0]["batch_id"], "document_id": doc_id,
                          "outcome": "written", "sha256": sha256}]
    text = json.dumps([r[0] for r in connection.execute("SELECT after_json FROM audit_events")])
    for forbidden in (str(root()), str(tmp_path), "private-folder", "private-name", ".evidence", "Synthetic Evidence", "TEST-EVI"):
        assert forbidden not in text, forbidden
