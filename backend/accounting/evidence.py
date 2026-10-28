"""Verified copies of original import files, kept as evidence in an application-owned directory.

Layout: ``<evidence root>/<scope_id>/<document_id>.evidence``. Both parts are internal identifiers (never a
user-supplied file name), and the expected SHA-256 is the scope-owned ``source_documents.sha256``, so the
document row is the stable link and no extra schema is needed.

Consistency with SQLite: a file copy cannot share a transaction with the database. Evidence is therefore
written first, from the hash-verified bytes about to be parsed, into a unique temporary file that is
flushed, synced and re-hashed, then hard-linked into place (which fails rather than overwrite). The final
path only ever holds complete, verified bytes. If the database work that follows fails or the process
stops, the evidence stays and a retry re-verifies and reuses it. Existing evidence is never overwritten
or deleted; a mismatching file is reported as an integrity failure for manual review.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from accounting.backup import database_file

_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")

EVIDENCE_MESSAGES = {
    "evidence_dir_unavailable": "The evidence folder could not be prepared; retry is available.",
    "evidence_write_failed": "A verified copy of the original file could not be saved; retry is available.",
    "evidence_integrity_failed": "The saved copy of the original file did not match it; the file needs review.",
    "evidence_identifier_invalid": "The original file could not be stored safely.",
    "evidence_missing": "The saved copy of the original file is missing.",
    "evidence_unreadable": "The saved copy of the original file could not be read.",
}


class EvidenceError(RuntimeError):
    """Evidence could not be preserved or verified. ``code`` is a key of EVIDENCE_MESSAGES."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def evidence_root(connection: sqlite3.Connection) -> Path:
    """The configured evidence directory, or ``evidence`` beside the database file."""
    if value := os.environ.get("ACCOUNTING_EVIDENCE_DIR"):
        return Path(value).expanduser()
    database = database_file(connection)
    if database is None:
        raise EvidenceError("evidence_dir_unavailable")
    return database.parent / "evidence"


def evidence_path(root: Path, scope_id: str, document_id: str) -> Path:
    if not (_SAFE_ID.fullmatch(scope_id or "") and _SAFE_ID.fullmatch(document_id or "")):
        raise EvidenceError("evidence_identifier_invalid")
    path = Path(root) / scope_id / f"{document_id}.evidence"
    if not path.resolve().is_relative_to(Path(root).resolve()):
        raise EvidenceError("evidence_identifier_invalid")
    return path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_temp(path: Path, data: bytes) -> None:
    with open(path, "xb") as handle:  # exclusive create
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def preserve_evidence(root: Path, scope_id: str, document_id: str, data: bytes, sha256: str) -> str:
    """Make sure verified evidence for the document exists. Returns ``written`` or ``verified_existing``."""
    final = evidence_path(root, scope_id, document_id)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise EvidenceError("evidence_integrity_failed")
    try:
        final.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise EvidenceError("evidence_dir_unavailable") from exc
    if final.exists():
        return _existing(final, sha256)
    temp = final.with_name(f".{document_id}.{uuid.uuid4().hex}.partial")
    try:
        _write_temp(temp, data)
        if _sha256_file(temp) != sha256:
            raise EvidenceError("evidence_integrity_failed")
        try:
            os.link(temp, final)  # atomic, and fails instead of replacing an existing file
        except FileExistsError:
            return _existing(final, sha256)
    except OSError as exc:
        raise EvidenceError("evidence_write_failed") from exc
    finally:
        try:
            temp.unlink(missing_ok=True)  # only this attempt's own temporary file
        except OSError:
            pass
    return "written"


def _existing(final: Path, sha256: str) -> str:
    try:
        matches = _sha256_file(final) == sha256
    except OSError as exc:
        raise EvidenceError("evidence_write_failed") from exc
    if not matches:
        raise EvidenceError("evidence_integrity_failed")
    return "verified_existing"


def verify_evidence(root: Path, scope_id: str, document_id: str, sha256: str) -> None:
    """Check the evidence file itself, read-only: present now, at its canonical path, and matching ``sha256``.

    The path comes only from internal identifiers. A symbolic link or junction anywhere between the evidence
    root and the file is rejected, even when it leads to the right bytes. Raises EvidenceError; never repairs.
    """
    path = evidence_path(root, scope_id, document_id)
    expected = Path(root).resolve() / scope_id / f"{document_id}.evidence"
    try:
        if path.is_symlink() or path.parent.is_symlink() or path.parent.is_junction() or path.resolve() != expected:
            raise EvidenceError("evidence_identifier_invalid")
        if not path.is_file():
            raise EvidenceError("evidence_missing")
        if _sha256_file(path) != sha256:
            raise EvidenceError("evidence_integrity_failed")
    except OSError as exc:
        raise EvidenceError("evidence_unreadable") from exc


def evidence_status(connection: sqlite3.Connection, root: Path, scope_id: str, document_id: str) -> dict[str, Any]:
    """State of a document's evidence, resolved only within ``scope_id``. Never returns a path."""
    from accounting.imports import NOT_FOUND, ImportErrorDetail

    row = connection.execute(
        "SELECT sha256 FROM source_documents WHERE id = ? AND scope_id = ?", (document_id, scope_id)
    ).fetchone()
    if row is None:
        raise ImportErrorDetail(NOT_FOUND)
    path = evidence_path(root, scope_id, document_id)
    if not path.is_file():
        status = "missing"
    else:
        status = "verified" if _sha256_file(path) == row[0] else "mismatch"
    return {"document_id": document_id, "status": status}
