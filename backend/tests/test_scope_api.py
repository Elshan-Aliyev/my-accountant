import json
import re
import sqlite3
import uuid
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from accounting.db import connect, migrate
from accounting.main import app

TOKEN = "scope-api-test-token"
PERSONAL, BUSINESS = "default-personal", "default-business"
NOT_FOUND = {"detail": "Import resource not found"}
ROOT = Path(__file__).resolve().parents[2]
OWNED = (
    "Date,Description,Account Number,Debit CAD,Credit CAD\n"
    "2025-06-01,Synthetic Owner Rent,TEST-OWN,700.00,\n"
    "not-a-date,Synthetic Owner Fee,TEST-OWN,3.00,\n"
)
OWNED_OVERLAP = "Date,Description,Account Number,Debit CAD,Credit CAD\n2025-06-01,Synthetic Owner Rent,TEST-OWN,700.00,\n"
CALLER = "Date,Description,Account Number,Debit CAD,Credit CAD\n2025-07-01,Synthetic Caller Supplies,TEST-CALL,9.00,\n"


@pytest.fixture
def api(tmp_path, monkeypatch):
    db_path = tmp_path / "api.sqlite3"
    monkeypatch.setenv("ACCOUNTING_DB_PATH", str(db_path))
    monkeypatch.delenv("ACCOUNTING_APP_DATA_DIR", raising=False)
    monkeypatch.setenv("ACCOUNTING_API_TOKEN", TOKEN)
    connection = connect(db_path)
    migrate(connection)
    connection.close()
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client, db_path


def folder_with(tmp_path, name, files):
    folder = tmp_path / name
    folder.mkdir()
    for file_name, content in files.items():
        (folder / file_name).write_text(content, encoding="utf-8")
    return folder


def import_via_api(client, scope, folder):
    token = client.post(f"/scopes/{scope}/imports/preview", json={"selected_folder": str(folder)}).json()["preview_token"]
    scanned = client.post(f"/scopes/{scope}/imports/scan", json={"selected_folder": str(folder), "preview_token": token})
    assert scanned.status_code == 200, scanned.text
    processed = client.post(f"/scopes/{scope}/imports/{scanned.json()['id']}/process")
    assert processed.status_code == 200, processed.text
    return processed.json()


