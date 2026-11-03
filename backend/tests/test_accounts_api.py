import json
import sqlite3
import uuid

import pytest
from fastapi.testclient import TestClient

from accounting.db import connect, migrate
from accounting.main import app

TOKEN = "accounts-test-token"
PERSONAL, BUSINESS = "default-personal", "default-business"
NOT_FOUND = {"detail": "Account not found"}


@pytest.fixture
def api(tmp_path, monkeypatch):
    db_path = tmp_path / "accounts.sqlite3"
    monkeypatch.setenv("ACCOUNTING_DB_PATH", str(db_path))
    monkeypatch.setenv("ACCOUNTING_API_TOKEN", TOKEN)
    connection = connect(db_path)
    migrate(connection)
    connection.close()
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client, db_path


def create(client, scope, name="Synthetic Chequing", account_type="chequing", currency="CAD"):
    return client.post(f"/scopes/{scope}/accounts", json={"name": name, "account_type": account_type, "currency": currency})


def events(db_path, action=None):
    connection = sqlite3.connect(db_path)
    sql = "SELECT action, entity_id, before_json, after_json FROM audit_events WHERE action LIKE 'account_%'"
    found = connection.execute(sql + (" AND action=?" if action else "") + " ORDER BY rowid", ((action,) if action else ())).fetchall()
    connection.close()
    return [{"action": a, "entity_id": e, "before": json.loads(b) if b else None, "after": json.loads(f)} for a, e, b, f in found]


def snapshot(db_path):
    connection = sqlite3.connect(db_path)
    data = {t: connection.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in ("bank_accounts", "audit_events", "transactions")}
    connection.close()
    return data


def test_create_list_get_update_and_deactivate(api):
    client, db_path = api
    response = create(client, PERSONAL, name="  Synthetic   Chequing ")
    assert response.status_code == 201
    account = response.json()
    assert account["name"] == "Synthetic Chequing"  # surrounding and repeated spaces collapsed
    assert (account["scope_id"], account["account_type"], account["account_type_label"], account["currency"], account["is_active"]) == (
        PERSONAL, "chequing", "Chequing", "CAD", True)
    uuid.UUID(account["id"])
    second = create(client, PERSONAL, name="Synthetic Visa", account_type="credit_card", currency="USD").json()
    listed = client.get(f"/scopes/{PERSONAL}/accounts").json()
    assert [a["id"] for a in listed] == [account["id"], second["id"]]
    assert client.get(f"/scopes/{PERSONAL}/accounts/{account['id']}").json() == account

    updated = client.patch(f"/scopes/{PERSONAL}/accounts/{account['id']}", json={"name": "Synthetic Main", "account_type": "savings"})
    assert updated.status_code == 200
    assert (updated.json()["name"], updated.json()["account_type"]) == ("Synthetic Main", "savings")

    deactivated = client.post(f"/scopes/{PERSONAL}/accounts/{account['id']}/deactivate")
    assert deactivated.status_code == 200 and deactivated.json()["is_active"] is False
    assert client.get(f"/scopes/{PERSONAL}/accounts/{account['id']}").json()["is_active"] is False
    assert [a["is_active"] for a in client.get(f"/scopes/{PERSONAL}/accounts").json()] == [True, False]  # active first
    deleted = client.delete(f"/scopes/{PERSONAL}/accounts/{account['id']}")
    assert deleted.status_code == 200 and deleted.json() == {"id": account["id"], "scope_id": PERSONAL, "deleted": True}
    assert [a["id"] for a in client.get(f"/scopes/{PERSONAL}/accounts").json()] == [second["id"]]
    assert events(db_path, "account_deleted")[-1]["after"] == {"scope_id": PERSONAL, "deleted": True}


