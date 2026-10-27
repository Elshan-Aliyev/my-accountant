"""Fault-injection checks for recovery-set publication, restore staging and cleanup (synthetic data only)."""
import hashlib
import shutil
from pathlib import Path

import pytest

import accounting.recovery as recovery
from accounting.db import connect, migrate
from accounting.imports import process_batch, scan_folder
from accounting.recovery import RecoveryError, create_recovery_set, restore_recovery_set, verify_recovery_set

STATEMENTS = {
    "default-personal": b"Date,Description,Account Number,Debit CAD,Credit CAD\n2025-11-01,Synthetic Safety Rent,TEST-SAF,300.00,\n",
    "default-business": b"Date,Description,Account Number,Debit CAD,Credit CAD\n2025-11-02,Synthetic Safety Fee,TEST-SA2,6.00,\n",
}


@pytest.fixture
def app(tmp_path):
    db_path = tmp_path / "app.sqlite3"
    connection = connect(db_path)
    migrate(connection)
    for index, (scope, content) in enumerate(STATEMENTS.items()):
        for copy in range(2):  # several evidence files per scope
            folder = tmp_path / "sources" / f"{index}-{copy}"
            folder.mkdir(parents=True)
            (folder / "statement.csv").write_bytes(content + f"2025-11-0{3 + copy},Synthetic Extra,TEST-SAF,1.00,\n".encode())
            process_batch(connection, scan_folder(connection, str(folder), scope)["id"])
    connection.close()
    return {"db": db_path, "evidence": tmp_path / "evidence", "tmp": tmp_path}


def inventory(path: Path) -> dict[str, str]:
    return {p.relative_to(path).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(path.rglob("*")) if p.is_file()}


def make_set(app, name="fixed-set", destination="sets", monkeypatch=None):
    if monkeypatch:
        monkeypatch.setattr(recovery, "_set_name", lambda label: name)
    manifest = create_recovery_set(app["db"], app["evidence"], app["tmp"] / destination, "safety")
    return app["tmp"] / destination / manifest["set_name"]


def leftovers(parent: Path, marker: str):
    return [p for p in parent.iterdir() if marker in p.name]


def fake_rmtree_that_cannot_delete(path, ignore_errors=False, **kwargs):
    """Behaves like shutil.rmtree when the directory cannot be removed: silent with ignore_errors, else raises."""
    if not ignore_errors:
        raise PermissionError("simulated: staging directory is locked")


@pytest.fixture
def restore_setup(app):
    set_dir = make_set(app, name="recovery-safety-source")
    parent = app["tmp"] / "restore-area"
    parent.mkdir()
    (parent / "unrelated").mkdir()
    (parent / "unrelated" / "sentinel.txt").write_bytes(b"unrelated user data")
    return set_dir, parent, inventory(set_dir), inventory(parent)


# --- Check A: restore failures --------------------------------------------------------------------

def test_a1_failure_while_staging_publishes_nothing(restore_setup, monkeypatch):
    set_dir, parent, set_before, parent_before = restore_setup
    real_copy, calls = recovery._copy_verified, {"n": 0}

    def fail_partway(src, dst, digest):
        calls["n"] += 1
        if calls["n"] == 3:  # database + one evidence file already copied
            raise OSError("simulated copy failure")
        return real_copy(src, dst, digest)

    monkeypatch.setattr(recovery, "_copy_verified", fail_partway)
    with pytest.raises(OSError):
        restore_recovery_set(set_dir, parent / "restored")
    assert not (parent / "restored").exists() and leftovers(parent, ".restore-") == []
    assert inventory(parent) == parent_before and inventory(set_dir) == set_before


def test_a2_failure_in_staged_verification_publishes_nothing(restore_setup, monkeypatch):
    set_dir, parent, set_before, parent_before = restore_setup
    real_check, calls = recovery._check_layout, {"n": 0}

    def fail_on_staged_check(root, database_name, manifest):
        calls["n"] += 1
        if database_name == recovery.RESTORED_DATABASE_NAME:
            raise RecoveryError("simulated_staged_check_failure")
        return real_check(root, database_name, manifest)

    monkeypatch.setattr(recovery, "_check_layout", fail_on_staged_check)
    with pytest.raises(RecoveryError) as failure:
        restore_recovery_set(set_dir, parent / "restored")
    assert failure.value.code == "simulated_staged_check_failure" and calls["n"] == 2
    assert not (parent / "restored").exists() and leftovers(parent, ".restore-") == []
    assert inventory(parent) == parent_before and inventory(set_dir) == set_before
    monkeypatch.undo()
    assert verify_recovery_set(set_dir)["status"] == "verified"


