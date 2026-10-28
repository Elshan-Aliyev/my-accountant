import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

import accounting.recovery as recovery
from accounting.db import SCHEMA_VERSION, connect, migrate
from accounting.evidence import evidence_path
from accounting.imports import process_batch, scan_folder
from accounting.recovery import RecoveryError, create_recovery_set, restore_recovery_set, verify_recovery_set

PERSONAL, BUSINESS = "default-personal", "default-business"
STATEMENT = b"Date,Description,Account Number,Debit CAD,Credit CAD\n2025-10-01,Synthetic Recovery Rent,TEST-REC,420.00,\n"
OTHER = b"Date,Description,Account Number,Debit CAD,Credit CAD\n2025-10-02,Synthetic Recovery Fee,TEST-RE2,8.00,\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def app(tmp_path):
    """A disposable app-data folder: database plus evidence (conftest points evidence at tmp_path/evidence)."""
    db_path = tmp_path / "app.sqlite3"
    connection = connect(db_path)
    migrate(connection)
    for scope, name, content in ((PERSONAL, "p", STATEMENT), (BUSINESS, "b", STATEMENT), (BUSINESS, "b2", OTHER)):
        folder = tmp_path / "sources" / name
        folder.mkdir(parents=True)
        (folder / "statement.csv").write_bytes(content)
        process_batch(connection, scan_folder(connection, str(folder), scope)["id"])
    connection.close()
    return {"db": db_path, "evidence": tmp_path / "evidence", "tmp": tmp_path}


def documents(db_path):
    connection = sqlite3.connect(db_path)
    rows = connection.execute("SELECT id, scope_id, sha256 FROM source_documents ORDER BY rowid").fetchall()
    connection.close()
    return rows


def make_set(app, name="sets"):
    manifest = create_recovery_set(app["db"], app["evidence"], app["tmp"] / name, "test")
    return app["tmp"] / name / manifest["set_name"], manifest


def tree(path):
    return sorted(p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file())


