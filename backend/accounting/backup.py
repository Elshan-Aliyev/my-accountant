"""Verified SQLite backups: used before schema migrations and available to other internal callers.

A backup counts as verified only when the copy has been opened independently and has passed every check
in ``_verify_backup`` and its manifest has been written. Nothing here deletes or prunes existing backups.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MANIFEST_VERSION = 1


class BackupVerificationError(RuntimeError):
    """A backup could not be shown to be a complete, readable copy. ``code`` is safe to show or log."""

    def __init__(self, code: str, detail: str | None = None):
        super().__init__(detail or code)
        self.code = code


def database_file(connection: sqlite3.Connection) -> Path | None:
    """Return the main database file path, or None for in-memory and temporary databases."""
    for _, name, filename in connection.execute("PRAGMA database_list"):
        if name == "main":
            return Path(filename) if filename else None
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _backup_name(source: Path, label: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{source.stem}-{label}-{stamp}.sqlite3"


def _table_counts(connection: sqlite3.Connection) -> dict[str, int]:
    tables = [row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in tables}


def _schema_versions(connection: sqlite3.Connection) -> list[int]:
    return [row[0] for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")]


def _schema_fingerprint(connection: sqlite3.Connection) -> str:
    """Hash of every table, index and trigger definition, so a backup's schema can be compared exactly."""
    rows = connection.execute(
        "SELECT type, name, tbl_name, COALESCE(sql, '') FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name")
    return hashlib.sha256(json.dumps([list(row) for row in rows]).encode("utf-8")).hexdigest()


def _state(connection: sqlite3.Connection) -> dict[str, Any]:
    return {"table_counts": _table_counts(connection), "schema_versions": _schema_versions(connection),
            "schema_fingerprint": _schema_fingerprint(connection)}


def _verify_backup(backup_path: Path, expected: dict[str, Any]) -> dict[str, Any]:
    """Open the backup independently and prove it is intact and matches ``expected`` state."""
    if not backup_path.is_file():
        raise BackupVerificationError("backup_missing")
    try:
        check = sqlite3.connect(f"file:{backup_path.as_posix()}?mode=ro", uri=True)
        try:
            integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
            violations = check.execute("PRAGMA foreign_key_check").fetchall()
            actual = _state(check)
        finally:
            check.close()
    except sqlite3.DatabaseError as exc:
        raise BackupVerificationError("backup_unreadable") from exc
    if integrity != "ok":
        raise BackupVerificationError("integrity_failed")
    if violations:
        raise BackupVerificationError("foreign_key_violations", f"backup has {len(violations)} foreign-key violations")
    if actual["schema_versions"] != expected["schema_versions"] or actual["schema_fingerprint"] != expected["schema_fingerprint"]:
        raise BackupVerificationError("schema_mismatch", "backup schema differs from the expected schema")
    if actual["table_counts"] != expected["table_counts"]:
        raise BackupVerificationError("counts_mismatch", "backup row counts differ from the expected counts")
    return {"integrity_check": integrity, "foreign_key_violations": 0, **actual}


def _snapshot_database(connection: sqlite3.Connection, target: Path) -> dict[str, Any]:
    """Copy the database into the new file ``target`` with SQLite's backup API and verify the copy.

    ``target`` is created exclusively (FileExistsError if present) and removed again if the copy or its
    verification fails, so only a file this call created is ever deleted.
    """
    if connection.in_transaction:
        raise BackupVerificationError("uncommitted_changes", "cannot back up a database with uncommitted changes")
    os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    try:
        expected = _state(connection)
        copy = sqlite3.connect(target)
        try:
            connection.backup(copy)
        finally:
            copy.close()
        return _verify_backup(target, expected)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def create_verified_backup(connection: sqlite3.Connection, backup_dir: Path, label: str) -> dict[str, Any]:
    """Copy the database with SQLite's backup API, verify the copy, and write a manifest beside it.

    Raises before returning if the copy cannot be made or verified, and then removes only the file this
    call created. Never overwrites an existing file. A backup file without its manifest is unverified.
    The caller must hold the database's single-writer lock (the service's instance lock) so the source
    cannot change between the state snapshot and the copy.
    """
    source = database_file(connection)
    if source is None:
        raise BackupVerificationError("in_memory_database", "an in-memory database cannot be backed up")
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / _backup_name(source, label)
    manifest_path = backup_path.with_suffix(".json")
    if manifest_path.exists():
        raise FileExistsError(manifest_path.name)
    source_hash = _sha256(source)
    verification = _snapshot_database(connection, backup_path)  # raises FileExistsError; never overwrites
    try:
        manifest = {
            "manifest_version": MANIFEST_VERSION,
            "status": "verified",
            # A database-only safety copy: it does not contain imported-file evidence and cannot restore
            # the whole application. Full recovery uses accounting.recovery recovery sets.
            "kind": "database_only",
            "includes_evidence": False,
            "label": label,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source_path": str(source),
            "source_size": source.stat().st_size,
            "source_sha256": source_hash,
            "source_schema_versions": verification["schema_versions"],  # verification requires source == backup
            "backup_file": backup_path.name,
            "backup_path": str(backup_path),
            "backup_size": backup_path.stat().st_size,
            "backup_sha256": _sha256(backup_path),
            "backup_schema_versions": verification["schema_versions"],
            **verification,
        }
        with manifest_path.open("x", encoding="utf-8") as handle:  # exclusive: never replaces a manifest
            json.dump(manifest, handle, indent=1)
    except BaseException:
        # Only the file created by this call (exclusive create above) is removed; nothing pre-existing.
        backup_path.unlink(missing_ok=True)
        raise
    return manifest


def backup_database(database_path: str | Path, backup_dir: str | Path, label: str = "manual") -> dict[str, Any]:
    """Back up a database file through a read-only connection and return its verified manifest."""
    path = Path(database_path)
    if not path.is_file():
        raise BackupVerificationError("source_missing")
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        return create_verified_backup(connection, Path(backup_dir), label)
    finally:
        connection.close()


def verify_backup(backup_path: str | Path, manifest_path: str | Path | None = None) -> dict[str, Any]:
    """Independently re-verify an existing backup against its manifest. Raises BackupVerificationError."""
    backup_path = Path(backup_path)
    if not backup_path.is_file():
        raise BackupVerificationError("backup_missing")
    manifest_path = Path(manifest_path) if manifest_path else backup_path.with_suffix(".json")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise BackupVerificationError("manifest_missing") from exc
    except (OSError, ValueError) as exc:
        raise BackupVerificationError("manifest_unreadable") from exc
    try:
        if Path(manifest["source_path"]).resolve() == backup_path.resolve():
            raise BackupVerificationError("not_distinct", "the file is the backed-up database, not a backup of it")
        if (Path(manifest["backup_path"]).resolve() != backup_path.resolve()
                or manifest["backup_size"] != backup_path.stat().st_size
                or manifest["backup_sha256"] != _sha256(backup_path)):
            raise BackupVerificationError("manifest_mismatch", "the backup file does not match its manifest")
        expected = {"table_counts": manifest["table_counts"], "schema_versions": manifest["backup_schema_versions"],
                    "schema_fingerprint": manifest["schema_fingerprint"]}
    except KeyError as exc:
        raise BackupVerificationError("manifest_unreadable") from exc
    try:
        verification = _verify_backup(backup_path, expected)
    except BackupVerificationError as exc:
        if exc.code in {"schema_mismatch", "counts_mismatch"}:
            raise BackupVerificationError("manifest_mismatch", "the backup contents do not match its manifest") from exc
        raise
    return {"status": "verified", "backup_file": backup_path.name, **verification}