@pytest.mark.parametrize("pre_existing_empty_target", [False, True])
def test_a3_failed_publication_reports_failure_and_leaves_target_as_it_was(restore_setup, monkeypatch, pre_existing_empty_target):
    set_dir, parent, set_before, _ = restore_setup
    target = parent / "restored"
    if pre_existing_empty_target:
        target.mkdir()
    real_rename = recovery.os.rename

    def failing_publish(src, dst):
        if Path(dst) == target:
            raise OSError("simulated publication failure")
        return real_rename(src, dst)

    monkeypatch.setattr(recovery.os, "rename", failing_publish)
    with pytest.raises(OSError):
        restore_recovery_set(set_dir, target)
    monkeypatch.undo()
    if pre_existing_empty_target:
        assert target.is_dir() and list(target.iterdir()) == []  # the user's empty folder is still there
    else:
        assert not target.exists()
    assert leftovers(parent, ".restore-") == []
    assert inventory(set_dir) == set_before


def test_a4_cleanup_failure_is_reported_without_masking_the_cause(restore_setup, monkeypatch):
    set_dir, parent, set_before, parent_before = restore_setup
    monkeypatch.setattr(recovery, "_copy_verified", lambda src, dst, digest: (_ for _ in ()).throw(RecoveryError("simulated_copy_failure")))
    monkeypatch.setattr(recovery.shutil, "rmtree", fake_rmtree_that_cannot_delete)
    with pytest.raises(RecoveryError) as failure:
        restore_recovery_set(set_dir, parent / "restored")
    monkeypatch.undo()
    assert failure.value.code == "simulated_copy_failure"  # the primary failure is what the caller sees
    assert getattr(failure.value, "cleanup_incomplete", False) is True
    assert any("cleanup_incomplete" in note for note in getattr(failure.value, "__notes__", []))
    assert str(parent) not in " ".join(getattr(failure.value, "__notes__", []))
    left = leftovers(parent, ".restore-")
    assert len(left) == 1 and not (parent / "restored").exists()
    with pytest.raises(RecoveryError) as not_a_set:
        verify_recovery_set(left[0])
    assert not_a_set.value.code == "staging_directory"
    assert inventory(parent / "unrelated") == {"sentinel.txt": parent_before["unrelated/sentinel.txt"]}
    assert inventory(set_dir) == set_before
    shutil.rmtree(left[0])  # test-owned leftover


def test_a4_leftover_creation_staging_is_never_accepted_as_a_recovery_set(app, monkeypatch):
    real_check = recovery._check_layout

    def fail_self_check(root, database_name, manifest):
        raise RecoveryError("simulated_self_check_failure")

    monkeypatch.setattr(recovery, "_check_layout", fail_self_check)
    monkeypatch.setattr(recovery.shutil, "rmtree", fake_rmtree_that_cannot_delete)
    with pytest.raises(RecoveryError) as failure:
        create_recovery_set(app["db"], app["evidence"], app["tmp"] / "sets", "safety")
    monkeypatch.undo()
    assert failure.value.code == "simulated_self_check_failure" and failure.value.cleanup_incomplete is True
    left = leftovers(app["tmp"] / "sets", ".partial-")
    assert len(left) == 1 and (left[0] / "manifest.json").exists()  # complete-looking, but still staging
    with pytest.raises(RecoveryError) as staging:
        verify_recovery_set(left[0])
    assert staging.value.code == "staging_directory"
    with pytest.raises(RecoveryError) as as_source:
        restore_recovery_set(left[0], app["tmp"] / "restored")
    assert as_source.value.code == "staging_directory" and not (app["tmp"] / "restored").exists()
    assert real_check is recovery._check_layout
    shutil.rmtree(left[0])