def rewrite_manifest(set_dir, change):
    manifest = json.loads((set_dir / "manifest.json").read_text(encoding="utf-8"))
    change(manifest)
    (set_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def code_of(call):
    with pytest.raises(RecoveryError) as error:
        call()
    return error.value.code


# --- creation -------------------------------------------------------------------------------------

def test_recovery_set_contains_database_and_all_evidence(app):
    db_before = app["db"].read_bytes()
    set_dir, manifest = make_set(app)
    docs = documents(app["db"])
    assert manifest["format"] == "accounting-intelligence-recovery-set" and manifest["format_version"] == 1
    assert manifest["kind"] == "recovery_set" and manifest["evidence_count"] == 3 == len(docs)
    assert tree(set_dir) == sorted(["database.sqlite3", "manifest.json", *[f"evidence/{s}/{d}.evidence" for d, s, _ in docs]])
    for entry in manifest["evidence"]:
        data = (set_dir / entry["path"]).read_bytes()
        assert sha(data) == entry["sha256"] and len(data) == entry["size"]
    assert manifest["database"]["sha256"] == sha((set_dir / "database.sqlite3").read_bytes())
    assert manifest["database"]["schema_versions"] == list(range(1, SCHEMA_VERSION + 1))
    assert verify_recovery_set(set_dir)["status"] == "verified"
    assert app["db"].read_bytes() == db_before
    text = json.dumps(manifest)
    for forbidden in (str(app["tmp"]), "sources", "statement.csv", "Synthetic Recovery", "TEST-REC"):
        assert forbidden not in text, forbidden


def test_identical_bytes_in_both_scopes_are_two_scope_owned_entries(app):
    _, manifest = make_set(app)
    same = [e for e in manifest["evidence"] if e["sha256"] == sha(STATEMENT)]
    assert sorted(e["scope_id"] for e in same) == [BUSINESS, PERSONAL]
    assert len({e["document_id"] for e in same}) == 2
    assert all(e["path"] == f"evidence/{e['scope_id']}/{e['document_id']}.evidence" for e in same)


def test_existing_destination_is_never_overwritten(app, monkeypatch):
    monkeypatch.setattr(recovery, "_set_name", lambda label: "fixed-set")
    destination = app["tmp"] / "sets"
    (destination / "fixed-set").mkdir(parents=True)
    (destination / "fixed-set" / "keep.txt").write_bytes(b"pre-existing")
    with pytest.raises(FileExistsError):
        create_recovery_set(app["db"], app["evidence"], destination, "test")
    assert tree(destination) == ["fixed-set/keep.txt"]


@pytest.mark.parametrize("damage,expected", [("missing", "evidence_missing"), ("corrupt", "evidence_mismatch"), ("unreadable", "evidence_unreadable")])
def test_problem_with_required_evidence_fails_safely(app, damage, expected):
    doc_id, scope, _ = documents(app["db"])[0]
    path = evidence_path(app["evidence"], scope, doc_id)
    if damage == "missing":
        path.unlink()
    elif damage == "corrupt":
        path.write_bytes(b"tampered")
    else:
        path.unlink()
        path.mkdir()  # reading a directory fails like an unreadable file
    assert code_of(lambda: create_recovery_set(app["db"], app["evidence"], app["tmp"] / "sets", "test")) == expected
    assert not (app["tmp"] / "sets").exists() or tree(app["tmp"] / "sets") == []


def test_database_integrity_problem_fails_safely(app):
    connection = sqlite3.connect(app["db"])
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute("INSERT INTO import_batch_files(id,batch_id,relative_path,original_path,status) VALUES ('orphan','none','x','x','discovered')")
    connection.commit()
    connection.close()
    assert code_of(lambda: create_recovery_set(app["db"], app["evidence"], app["tmp"] / "sets", "test")) == "database_foreign_key_violations"
    assert tree(app["tmp"] / "sets") == []


def test_manifest_write_failure_leaves_no_recovery_set(app, monkeypatch):
    monkeypatch.setattr(recovery, "_write_manifest", lambda path, manifest: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        create_recovery_set(app["db"], app["evidence"], app["tmp"] / "sets", "test")
    assert list((app["tmp"] / "sets").iterdir()) == []


def test_evidence_changing_during_creation_is_detected(app, monkeypatch):
    real_read = recovery._read_evidence

    def tamper_then_read(path):
        path.write_bytes(b"changed underneath the backup")
        return real_read(path)

    monkeypatch.setattr(recovery, "_read_evidence", tamper_then_read)
    assert code_of(lambda: create_recovery_set(app["db"], app["evidence"], app["tmp"] / "sets", "test")) == "evidence_mismatch"
    assert list((app["tmp"] / "sets").iterdir()) == []


def test_documents_imported_before_evidence_existed_are_listed_not_silently_dropped(app):
    connection = sqlite3.connect(app["db"])
    connection.execute("INSERT INTO import_batches(id,scope_id,selected_folder,status) VALUES ('legacy-b','default-personal','x','completed')")
    connection.execute("INSERT INTO source_documents(id,scope_id,sha256,file_name,original_path,size_bytes,detected_format) VALUES ('legacy-doc','default-personal',?,'old.csv','x',1,'csv')", ("a" * 64,))
    connection.execute("INSERT INTO import_batch_files(id,batch_id,document_id,relative_path,original_path,sha256,status) VALUES ('legacy-f','legacy-b','legacy-doc','old.csv','x',?,'parsed')", ("a" * 64,))
    connection.commit()
    connection.close()
    set_dir, manifest = make_set(app)
    assert manifest["documents_without_evidence"] == [{"document_id": "legacy-doc", "scope_id": PERSONAL, "reason": "not_captured"}]
    assert manifest["evidence_count"] == 3
    assert verify_recovery_set(set_dir)["status"] == "verified"


# --- verification ---------------------------------------------------------------------------------

def test_verifier_rejects_damaged_artifacts(app):
    set_dir, manifest = make_set(app)
    pristine = app["tmp"] / "pristine"
    shutil.copytree(set_dir, pristine)
    entry = manifest["evidence"][0]

    def fresh():
        shutil.rmtree(set_dir)
        shutil.copytree(pristine, set_dir)

    cases = [
        (lambda: (set_dir / "database.sqlite3").unlink(), "artifact_missing"),
        (lambda: (set_dir / entry["path"]).unlink(), "artifact_missing"),
        (lambda: (set_dir / entry["path"]).write_bytes(b"x" * entry["size"]), "evidence_mismatch"),
        (lambda: (set_dir / "database.sqlite3").write_bytes(b"\0" * 4096), "database_mismatch"),
        (lambda: (set_dir / "unexpected.txt").write_bytes(b"?"), "unexpected_artifact"),
        (lambda: (set_dir / "manifest.json").unlink(), "manifest_missing"),
        (lambda: rewrite_manifest(set_dir, lambda m: m["evidence"][0].update(sha256="0" * 64)), "evidence_mismatch"),
        (lambda: rewrite_manifest(set_dir, lambda m: m["evidence"][0].update(size=1)), "evidence_mismatch"),
        (lambda: rewrite_manifest(set_dir, lambda m: m["database"].update(schema_fingerprint="x")), "database_manifest_mismatch"),
        (lambda: rewrite_manifest(set_dir, lambda m: m["database"].update(schema_versions=[1, 2])), "database_manifest_mismatch"),
        (lambda: rewrite_manifest(set_dir, lambda m: m.update(evidence_count=99)), "evidence_count_mismatch"),
        (lambda: rewrite_manifest(set_dir, lambda m: m["evidence"].pop()), "evidence_count_mismatch"),
        (lambda: rewrite_manifest(set_dir, lambda m: (m["evidence"].pop(), m.update(evidence_count=m["evidence_count"] - 1))), "unexpected_artifact"),
        (lambda: rewrite_manifest(set_dir, lambda m: m["evidence"].append(dict(m["evidence"][0]))), "duplicate_artifact"),
        (lambda: rewrite_manifest(set_dir, lambda m: m.update(format_version=2)), "format_unsupported"),
        (lambda: rewrite_manifest(set_dir, lambda m: m["evidence"][0].update(path="../outside.evidence")), "unsafe_path"),
        (lambda: rewrite_manifest(set_dir, lambda m: m["evidence"][0].update(path="C:/Windows/system.evidence")), "unsafe_path"),
        (lambda: rewrite_manifest(set_dir, lambda m: m["database"].update(path="../app.sqlite3")), "unsafe_path"),
    ]
    for damage, expected in cases:
        fresh()
        damage()
        assert code_of(lambda: verify_recovery_set(set_dir)) == expected, expected
    fresh()
    assert verify_recovery_set(set_dir)["status"] == "verified"


def test_verifier_rejects_cross_scope_association(app):
    set_dir, manifest = make_set(app)
    business = next(e for e in manifest["evidence"] if e["scope_id"] == BUSINESS)
    moved = f"evidence/{PERSONAL}/{business['document_id']}.evidence"
    (set_dir / moved).parent.mkdir(parents=True, exist_ok=True)
    os.replace(set_dir / business["path"], set_dir / moved)

    def relabel(m):
        target = next(e for e in m["evidence"] if e["document_id"] == business["document_id"])
        target.update(scope_id=PERSONAL, path=moved)

    rewrite_manifest(set_dir, relabel)
    assert code_of(lambda: verify_recovery_set(set_dir)) == "scope_mismatch"


def test_verifier_rejects_inventory_that_disagrees_with_the_database(app):
    set_dir, _ = make_set(app)
    rewrite_manifest(set_dir, lambda m: m["documents_without_evidence"].append({"document_id": "ghost", "scope_id": PERSONAL, "reason": "not_captured"}))
    assert code_of(lambda: verify_recovery_set(set_dir)) == "inventory_mismatch"


def test_verifier_rejects_symlinks(app):
    set_dir, manifest = make_set(app)
    entry = manifest["evidence"][0]
    outside = app["tmp"] / "outside.evidence"
    shutil.copyfile(set_dir / entry["path"], outside)
    (set_dir / entry["path"]).unlink()
    os.symlink(outside, set_dir / entry["path"])
    assert code_of(lambda: verify_recovery_set(set_dir)) == "unsafe_entry"


# --- restore --------------------------------------------------------------------------------------

def test_restore_into_empty_target_reproduces_database_and_evidence(app):
    set_dir, manifest = make_set(app)
    shutil.rmtree(app["evidence"])  # restore must not depend on the original evidence folder
    target = app["tmp"] / "restored"
    result = restore_recovery_set(set_dir, target)
    assert result["status"] == "restored" and result["evidence_count"] == 3
    assert str(app["tmp"]) not in json.dumps(result)
    restored = connect(target / "accounting.sqlite3")
    assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert restored.execute("PRAGMA foreign_key_check").fetchall() == []
    assert [r[0] for r in restored.execute("SELECT version FROM schema_migrations ORDER BY version")] == list(range(1, SCHEMA_VERSION + 1))
    for doc_id, scope, digest in restored.execute("SELECT id, scope_id, sha256 FROM source_documents"):
        stored = target / "evidence" / scope / f"{doc_id}.evidence"
        assert sha(stored.read_bytes()) == digest
    restored.close()
    for scope in (PERSONAL, BUSINESS):
        assert all(p.parent.name == scope for p in (target / "evidence" / scope).iterdir())
    assert sorted(p.name for p in target.iterdir()) == ["accounting.sqlite3", "evidence"]


def test_restore_refuses_unsafe_targets_without_touching_them(app):
    set_dir, _ = make_set(app)
    occupied = app["tmp"] / "occupied"
    occupied.mkdir()
    (occupied / "keep.sqlite3").write_bytes(b"existing user data")
    assert code_of(lambda: restore_recovery_set(set_dir, occupied)) == "target_not_empty"
    assert (occupied / "keep.sqlite3").read_bytes() == b"existing user data"
    assert code_of(lambda: restore_recovery_set(set_dir, set_dir)) == "target_overlaps_set"
    assert code_of(lambda: restore_recovery_set(set_dir, set_dir / "inside")) == "target_overlaps_set"
    assert code_of(lambda: restore_recovery_set(set_dir, set_dir.parent)) == "target_overlaps_set"


def test_corrupt_set_is_rejected_before_the_target_is_touched(app):
    set_dir, manifest = make_set(app)
    (set_dir / manifest["evidence"][0]["path"]).write_bytes(b"corrupted")
    target = app["tmp"] / "restored"
    assert code_of(lambda: restore_recovery_set(set_dir, target)) == "evidence_mismatch"
    assert not target.exists()
    assert [p for p in app["tmp"].iterdir() if ".restore-" in p.name] == []


def test_failure_midway_leaves_no_target_that_looks_complete(app, monkeypatch):
    set_dir, _ = make_set(app)
    real_copy = recovery._copy_verified
    calls = {"n": 0}

    def fail_on_second(src, dst, digest):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("simulated failure during restore")
        return real_copy(src, dst, digest)

    monkeypatch.setattr(recovery, "_copy_verified", fail_on_second)
    target = app["tmp"] / "restored"
    with pytest.raises(OSError):
        restore_recovery_set(set_dir, target)
    assert not target.exists()
    assert [p for p in app["tmp"].iterdir() if ".restore-" in p.name] == []


def test_repeated_restore_never_overwrites_a_previous_restore(app):
    set_dir, _ = make_set(app)
    target = app["tmp"] / "restored"
    restore_recovery_set(set_dir, target)
    before = {p: p.read_bytes() for p in target.rglob("*") if p.is_file()}
    assert code_of(lambda: restore_recovery_set(set_dir, target)) == "target_not_empty"
    assert {p: p.read_bytes() for p in target.rglob("*") if p.is_file()} == before


def test_restored_set_can_itself_be_backed_up_again(app):
    set_dir, _ = make_set(app)
    target = app["tmp"] / "restored"
    restore_recovery_set(set_dir, target)
    again = create_recovery_set(target / "accounting.sqlite3", target / "evidence", app["tmp"] / "second", "again")
    assert again["evidence_count"] == 3
    assert verify_recovery_set(app["tmp"] / "second" / again["set_name"])["status"] == "verified"


def test_a_schema_2_database_gets_a_verified_recovery_set_that_migrates(tmp_path, monkeypatch):
    """The live pre-Sprint-3 database is schema 2 (no scope on documents, no evidence events): it must be protectable."""
    import accounting.db as db

    real = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", 2)
    path = tmp_path / "v2.sqlite3"
    connection = connect(path)
    migrate(connection)
    connection.executescript(
        "INSERT INTO import_batches(id,scope_id,selected_folder,status) VALUES ('b2','default-business','x','completed');"
        f"INSERT INTO source_documents(id,sha256,file_name,original_path,size_bytes,detected_format) VALUES ('d2','{'a' * 64}','s.csv','x',1,'csv');"
        f"INSERT INTO import_batch_files(id,batch_id,document_id,relative_path,original_path,sha256,status) VALUES ('f2','b2','d2','s.csv','x','{'a' * 64}','parsed');"
        "INSERT INTO import_records(id,batch_file_id,source_locator,extraction_method,record_json) VALUES ('r2','f2','row:2','csv','{}');")
    connection.commit()
    connection.close()
    monkeypatch.setattr(db, "SCHEMA_VERSION", real)
    before = sha(path.read_bytes())

    manifest = create_recovery_set(path, tmp_path / "evidence", tmp_path / "sets", "pre-v3")
    assert manifest["database"]["schema_versions"] == [1, 2]
    assert manifest["evidence_count"] == 0
    assert manifest["documents_without_evidence"] == [{"document_id": "d2", "scope_id": "default-business", "reason": "not_captured"}]
    set_dir = tmp_path / "sets" / manifest["set_name"]
    assert verify_recovery_set(set_dir)["status"] == "verified"
    assert sha(path.read_bytes()) == before  # the source is only read

    restored = tmp_path / "restored" / "accounting.sqlite3"
    restore_recovery_set(set_dir, restored.parent)
    upgraded = connect(restored)
    migrate(upgraded, backup_dir=tmp_path / "backups")
    assert [r[0] for r in upgraded.execute("SELECT version FROM schema_migrations ORDER BY version")] == list(range(1, SCHEMA_VERSION + 1))
    assert upgraded.execute("SELECT scope_id FROM source_documents WHERE id = 'd2'").fetchone()[0] == "default-business"
    upgraded.close()