def database_snapshot(db_path):
    connection = sqlite3.connect(db_path)
    tables = [r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    snapshot = {t: connection.execute(f'SELECT * FROM "{t}" ORDER BY rowid').fetchall() for t in tables}
    connection.close()
    return snapshot


def scope_identifiers(db_path, scope):
    connection = sqlite3.connect(db_path)
    ids = set()
    for sql in (
        "SELECT id FROM import_batches WHERE scope_id=?",
        "SELECT f.id FROM import_batch_files f JOIN import_batches b ON b.id=f.batch_id WHERE b.scope_id=?",
        "SELECT id FROM source_documents WHERE scope_id=?",
        "SELECT r.id FROM import_records r JOIN import_batch_files f ON f.id=r.batch_file_id JOIN import_batches b ON b.id=f.batch_id WHERE b.scope_id=?",
        "SELECT c.id FROM import_record_overlap_candidates c JOIN import_records r ON r.id=c.record_id JOIN import_batch_files f ON f.id=r.batch_file_id JOIN import_batches b ON b.id=f.batch_id WHERE b.scope_id=?",
    ):
        ids.update(row[0] for row in connection.execute(sql, (scope,)))
    connection.close()
    return ids


def api_routes():
    return [(method, route.path) for route in app.routes if isinstance(route, APIRoute) for method in route.methods]


def test_legacy_unscoped_import_routes_are_removed(api):
    client, _ = api
    routes = api_routes()
    assert ("GET", "/imports") not in routes
    assert ("GET", "/imports/{batch_id}") not in routes
    assert not [path for _, path in routes if path.startswith("/imports")]
    assert client.get("/imports").status_code == 404
    assert client.get(f"/imports/{uuid.uuid4()}").status_code == 404


def test_every_import_route_requires_an_explicit_scope():
    unscoped = {"/health", "/scopes", "/settings", "/ai/models", "/_internal/shutdown"}  # settings and local AI models are application-wide
    for _, path in api_routes():
        if path not in unscoped:
            assert path.startswith("/scopes/{scope_id}/"), path
    assert not [path for _, path in api_routes() if "audit" in path]


def test_frontend_calls_only_scoped_import_routes():
    source = (ROOT / "src" / "main.tsx").read_text(encoding="utf-8")
    assert not re.search(r"""["'`]/imports""", source)
    assert "/scopes/${" in source


def test_import_routes_reject_missing_or_wrong_token(api):
    client, _ = api
    anonymous = TestClient(app)
    some_id = str(uuid.uuid4())
    requests = [
        ("get", f"/scopes/{PERSONAL}/imports"), ("get", f"/scopes/{PERSONAL}/imports/{some_id}"),
        ("get", f"/scopes/{PERSONAL}/imports/{some_id}/documents"), ("get", f"/scopes/{PERSONAL}/imports/{some_id}/records"),
        ("get", f"/scopes/{PERSONAL}/imports/records/{some_id}"), ("get", f"/scopes/{PERSONAL}/imports/{some_id}/overlaps"),
        ("post", f"/scopes/{PERSONAL}/imports/{some_id}/process"),
    ]
    for method, path in requests:
        assert getattr(anonymous, method)(path).status_code == 401, path
        assert getattr(anonymous, method)(path, headers={"Authorization": "Bearer wrong"}).status_code == 401, path
    assert anonymous.post(f"/scopes/{PERSONAL}/imports/scan", json={"selected_folder": "x"}).status_code == 401


def test_unknown_scope_is_indistinguishable_from_missing_resource(api, tmp_path):
    client, _ = api
    assert client.get("/scopes/no-such-scope/imports").json() == NOT_FOUND
    assert client.get("/scopes/no-such-scope/imports").status_code == 404
    response = client.post("/scopes/no-such-scope/imports/scan", json={"selected_folder": str(tmp_path), "preview_token": "0" * 64})
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    response = client.post("/scopes/no-such-scope/imports/preview", json={"selected_folder": str(tmp_path)})
    assert (response.status_code, response.json()) == (404, NOT_FOUND)


@pytest.mark.parametrize("owner,caller", [(PERSONAL, BUSINESS), (BUSINESS, PERSONAL)])
def test_other_scope_resources_are_unreachable_and_unchanged(api, tmp_path, owner, caller):
    client, db_path = api
    owned = import_via_api(client, owner, folder_with(tmp_path, "owner-private-folder", {"owner-private.csv": OWNED}))
    owned_overlap = import_via_api(client, owner, folder_with(tmp_path, "owner-overlap", {"owner-overlap.csv": OWNED_OVERLAP}))
    mine = import_via_api(client, caller, folder_with(tmp_path, "caller", {"caller.csv": CALLER}))
    assert owned_overlap["overlap_candidate_count"] == 1
    owner_ids = scope_identifiers(db_path, owner)
    owner_record = client.get(f"/scopes/{owner}/imports/{owned['id']}/records").json()["items"][0]["id"]
    before = database_snapshot(db_path)

    missing = str(uuid.uuid4())
    for target in (owned["id"], owned_overlap["id"], missing):
        for path in (f"/scopes/{caller}/imports/{target}", f"/scopes/{caller}/imports/{target}/documents",
                     f"/scopes/{caller}/imports/{target}/records", f"/scopes/{caller}/imports/{target}/records?review_status=needs_review",
                     f"/scopes/{caller}/imports/{target}/overlaps"):
            response = client.get(path)
            assert (response.status_code, response.json()) == (404, NOT_FOUND), path
        response = client.post(f"/scopes/{caller}/imports/{target}/process")
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
    for record_id in (owner_record, missing):
        response = client.get(f"/scopes/{caller}/imports/records/{record_id}")
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert database_snapshot(db_path) == before

    visible = [
        client.get(f"/scopes/{caller}/imports").json(),
        client.get(f"/scopes/{caller}/imports/{mine['id']}").json(),
        client.get(f"/scopes/{caller}/imports/{mine['id']}/documents").json(),
        client.get(f"/scopes/{caller}/imports/{mine['id']}/records").json(),
        client.get(f"/scopes/{caller}/imports/{mine['id']}/overlaps").json(),
    ]
    assert [batch["id"] for batch in visible[0]] == [mine["id"]]
    serialized = json.dumps(visible)
    assert [value for value in owner_ids if value in serialized] == []
    assert "owner-private" not in serialized and "Synthetic Owner" not in serialized


def test_scoped_cross_scope_import_keeps_increment_1_behaviour(api, tmp_path):
    client, db_path = api
    import_via_api(client, PERSONAL, folder_with(tmp_path, "p", {"statement.csv": OWNED}))
    business = import_via_api(client, BUSINESS, folder_with(tmp_path, "b", {"statement.csv": OWNED}))
    assert business["status"] == "partial" and business["record_count"] == 2
    assert business["files"][0]["error_message"] == "This file requires review before it can be imported in this accounting scope."
    records = client.get(f"/scopes/{BUSINESS}/imports/{business['id']}/records").json()["items"]
    assert all("cross_scope_duplicate" in item["review_reasons"] for item in records)
    again = import_via_api(client, BUSINESS, folder_with(tmp_path, "b2", {"copy.csv": OWNED}))
    assert again["files"][0]["status"] == "duplicate" and again["record_count"] == 0
    serialized = json.dumps([business, records])
    assert [value for value in scope_identifiers(db_path, PERSONAL) if value in serialized] == []
    connection = sqlite3.connect(db_path)
    assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0
    connection.close()