def test_accounts_with_explicit_staged_assignments_cannot_be_deleted(api):
    client, db_path = api
    account = create(client, PERSONAL).json()
    connection = sqlite3.connect(db_path)
    connection.execute("INSERT INTO import_batches(id,scope_id,selected_folder,status) VALUES ('staged-batch',?,'/synthetic','completed')", (PERSONAL,))
    connection.execute("INSERT INTO source_documents(id,scope_id,sha256,file_name,original_path,size_bytes,detected_format) VALUES ('staged-doc',?,?,'statement.csv','/synthetic/statement.csv',1,'csv')", (PERSONAL, "a" * 64))
    connection.execute("INSERT INTO import_batch_files(id,batch_id,document_id,relative_path,original_path,sha256,detected_format,status,record_count) VALUES ('staged-file','staged-batch','staged-doc','statement.csv','/synthetic/statement.csv',?,'csv','review',1)", ("a" * 64,))
    connection.execute("INSERT INTO import_records(id,batch_file_id,source_locator,extraction_method,record_json,review_reasons_json) VALUES ('staged-row','staged-file','row:1','csv','{}','[]')")
    connection.execute("INSERT INTO import_record_reviews(record_id,scope_id,account_id) VALUES ('staged-row',?,?)", (PERSONAL, account["id"]))
    connection.commit()
    connection.close()

    before = snapshot(db_path)
    response = client.delete(f"/scopes/{PERSONAL}/accounts/{account['id']}")
    assert (response.status_code, response.json()) == (409, {
        "detail": "This account is referenced by staged or posted transactions and cannot be deleted. Deactivate it instead."
    })
    assert snapshot(db_path) == before
    assert client.post(f"/scopes/{PERSONAL}/accounts/{account['id']}/deactivate").json()["is_active"] is False


def test_other_scope_account_cannot_be_deleted(api):
    client, db_path = api
    owned = create(client, PERSONAL).json()
    before = snapshot(db_path)
    response = client.delete(f"/scopes/{BUSINESS}/accounts/{owned['id']}")
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert snapshot(db_path) == before


def test_name_rules_are_per_scope_and_normalised(api):
    client, _ = api
    assert create(client, PERSONAL, name="Main Chequing").status_code == 201
    assert create(client, BUSINESS, name="Main Chequing").status_code == 201  # other scope: allowed
    duplicate = create(client, PERSONAL, name="  main   CHEQUING ")
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "An account with this name already exists in this accounting scope."}
    other = create(client, PERSONAL, name="Second").json()
    clash = client.patch(f"/scopes/{PERSONAL}/accounts/{other['id']}", json={"name": "MAIN chequing"})
    assert clash.status_code == 409


@pytest.mark.parametrize("payload", [
    {"name": "", "account_type": "cash", "currency": "CAD"},
    {"name": "   ", "account_type": "cash", "currency": "CAD"},
    {"name": "x" * 81, "account_type": "cash", "currency": "CAD"},
    {"name": "Bad\u0007Name", "account_type": "cash", "currency": "CAD"},
    {"name": "Ok", "account_type": "brokerage", "currency": "CAD"},
    {"name": "Ok", "account_type": "cash", "currency": "cad"},
    {"name": "Ok", "account_type": "cash", "currency": "XYZ"},
    {"name": "Ok", "account_type": "cash", "currency": "CAD", "scope_id": "default-business"},
    {"name": "Ok", "account_type": "cash", "currency": "CAD", "is_active": "maybe"},
    {"name": "Ok", "account_type": "cash", "currency": "CAD", "account_identifier": "1234567890123"},
])
def test_invalid_input_is_rejected_without_writing(api, payload):
    client, db_path = api
    before = snapshot(db_path)
    assert client.post(f"/scopes/{PERSONAL}/accounts", json=payload).status_code == 422
    assert snapshot(db_path) == before


def test_updates_cannot_move_scope_or_toggle_status_directly(api):
    client, db_path = api
    account = create(client, PERSONAL).json()
    before = snapshot(db_path)
    for body in ({"scope_id": BUSINESS}, {"is_active": False}, {"id": "other"}, {}, {"currency": "EURO"}):
        assert client.patch(f"/scopes/{PERSONAL}/accounts/{account['id']}", json=body).status_code == 422, body
    assert snapshot(db_path) == before


@pytest.mark.parametrize("owner,caller", [(PERSONAL, BUSINESS), (BUSINESS, PERSONAL)])
def test_other_scope_accounts_are_unreachable_and_unchanged(api, owner, caller):
    client, db_path = api
    owned = create(client, owner, name="Owner Private Account").json()
    create(client, caller, name="Caller Account")
    before = snapshot(db_path)
    missing = str(uuid.uuid4())
    for target in (owned["id"], missing):
        for response in (
            client.get(f"/scopes/{caller}/accounts/{target}"),
            client.patch(f"/scopes/{caller}/accounts/{target}", json={"name": "Hijacked"}),
            client.post(f"/scopes/{caller}/accounts/{target}/deactivate"),
        ):
            assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert snapshot(db_path) == before
    listed = json.dumps(client.get(f"/scopes/{caller}/accounts").json())
    assert owned["id"] not in listed and "Owner Private" not in listed
    for response in (client.get("/scopes/no-such-scope/accounts"), create(client, "no-such-scope")):
        assert (response.status_code, response.json()) == (404, NOT_FOUND)


def test_deactivation_preserves_references_and_currency_is_locked_once_used(api):
    client, db_path = api
    account = create(client, BUSINESS).json()
    connection = sqlite3.connect(db_path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("INSERT INTO transactions(id,scope_id,account_id,description) VALUES ('synthetic-tx',?,?,'Synthetic')", (BUSINESS, account["id"]))
    connection.commit()
    connection.close()
    locked = client.patch(f"/scopes/{BUSINESS}/accounts/{account['id']}", json={"currency": "USD"})
    assert (locked.status_code, locked.json()) == (409, {"detail": "The currency of an account that is already in use cannot be changed."})
    assert client.patch(f"/scopes/{BUSINESS}/accounts/{account['id']}", json={"name": "Renamed"}).status_code == 200
    assert client.post(f"/scopes/{BUSINESS}/accounts/{account['id']}/deactivate").status_code == 200
    connection = sqlite3.connect(db_path)
    assert connection.execute("SELECT account_id FROM transactions WHERE id='synthetic-tx'").fetchone()[0] == account["id"]
    connection.close()


def test_account_routes_require_the_run_token(api):
    client, _ = api
    account = create(client, PERSONAL).json()
    anonymous = TestClient(app)
    for method, path, body in (
        ("get", f"/scopes/{PERSONAL}/accounts", None),
        ("get", f"/scopes/{PERSONAL}/accounts/{account['id']}", None),
        ("post", f"/scopes/{PERSONAL}/accounts", {"name": "X", "account_type": "cash", "currency": "CAD"}),
        ("patch", f"/scopes/{PERSONAL}/accounts/{account['id']}", {"name": "X"}),
        ("post", f"/scopes/{PERSONAL}/accounts/{account['id']}/deactivate", None),
    ):
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            kwargs = {"headers": headers} | ({"json": body} if body is not None else {})
            assert getattr(anonymous, method)(path, **kwargs).status_code == 401, path


def test_audit_events_match_outcomes_and_hold_no_names(api):
    client, db_path = api
    account = create(client, PERSONAL, name="Synthetic Secret Label").json()
    create(client, PERSONAL, name="synthetic secret label")  # rejected duplicate: no event
    client.patch(f"/scopes/{PERSONAL}/accounts/{account['id']}", json={"name": "Synthetic Other Label", "account_type": "cash"})
    client.patch(f"/scopes/{PERSONAL}/accounts/{account['id']}", json={"account_type": "cash"})  # no change: no event
    client.post(f"/scopes/{PERSONAL}/accounts/{account['id']}/deactivate")
    client.post(f"/scopes/{PERSONAL}/accounts/{account['id']}/deactivate")  # already inactive: no event
    recorded = events(db_path)
    assert [e["action"] for e in recorded] == ["account_created", "account_updated", "account_deactivated"]
    assert all(e["entity_id"] == account["id"] and e["after"]["scope_id"] == PERSONAL for e in recorded)
    assert recorded[0]["after"] == {"scope_id": PERSONAL, "account_type": "chequing", "currency": "CAD", "is_active": True}
    assert recorded[1]["after"] == {"scope_id": PERSONAL, "changed_fields": ["account_type", "name"], "account_type": "cash"}
    assert recorded[1]["before"] == {"account_type": "chequing"}
    assert recorded[2]["after"] == {"scope_id": PERSONAL, "is_active": False} and recorded[2]["before"] == {"is_active": True}
    text = json.dumps(recorded)
    assert "Secret" not in text and "Other Label" not in text and TOKEN not in text
