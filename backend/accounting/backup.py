"""Verified SQLite backups taken before schema migrations."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class BackupVerificationError(RuntimeError):
    """A backup could not be shown to be a complete, readable copy."""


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


def _verify_backup(backup_path: Path, expected_counts: dict[str, int], expected_versions: list[int]) -> dict[str, Any]:
    """Open the backup independently and prove it is intact and complete."""
    check = sqlite3.connect(f"file:{backup_path.as_posix()}?mode=ro", uri=True)
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
        violations = check.execute("PRAGMA foreign_key_check").fetchall()
        counts = _table_counts(check)
        versions = _schema_versions(check)
    finally:
        check.close()
    if integrity != "ok":
        raise BackupVerificationError(f"backup integrity_check returned {integrity!r}")
    if violations:
        raise BackupVerificationError(f"backup has {len(violations)} foreign-key violations")
    if counts != expected_counts or versions != expected_versions:
        raise BackupVerificationError("backup row counts or schema versions differ from the source")
    return {"integrity_check": integrity, "foreign_key_violations": 0, "table_counts": counts, "schema_versions": versions}


def create_verified_backup(connection: sqlite3.Connection, backup_dir: Path, label: str) -> dict[str, Any]:
    """Copy the database with SQLite's backup API, verify the copy, and write a manifest beside it.

    Raises before returning if the copy cannot be made or verified. Never overwrites an existing file.
    A backup file without its manifest is unverified.
    """
    source = database_file(connection)
    if source is None:
        raise BackupVerificationError("an in-memory database cannot be backed up before migration")
    if connection.in_transaction:
        raise BackupVerificationError("cannot back up a database with uncommitted changes")
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / _backup_name(source, label)
    os.close(os.open(backup_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))  # raises FileExistsError

    counts = _table_counts(connection)
    versions = _schema_versions(connection)
    source_hash = _sha256(source)
    target = sqlite3.connect(backup_path)
    try:
        connection.backup(target)
    finally:
        target.close()
    verification = _verify_backup(backup_path, counts, versions)
    manifest = {
        "label": label,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_path": str(source),
        "source_size": source.stat().st_size,
        "source_sha256": source_hash,
        "backup_path": str(backup_path),
        "backup_size": backup_path.stat().st_size,
        "backup_sha256": _sha256(backup_path),
        **verification,
    }
    backup_path.with_suffix(".json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest
