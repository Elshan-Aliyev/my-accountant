"""Recovery sets: a database snapshot together with the import evidence it references.

Layout of a recovery set directory (all paths fixed by the format, never taken from user input)::

    database.sqlite3                                   SQLite backup-API snapshot
    evidence/<scope_id>/<document_id>.evidence         verified copy for each document that has one
    manifest.json                                      written last; describes and hashes everything

Consistency model. SQLite and the filesystem cannot share a transaction, so a set is built in this order:
the database is snapshotted first, and the evidence inventory is read from that snapshot copy, not from
the live database. Evidence files are never overwritten once linked, and a document's ``sha256`` and
``scope_id`` cannot change, so a live evidence file whose bytes match the snapshot's hash is exactly the
evidence the snapshot refers to. Documents created after the snapshot are simply not in its inventory.
Documents with a committed ``import_evidence_preserved`` event must have matching evidence; any other
document (imported before evidence existed, or whose copy failed) is listed explicitly under
``documents_without_evidence`` instead of being dropped silently.

A set is assembled in a uniquely named ``.partial-*`` directory, verified independently, and only then
renamed to its final name. A directory without a verified manifest, or with a ``.partial-``/``.restore-``
name, is never a recovery set.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from accounting.backup import BackupVerificationError, _snapshot_database, _verify_backup
from accounting.evidence import _SAFE_ID, evidence_path

FORMAT = "accounting-intelligence-recovery-set"
FORMAT_VERSION = 1
DATABASE_NAME = "database.sqlite3"
MANIFEST_NAME = "manifest.json"
RESTORED_DATABASE_NAME = "accounting.sqlite3"  # the app's own database file name


class RecoveryError(RuntimeError):
    """A recovery set could not be created, verified or restored. ``code`` is safe to show or log."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _set_name(label: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"recovery-{label}-{stamp}"


def _canonical_evidence(scope_id: str, document_id: str) -> str:
    if not (_SAFE_ID.fullmatch(scope_id or "") and _SAFE_ID.fullmatch(document_id or "")):
        raise RecoveryError("unsafe_path")
    return f"evidence/{scope_id}/{document_id}.evidence"


def _read_evidence(path: Path) -> bytes:
    return path.read_bytes()


def _write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "xb") as handle:  # exclusive: never replaces anything
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def _copy_verified(source: Path, target: Path, expected_sha256: str) -> int:
    """Copy one artifact into a new file and prove the copy has the expected hash. Returns its size."""
    data = source.read_bytes()
    if _sha256_bytes(data) != expected_sha256:
        raise RecoveryError("evidence_mismatch")
    _write_new(target, data)
    if _sha256_bytes(target.read_bytes()) != expected_sha256:
        raise RecoveryError("copy_mismatch")
    return len(data)


_STAGING_MARKERS = (".partial-", ".restore-")


def _discard_staging(staging: Path, error: BaseException) -> None:
    """Remove this attempt's own staging directory without hiding the error that caused the removal.

    If removal fails, the original error still propagates; it is marked ``cleanup_incomplete`` (with a
    path-free note), and the leftover keeps its ``.partial-``/``.restore-`` name, which every reader rejects.
    """
    try:
        shutil.rmtree(staging)
    except FileNotFoundError:
        pass
    except OSError:
        error.cleanup_incomplete = True  # type: ignore[attr-defined]
        error.add_note("cleanup_incomplete: an incomplete staging directory was left behind and is not a recovery set")


def _write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    with open(path, "x", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=1, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())


def _documents(database: Path) -> list[tuple[str, str, str, bool]]:
    """(document_id, scope_id, sha256, evidence_required) for every document in a database file."""
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        # Before migration 3, documents had no scope column (and no evidence existed); their scope is their batch's.
        scoped = "scope_id" in {row[1] for row in connection.execute("PRAGMA table_info(source_documents)")}
        scope = "d.scope_id" if scoped else (
            "COALESCE((SELECT b.scope_id FROM import_batch_files f JOIN import_batches b ON b.id = f.batch_id "
            "WHERE f.document_id = d.id ORDER BY f.rowid LIMIT 1), 'unscoped')")
        return [(row[0], row[1], row[2], bool(row[3])) for row in connection.execute(
            f"SELECT d.id, {scope} AS scope_id, d.sha256, EXISTS (SELECT 1 FROM audit_events e "
            "WHERE e.action = 'import_evidence_preserved' AND e.entity_id = d.id) "
            "FROM source_documents d ORDER BY scope_id, d.id")]
    except sqlite3.DatabaseError as exc:
        raise RecoveryError("database_unreadable") from exc
    finally:
        connection.close()


def _files_in(root: Path) -> set[str]:
    """Relative POSIX paths of every file under ``root``; any link or special entry is unsafe."""
    files: set[str] = set()
    for current, directories, names in os.walk(root, followlinks=False):
        here = Path(current)
        for name in directories + names:
            entry = here / name
            junction = getattr(entry, "is_junction", lambda: False)()
            if entry.is_symlink() or junction or not (entry.is_dir() or entry.is_file()):
                raise RecoveryError("unsafe_entry")
        files.update((here / name).relative_to(root).as_posix() for name in names)
    return files