def test_a5_retry_after_failure_succeeds_once_and_never_overwrites(restore_setup, monkeypatch):
    set_dir, parent, _, _ = restore_setup
    monkeypatch.setattr(recovery, "_copy_verified", lambda src, dst, digest: (_ for _ in ()).throw(OSError("simulated")))
    with pytest.raises(OSError):
        restore_recovery_set(set_dir, parent / "restored")
    monkeypatch.undo()
    assert restore_recovery_set(set_dir, parent / "restored")["status"] == "restored"
    restored = inventory(parent / "restored")
    with pytest.raises(RecoveryError) as again:
        restore_recovery_set(set_dir, parent / "restored")
    assert again.value.code == "target_not_empty"
    assert inventory(parent / "restored") == restored


# --- Check B: recovery-set destination collisions -------------------------------------------------

def test_b1_existing_recovery_set_is_never_overwritten(app, monkeypatch):
    original = make_set(app, monkeypatch=monkeypatch)
    before = inventory(original)
    with pytest.raises(FileExistsError):
        create_recovery_set(app["db"], app["evidence"], app["tmp"] / "sets", "safety")
    assert inventory(original) == before
    assert verify_recovery_set(original)["status"] == "verified"
    assert leftovers(app["tmp"] / "sets", ".partial-") == []


def test_b2_existing_destination_with_unrelated_content_is_untouched(app, monkeypatch):
    destination = app["tmp"] / "sets" / "fixed-set"
    (destination / "nested").mkdir(parents=True)
    (destination / "sentinel.txt").write_bytes(b"sentinel")
    (destination / "nested" / "other.bin").write_bytes(b"\x00\x01")
    before = inventory(destination)
    monkeypatch.setattr(recovery, "_set_name", lambda label: "fixed-set")
    with pytest.raises(FileExistsError):
        create_recovery_set(app["db"], app["evidence"], app["tmp"] / "sets", "safety")
    assert inventory(destination) == before
    assert sorted(p.name for p in (app["tmp"] / "sets").iterdir()) == ["fixed-set"]


def test_b3_destination_appearing_at_publication_is_not_replaced(app, monkeypatch):
    monkeypatch.setattr(recovery, "_set_name", lambda label: "fixed-set")
    destination = app["tmp"] / "sets" / "fixed-set"
    real_rename = recovery.os.rename

    def racing_rename(src, dst):
        if Path(dst) == destination:
            destination.mkdir()
            (destination / "sentinel.txt").write_bytes(b"created by someone else")
        return real_rename(src, dst)

    monkeypatch.setattr(recovery.os, "rename", racing_rename)
    with pytest.raises(OSError):
        create_recovery_set(app["db"], app["evidence"], app["tmp"] / "sets", "safety")
    monkeypatch.undo()
    assert inventory(destination) == {"sentinel.txt": hashlib.sha256(b"created by someone else").hexdigest()}
    assert leftovers(app["tmp"] / "sets", ".partial-") == []


def test_b4_destination_that_is_a_file_is_refused_unchanged(app, monkeypatch):
    sets = app["tmp"] / "sets"
    sets.mkdir()
    (sets / "fixed-set").write_bytes(b"a regular file")
    monkeypatch.setattr(recovery, "_set_name", lambda label: "fixed-set")
    with pytest.raises(FileExistsError):
        create_recovery_set(app["db"], app["evidence"], sets, "safety")
    assert (sets / "fixed-set").read_bytes() == b"a regular file"
    assert sorted(p.name for p in sets.iterdir()) == ["fixed-set"]

    parent_file = app["tmp"] / "not-a-folder"
    parent_file.write_bytes(b"blocks the destination folder")
    with pytest.raises(OSError):
        create_recovery_set(app["db"], app["evidence"], parent_file, "safety")
    assert parent_file.read_bytes() == b"blocks the destination folder"


def test_b4_restore_target_that_is_a_file_is_refused_unchanged(restore_setup):
    set_dir, parent, _, _ = restore_setup
    (parent / "restored").write_bytes(b"a regular file")
    with pytest.raises(RecoveryError) as refused:
        restore_recovery_set(set_dir, parent / "restored")
    assert refused.value.code == "target_not_empty"
    assert (parent / "restored").read_bytes() == b"a regular file"
