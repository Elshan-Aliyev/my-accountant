"""Structured logs: one JSON line per event, and never any financial content (searches, IDs, error messages)."""
import json

import pytest
from fastapi.testclient import TestClient
from test_staged_review import PERSONAL, TOKEN, api  # noqa: F401  (``api`` is a fixture)

import accounting.api.workspace as workspace
import accounting.main as main
from accounting import observability


@pytest.fixture
def log_file(tmp_path):
    path = observability.configure(tmp_path / "logs")
    yield path
    for handler in list(observability.log.handlers):
        observability.log.removeHandler(handler)
        handler.close()


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_a_request_is_logged_by_its_route_not_its_values(api, log_file):
    client, _, _ = api
    assert client.get(f"/scopes/{PERSONAL}/transactions/ids", params={"search": "SECRET CORNER SHOP"}).status_code == 200
    text = log_file.read_text(encoding="utf-8")
    assert "SECRET" not in text and PERSONAL not in text
    [entry] = [e for e in lines(log_file) if e["event"] == "request"]
    assert entry["route"] == "/scopes/{scope_id}/transactions/ids" and entry["method"] == "GET" and entry["status"] == 200
    assert entry["level"] == "info" and isinstance(entry["ms"], float) and entry["ts"].endswith("Z")


def test_an_unexpected_error_is_logged_by_type_and_stack_not_message(api, log_file, monkeypatch):
    client, _, _ = api

    def broken(connection, scope_id):
        raise RuntimeError("could not read line: 2026-03-01 SECRET CORNER SHOP 12.50")

    monkeypatch.setattr(workspace, "todo", broken)
    with pytest.raises(RuntimeError):
        client.get(f"/scopes/{PERSONAL}/todo")
    assert "SECRET" not in log_file.read_text(encoding="utf-8")
    [entry] = [e for e in lines(log_file) if e["event"] == "request_failed"]
    assert entry["level"] == "error" and entry["error"] == "RuntimeError" and entry["route"] == "/scopes/{scope_id}/todo"
    assert any("broken" in frame for frame in entry["stack"])


def test_startup_logs_the_version_and_schema(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCOUNTING_DB_PATH", str(tmp_path / "app.sqlite3"))
    monkeypatch.setenv("ACCOUNTING_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("ACCOUNTING_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("ACCOUNTING_API_TOKEN", TOKEN)
    try:
        with TestClient(main.app):
            pass
        events = lines(tmp_path / "logs" / "backend.log")
    finally:
        for handler in list(observability.log.handlers):
            observability.log.removeHandler(handler)
            handler.close()
    started = next(e for e in events if e["event"] == "backend_started")
    assert started["version"] == main.app.version and started["schema"] >= 18 and started["startup_ms"] >= 0
    assert events[-1]["event"] == "backend_stopped"
