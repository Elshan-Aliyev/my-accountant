"""Structured logs for the local backend: one JSON object per line in a small rotating file beside the database.

Privacy rule: a log line never carries financial content. Requests are logged by their route template
("/scopes/{scope_id}/register"), never the concrete path or query string (a register search is statement text).
Errors are logged by exception type and stack frames, never the message (a parse error can quote a statement line).
"""
from __future__ import annotations

import json
import logging
import time
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

LOGGER_NAME = "accounting"
MAX_BYTES, BACKUPS = 1_000_000, 4

log = logging.getLogger(LOGGER_NAME)


class JsonLines(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
                                 "level": record.levelname.lower(), "event": record.getMessage()}
        entry.update(getattr(record, "fields", {}))
        if record.exc_info and record.exc_info[0] is not None:
            kind, _, tb = record.exc_info
            entry["error"] = kind.__name__
            entry["stack"] = [f"{frame.filename.rsplit('accounting', 1)[-1]}:{frame.lineno} {frame.name}" for frame in traceback.extract_tb(tb)]
        return json.dumps(entry, ensure_ascii=False)


def configure(directory: Path, level: int = logging.INFO) -> Path:
    """Send the backend's logs to ``directory/backend.log`` (rotating); returns the file path. Safe to call twice."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "backend.log"
    for handler in list(log.handlers):
        if getattr(handler, "_accounting", False):
            log.removeHandler(handler)
            handler.close()
    handler = RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
    handler.setFormatter(JsonLines())
    handler._accounting = True  # type: ignore[attr-defined]
    log.addHandler(handler)
    log.setLevel(level)
    log.propagate = False
    return path


def event(name: str, level: int = logging.INFO, **fields: Any) -> None:
    log.log(level, name, extra={"fields": fields})


def failure(name: str, **fields: Any) -> None:
    """Log the exception being handled: its type and stack, not its message."""
    log.error(name, exc_info=True, extra={"fields": fields})
