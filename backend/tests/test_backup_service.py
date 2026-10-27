import hashlib
import json
import sqlite3

import pytest

import accounting.backup as backup
from accounting.backup import BackupVerificationError, backup_database, verify_backup
from accounting.db import SCHEMA_VERSION, connect, migrate

ALL_VERSIONS = list(range(1, SCHEMA_VERSION + 1))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def populated_database(path):
    connection = connect(path)
    migrate(connection)
    connection.execute("INSERT INTO import_batches(id,scope_id,selected_folder,status) VALUES ('b1','default-personal','synthetic','completed')")
    connection.commit()
    connection.close()
    return path


def test_backup_is_created_verified_and_independently_readable(tmp_path):
    source = populated_database(tmp_path / "app.sqlite3")
    before = sha(source)
    manifest = backup_database(source, tmp_path / "backups", "manual")
    backup_path = tmp_path / "backups" / manifest["backup_file"]
    assert manifest["status"] == "verified"
    assert manifest["kind"] == "database_only" and manifest["includes_evidence"] is False
    assert backup_path.is_file() and backup_path.with_suffix(".json").is_file()
    assert backup_path.resolve() != source.resolve()
    assert manifest["source_sha256"] == before and manifest["backup_sha256"] == sha(backup_path)
    assert manifest["source_schema_versions"] == manifest["backup_schema_versions"] == ALL_VERSIONS
    assert manifest["integrity_check"] == "ok" and manifest["foreign_key_violations"] == 0
    assert manifest["table_counts"]["import_batches"] == 1
    assert sha(source) == before  # backing up never changes the source

    result = verify_backup(backup_path)
    assert result["status"] == "verified" and result["schema_versions"] == ALL_VERSIONS
    independent = sqlite3.connect(f"file:{backup_path.as_posix()}?mode=ro", uri=True)
    assert independent.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0] == 1
    independent.close()


def test_existing_destination_is_never_overwritten(tmp_path, monkeypatch):
    source = populated_database(tmp_path / "app.sqlite3")
    target = tmp_path / "backups"
    target.mkdir()
    (target / "fixed.sqlite3").write_bytes(b"pre-existing user backup")
    monkeypatch.setattr(backup, "_backup_name", lambda path, label: "fixed.sqlite3")
    with pytest.raises(FileExistsError):
        backup_database(source, target, "manual")
    assert (target / "fixed.sqlite3").read_bytes() == b"pre-existing user backup"
    assert not (target / "fixed.json").exists()


def test_corrupted_or_truncated_backup_is_rejected(tmp_path):
    source = populated_database(tmp_path / "app.sqlite3")
    manifest = backup_database(source, tmp_path / "backups", "manual")
    path = tmp_path / "backups" / manifest["backup_file"]
    original = path.read_bytes()

    corrupted = bytearray(original)
    corrupted[len(corrupted) // 2:len(corrupted) // 2 + 512] = b"\xff" * 512
    path.write_bytes(bytes(corrupted))
    with pytest.raises(BackupVerificationError) as corrupt:
        verify_backup(path)
    assert corrupt.value.code in {"integrity_failed", "backup_unreadable", "manifest_mismatch"}

    path.write_bytes(original[: len(original) // 3])
    with pytest.raises(BackupVerificationError):
        verify_backup(path)


def test_foreign_key_violation_fails_backup_and_removes_only_its_own_artifact(tmp_path):
    source = populated_database(tmp_path / "app.sqlite3")
    connection = sqlite3.connect(source)
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute("INSERT INTO import_batch_files(id,batch_id,relative_path,original_path,status) VALUES ('orphan','no-such-batch','x','x','discovered')")
    connection.commit()
    connection.close()
    before = sha(source)
    target = tmp_path / "backups"
    target.mkdir()
    (target / "unrelated-user-file.sqlite3").write_bytes(b"keep me")
    with pytest.raises(BackupVerificationError) as failure:
        backup_database(source, target, "manual")
    assert failure.value.code == "foreign_key_violations"
    assert sorted(p.name for p in target.iterdir()) == ["unrelated-user-file.sqlite3"]
    assert (target / "unrelated-user-file.sqlite3").read_bytes() == b"keep me"
    assert sha(source) == before


def test_manifest_mismatch_and_missing_manifest_are_rejected(tmp_path):
    source = populated_database(tmp_path / "app.sqlite3")
    manifest = backup_database(source, tmp_path / "backups", "manual")
    path = tmp_path / "backups" / manifest["backup_file"]
    manifest_path = path.with_suffix(".json")
    saved = manifest_path.read_text(encoding="utf-8")

    for field, value in (("backup_sha256", "0" * 64), ("table_counts", {"import_batches": 99}), ("backup_schema_versions", [1, 2]), ("schema_fingerprint", "x")):
        tampered = json.loads(saved)
        tampered[field] = value
        manifest_path.write_text(json.dumps(tampered), encoding="utf-8")
        with pytest.raises(BackupVerificationError) as mismatch:
            verify_backup(path)
        assert mismatch.value.code == "manifest_mismatch", field

    manifest_path.unlink()
    with pytest.raises(BackupVerificationError) as missing:
        verify_backup(path)
    assert missing.value.code == "manifest_missing"


def test_verifying_the_source_itself_is_rejected(tmp_path):
    source = populated_database(tmp_path / "app.sqlite3")
    manifest = backup_database(source, tmp_path / "backups", "manual")
    fake = json.loads((tmp_path / "backups" / manifest["backup_file"]).with_suffix(".json").read_text(encoding="utf-8"))
    fake["backup_path"] = str(source)
    fake["backup_sha256"] = sha(source)
    fake["backup_size"] = source.stat().st_size
    (tmp_path / "app.json").write_text(json.dumps(fake), encoding="utf-8")
    with pytest.raises(BackupVerificationError) as same:
        verify_backup(source, tmp_path / "app.json")
    assert same.value.code == "not_distinct"


def test_missing_backup_file_is_reported_safely(tmp_path):
    with pytest.raises(BackupVerificationError) as missing:
        verify_backup(tmp_path / "nothing-here.sqlite3")
    assert missing.value.code == "backup_missing"
    assert str(tmp_path) not in str(missing.value)


def test_migration_and_manual_backups_share_one_verifier(tmp_path, monkeypatch):
    calls = []
    real = backup._verify_backup

    def spy(*args, **kwargs):
        calls.append(args[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(backup, "_verify_backup", spy)
    source = populated_database(tmp_path / "app.sqlite3")
    backup_database(source, tmp_path / "manual", "manual")
    assert len(calls) == 1