def _check_layout(root: Path, database_name: str, manifest: dict[str, Any]) -> None:
    """Prove that ``root`` holds exactly the manifest's database and evidence, consistent with each other."""
    database = manifest["database"]
    db_path = root / database_name
    if not db_path.is_file():
        raise RecoveryError("artifact_missing")
    if db_path.stat().st_size != database["size"] or _sha256_bytes(db_path.read_bytes()) != database["sha256"]:
        raise RecoveryError("database_mismatch")
    try:
        _verify_backup(db_path, {"table_counts": database["table_counts"], "schema_versions": database["schema_versions"],
                                 "schema_fingerprint": database["schema_fingerprint"]})
    except BackupVerificationError as exc:
        code = "manifest_mismatch" if exc.code in {"schema_mismatch", "counts_mismatch"} else exc.code
        raise RecoveryError(f"database_{code}") from exc

    documents = {doc_id: (scope, digest, required) for doc_id, scope, digest, required in _documents(db_path)}
    listed: set[str] = set()
    for entry in manifest["evidence"]:
        doc_id = entry["document_id"]
        if doc_id not in documents:
            raise RecoveryError("inventory_mismatch")
        scope, digest, _ = documents[doc_id]
        if entry["scope_id"] != scope:
            raise RecoveryError("scope_mismatch")
        if entry["sha256"] != digest:
            raise RecoveryError("evidence_mismatch")
        path = root / entry["path"]
        if not path.is_file():
            raise RecoveryError("artifact_missing")
        data = path.read_bytes()
        if len(data) != entry["size"] or _sha256_bytes(data) != digest:
            raise RecoveryError("evidence_mismatch")
        listed.add(doc_id)
    for item in manifest["documents_without_evidence"]:
        doc_id = item.get("document_id")
        if doc_id not in documents or doc_id in listed or item.get("scope_id") != documents[doc_id][0]:
            raise RecoveryError("inventory_mismatch")
        if documents[doc_id][2]:
            raise RecoveryError("evidence_missing")  # this document's evidence was committed as preserved
        listed.add(doc_id)
    if listed != set(documents):
        raise RecoveryError("inventory_mismatch")


def _load_manifest(set_dir: Path) -> dict[str, Any]:
    try:
        manifest = json.loads((set_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RecoveryError("manifest_missing") from exc
    except (OSError, ValueError) as exc:
        raise RecoveryError("manifest_unreadable") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT or manifest.get("format_version") != FORMAT_VERSION:
        raise RecoveryError("format_unsupported")
    try:
        if manifest["database"]["path"] != DATABASE_NAME:
            raise RecoveryError("unsafe_path")
        entries = manifest["evidence"]
        without = manifest["documents_without_evidence"]
        if not isinstance(entries, list) or not isinstance(without, list):
            raise RecoveryError("manifest_unreadable")
        documents, paths = set(), set()
        for entry in entries:
            path = entry["path"]
            if (PurePosixPath(path).is_absolute() or ":" in path or "\\" in path
                    or path != _canonical_evidence(entry["scope_id"], entry["document_id"])):
                raise RecoveryError("unsafe_path")
            if entry["document_id"] in documents or path in paths:
                raise RecoveryError("duplicate_artifact")
            documents.add(entry["document_id"])
            paths.add(path)
        if manifest["evidence_count"] != len(entries):
            raise RecoveryError("evidence_count_mismatch")
    except (KeyError, TypeError) as exc:
        raise RecoveryError("manifest_unreadable") from exc
    return manifest


def verify_recovery_set(set_dir: str | Path) -> dict[str, Any]:
    """Independently verify every artifact of a recovery set. Raises RecoveryError with a safe code.

    A staging directory left by an interrupted create or restore is never a recovery set, even when its
    contents happen to be complete.
    """
    if any(marker in Path(set_dir).name for marker in _STAGING_MARKERS):
        raise RecoveryError("staging_directory")
    return _verify(Path(set_dir))


def _verify(set_dir: Path) -> dict[str, Any]:
    if set_dir.is_symlink() or getattr(set_dir, "is_junction", lambda: False)():
        raise RecoveryError("unsafe_entry")
    if not set_dir.is_dir():
        raise RecoveryError("set_missing")
    files = _files_in(set_dir)
    manifest = _load_manifest(set_dir)
    expected = {MANIFEST_NAME, DATABASE_NAME} | {entry["path"] for entry in manifest["evidence"]}
    if expected - files:
        raise RecoveryError("artifact_missing")
    if files - expected:
        raise RecoveryError("unexpected_artifact")
    _check_layout(set_dir, DATABASE_NAME, manifest)
    return {"status": "verified", "format_version": FORMAT_VERSION, "evidence_count": manifest["evidence_count"],
            "documents_without_evidence": len(manifest["documents_without_evidence"]),
            "schema_versions": manifest["database"]["schema_versions"]}


def create_recovery_set(database_path: str | Path, evidence_dir: str | Path, destination_dir: str | Path,
                        label: str = "manual") -> dict[str, Any]:
    """Create a verified recovery set in a new directory under ``destination_dir``; returns its manifest.

    Reads the source database through a read-only connection and never modifies it or its evidence.
    """
    database_path, evidence_dir = Path(database_path), Path(evidence_dir)
    if not database_path.is_file():
        raise RecoveryError("source_missing")
    if not _SAFE_ID.fullmatch(label or ""):
        raise RecoveryError("unsafe_path")
    destination = Path(destination_dir)
    destination.mkdir(parents=True, exist_ok=True)
    name = _set_name(label)
    final = destination / name
    if final.exists():
        raise FileExistsError(name)
    staging = destination / f".{name}.partial-{uuid.uuid4().hex}"
    staging.mkdir()  # new and unique: the only directory this call may remove
    try:
        source = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
        try:
            database = _snapshot_database(source, staging / DATABASE_NAME)
        except BackupVerificationError as exc:
            raise RecoveryError(f"database_{exc.code}") from exc
        finally:
            source.close()
        snapshot = staging / DATABASE_NAME
        entries: list[dict[str, Any]] = []
        without: list[dict[str, str]] = []
        for doc_id, scope_id, digest, required in _documents(snapshot):
            relative = _canonical_evidence(scope_id, doc_id)
            try:
                data = _read_evidence(evidence_path(evidence_dir, scope_id, doc_id))
            except FileNotFoundError:
                if required:
                    raise RecoveryError("evidence_missing")
                without.append({"document_id": doc_id, "scope_id": scope_id, "reason": "not_captured"})
                continue
            except OSError as exc:
                raise RecoveryError("evidence_unreadable") from exc
            if _sha256_bytes(data) != digest:
                if required:
                    raise RecoveryError("evidence_mismatch")
                without.append({"document_id": doc_id, "scope_id": scope_id, "reason": "unverified"})
                continue
            _write_new(staging / relative, data)
            if _sha256_bytes((staging / relative).read_bytes()) != digest:
                raise RecoveryError("copy_mismatch")
            entries.append({"document_id": doc_id, "scope_id": scope_id, "sha256": digest, "size": len(data),
                            "path": relative, "required": required})
        manifest = {
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "kind": "recovery_set",
            "status": "verified",
            "label": label,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "database": {"path": DATABASE_NAME, "size": snapshot.stat().st_size,
                         "sha256": _sha256_bytes(snapshot.read_bytes()), **database},
            "evidence_count": len(entries),
            "evidence": entries,
            "documents_without_evidence": without,
        }
        _write_manifest(staging / MANIFEST_NAME, manifest)
        _verify(staging)  # independent check of everything just written
        if final.exists():
            raise FileExistsError(name)
        os.rename(staging, final)  # publish only a verified set; on Windows this never replaces a destination
    except BaseException as error:
        _discard_staging(staging, error)
        raise
    return manifest | {"set_name": name}


def restore_recovery_set(set_dir: str | Path, target_dir: str | Path) -> dict[str, Any]:
    """Restore a verified set into a new or empty ``target_dir`` laid out like the app's data folder.

    The target receives ``accounting.sqlite3`` and ``evidence/``. Nothing is written to the target until the
    whole set has been verified; the restore is assembled and re-verified in a sibling staging directory and
    only then renamed into place. The running application is never switched to the restored data.
    """
    set_dir, target = Path(set_dir), Path(target_dir)
    verify_recovery_set(set_dir)
    resolved_set, resolved_target = set_dir.resolve(), target.resolve()
    if (resolved_target == resolved_set or resolved_set in resolved_target.parents
            or resolved_target in resolved_set.parents):
        raise RecoveryError("target_overlaps_set")
    if target.is_symlink() or getattr(target, "is_junction", lambda: False)():
        raise RecoveryError("unsafe_entry")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise RecoveryError("target_not_empty")
    manifest = _load_manifest(set_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.parent / f".{target.name}.restore-{uuid.uuid4().hex}"
    staging.mkdir()  # new and unique: the only directory this call may remove
    removed_empty_target = False
    try:
        _copy_verified(set_dir / DATABASE_NAME, staging / RESTORED_DATABASE_NAME, manifest["database"]["sha256"])
        for entry in manifest["evidence"]:
            _copy_verified(set_dir / entry["path"], staging / entry["path"], entry["sha256"])
        expected = {RESTORED_DATABASE_NAME} | {entry["path"] for entry in manifest["evidence"]}
        if _files_in(staging) != expected:
            raise RecoveryError("restore_incomplete")
        _check_layout(staging, RESTORED_DATABASE_NAME, manifest)
        if target.exists():
            if any(target.iterdir()):
                raise RecoveryError("target_not_empty")
            target.rmdir()  # empty, checked just above
            removed_empty_target = True
        os.rename(staging, target)
    except BaseException as error:
        if removed_empty_target and not target.exists():
            try:
                target.mkdir()  # put back the empty folder the caller provided
            except OSError:
                pass
        _discard_staging(staging, error)
        raise
    return {"status": "restored", "evidence_count": manifest["evidence_count"],
            "documents_without_evidence": len(manifest["documents_without_evidence"]),
            "schema_versions": manifest["database"]["schema_versions"]}
