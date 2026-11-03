import json
import sqlite3
import uuid

import pytest
from fastapi.testclient import TestClient

from accounting.db import connect, migrate
from accounting.main import app

TOKEN = "staged-review-token"
PERSONAL, BUSINESS = "default-personal", "default-business"
NOT_FOUND = {"detail": "Import resource not found"}
HEADER = "Date,Description,Account Number,Debit CAD,Credit CAD\n"
CLEAN = HEADER + "2026-02-01,Synthetic Clean Rent,TEST-REV,700.00,\n2026-02-02,Synthetic Clean Refund,TEST-REV,,12.50\n"
MESSY = HEADER + "not-a-date,Synthetic Bad Date,TEST-REV,3.00,\n2026-02-05,Synthetic Bad Amount,TEST-REV,not-a-number,\n"


@pytest.fixture
def api(tmp_path, monkeypatch):
    db_path = tmp_path / "review.sqlite3"
    monkeypatch.setenv("ACCOUNTING_DB_PATH", str(db_path))
    monkeypatch.setenv("ACCOUNTING_API_TOKEN", TOKEN)
    connection = connect(db_path)
    migrate(connection)
    connection.close()
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client, db_path, tmp_path


def import_csv(api, scope, content, name="statement.csv", folder=None):
    client, _, tmp_path = api
    target = tmp_path / (folder or f"src-{uuid.uuid4().hex[:8]}")
    target.mkdir()
    (target / name).write_text(content, encoding="utf-8")
    token = client.post(f"/scopes/{scope}/imports/preview", json={"selected_folder": str(target)}).json()["preview_token"]
    batch = client.post(f"/scopes/{scope}/imports/scan", json={"selected_folder": str(target), "preview_token": token}).json()
    return client.post(f"/scopes/{scope}/imports/{batch['id']}/process").json()


def records(client, scope, batch_id):
    return client.get(f"/scopes/{scope}/imports/{batch_id}/records?page_size=200").json()["items"]


def account(client, scope, name="Synthetic Chequing", currency="CAD"):
    return client.post(f"/scopes/{scope}/accounts", json={"name": name, "account_type": "chequing", "currency": currency}).json()


def review(client, scope, record_id, body):
    return client.patch(f"/scopes/{scope}/imports/records/{record_id}/review", json=body)


def validation(client, scope, batch_id):
    return client.get(f"/scopes/{scope}/imports/{batch_id}/validation").json()


def codes(item):
    return sorted(f["code"] for f in item["findings"])


def snapshot(db_path, tables=("import_records", "import_record_reviews", "audit_events", "transactions", "bank_accounts")):
    connection = sqlite3.connect(db_path)
    data = {t: connection.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tables}
    connection.close()
    return data


def test_assigning_an_account_makes_clean_rows_ready(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    before = validation(client, PERSONAL, batch["id"])
    assert before["ready"] is False and before["counts"]["needs_attention"] == 2
    assert all(codes(row) == ["account_missing"] for row in before["rows"])
    chequing = account(client, PERSONAL)
    for row in records(client, PERSONAL, batch["id"]):
        response = review(client, PERSONAL, row["id"], {"account_id": chequing["id"]})
        assert response.status_code == 200
        assert response.json()["review"]["account_id"] == chequing["id"]
        assert response.json()["review"]["account_name"] == "Synthetic Chequing"
        assert response.json()["eligible"] is True and response.json()["findings"] == []
    after = validation(client, PERSONAL, batch["id"])
    assert after == {"batch_id": batch["id"], "ready": True, "ready_for_posting": True, "partial_posting": False,
                     "batch_findings": [], "rows": [], "rows_truncated": False, "posting": None, "not_a_transaction_count": 0,
                     "counts": {"rows": 2, "excluded": 0, "posted": 0, "ready": 2, "needs_attention": 0}}
    assert validation(client, PERSONAL, batch["id"]) == after  # deterministic
    assert snapshot(db_path, ("transactions",))["transactions"] == []  # nothing posted


def test_bulk_exclude_removes_only_exact_duplicate_rows_from_this_batch(api):
    client, db_path, _ = api
    first = import_csv(api, PERSONAL, CLEAN, name="first.csv")
    second_content = CLEAN + "2026-02-03,Synthetic Unique Row,TEST-REV,14.00,\n"
    second = import_csv(api, PERSONAL, second_content, name="second.csv")
    old_rows = records(client, PERSONAL, first["id"])
    new_rows = records(client, PERSONAL, second["id"])
    duplicates = [row for row in new_rows if "overlap_candidate" in row["review_reasons"]]
    unique = [row for row in new_rows if "overlap_candidate" not in row["review_reasons"]]
    assert len(duplicates) == 2 and len(unique) == 1
    assigned_account = account(client, PERSONAL)
    review(client, PERSONAL, duplicates[0]["id"], {"account_id": assigned_account["id"]})

    response = client.post(f"/scopes/{PERSONAL}/imports/{second['id']}/exclude-duplicates")

    assert response.status_code == 200 and response.json()["excluded"] == 2
    first_after = records(client, PERSONAL, first["id"])
    second_after = records(client, PERSONAL, second["id"])
    assert all(row["review"]["status"] == "pending" for row in first_after)
    assert all(row["review"]["status"] == "excluded" for row in second_after if row["id"] in {item["id"] for item in duplicates})
    assert next(row for row in second_after if row["id"] == duplicates[0]["id"])["review"]["account_id"] == assigned_account["id"]
    assert next(row for row in second_after if row["id"] == unique[0]["id"])["review"]["status"] == "pending"
    assert client.post(f"/scopes/{PERSONAL}/imports/{second['id']}/exclude-duplicates").json()["excluded"] == 0
    audit = sqlite3.connect(db_path).execute(
        "SELECT entity_id,after_json FROM audit_events WHERE action='staged_row_reviewed' ORDER BY rowid"
    ).fetchall()
    events = [json.loads(payload) for record_id, payload in audit
              if record_id in {row["id"] for row in duplicates}
              and json.loads(payload).get("bulk") == "exact_duplicate_candidate"]
    assert len(events) == 2 and all(event["bulk"] == "exact_duplicate_candidate" for event in events)


def test_file_account_assignment_only_changes_rows_from_that_file(api):
    client, db_path, tmp_path = api
    target = tmp_path / "two-statements"
    target.mkdir()
    (target / "first.csv").write_text(CLEAN, encoding="utf-8")
    (target / "second.csv").write_text(CLEAN.replace("Synthetic Clean Rent", "Synthetic Other Rent"), encoding="utf-8")
    preview = client.post(f"/scopes/{PERSONAL}/imports/preview", json={"selected_folder": str(target)}).json()
    batch = client.post(f"/scopes/{PERSONAL}/imports/scan", json={
        "selected_folder": str(target), "preview_token": preview["preview_token"]
    }).json()
    client.post(f"/scopes/{PERSONAL}/imports/{batch['id']}/process")
    files = client.get(f"/scopes/{PERSONAL}/imports/{batch['id']}/documents").json()
    rows = records(client, PERSONAL, batch["id"])
    selected_file = files[0]
    selected_rows = [row for row in rows if row["batch_file_id"] == selected_file["batch_file_id"]]
    other_rows = [row for row in rows if row["batch_file_id"] != selected_file["batch_file_id"]]
    assert len(selected_rows) == len(other_rows) == 2
    excluded = review(client, PERSONAL, selected_rows[0]["id"], {"excluded": True}).json()
    selected_account = account(client, PERSONAL)

    response = client.patch(
        f"/scopes/{PERSONAL}/imports/{batch['id']}/files/{selected_file['batch_file_id']}/account",
        json={"account_id": selected_account["id"]},
    )

    assert response.status_code == 200
    assert response.json()["assigned"] == 2
    updated = records(client, PERSONAL, batch["id"])
    selected_after = [row for row in updated if row["batch_file_id"] == selected_file["batch_file_id"]]
    other_after = [row for row in updated if row["batch_file_id"] != selected_file["batch_file_id"]]
    assert all(row["review"]["account_id"] == selected_account["id"] for row in selected_after)
    assert next(row for row in selected_after if row["id"] == excluded["id"])["review"]["status"] == "excluded"
    assert all(row["review"]["account_id"] is None for row in other_after)
    audit = sqlite3.connect(db_path).execute(
        "SELECT entity_id,after_json FROM audit_events WHERE action='staged_row_reviewed' ORDER BY rowid"
    ).fetchall()
    file_audit = [json.loads(payload) for record_id, payload in audit
                  if record_id in {row["id"] for row in selected_rows}
                  and json.loads(payload).get("bulk") == "file_account_assignment"]
    assert len(file_audit) == 2
    assert all(event["changed_fields"] == ["account_id"] for event in file_audit)
    assert snapshot(db_path, ("transactions",))["transactions"] == []


def test_assignment_can_be_changed_and_cleared(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    first, second = account(client, PERSONAL, "Synthetic One"), account(client, PERSONAL, "Synthetic Two")
    row = records(client, PERSONAL, batch["id"])[0]
    assert review(client, PERSONAL, row["id"], {"account_id": first["id"]}).json()["review"]["account_id"] == first["id"]
    assert review(client, PERSONAL, row["id"], {"account_id": second["id"]}).json()["review"]["account_id"] == second["id"]
    cleared = review(client, PERSONAL, row["id"], {"account_id": None}).json()
    assert cleared["review"]["account_id"] is None and codes(cleared) == ["account_missing"]


def test_inactive_accounts_cannot_be_assigned_or_used(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    rows = records(client, PERSONAL, batch["id"])
    inactive = account(client, PERSONAL, "Synthetic Closed")
    client.post(f"/scopes/{PERSONAL}/accounts/{inactive['id']}/deactivate")
    refused = review(client, PERSONAL, rows[0]["id"], {"account_id": inactive["id"]})
    assert (refused.status_code, refused.json()) == (409, {"detail": "This account is inactive. Choose an active account."})
    active = account(client, PERSONAL, "Synthetic Open")
    review(client, PERSONAL, rows[0]["id"], {"account_id": active["id"]})
    client.post(f"/scopes/{PERSONAL}/accounts/{active['id']}/deactivate")
    result = validation(client, PERSONAL, batch["id"])
    assert result["ready"] is False
    assert codes(next(r for r in result["rows"] if r["record_id"] == rows[0]["id"])) == ["account_inactive"]


@pytest.mark.parametrize("owner,caller", [(PERSONAL, BUSINESS), (BUSINESS, PERSONAL)])
def test_cross_scope_rows_and_accounts_are_unreachable(api, owner, caller):
    client, db_path, _ = api
    owned_batch = import_csv(api, owner, CLEAN)
    owned_row = records(client, owner, owned_batch["id"])[0]
    owner_account = account(client, owner, "Synthetic Owner")
    caller_batch = import_csv(api, caller, MESSY)
    caller_row = records(client, caller, caller_batch["id"])[0]
    before = snapshot(db_path)
    attempts = [
        review(client, caller, owned_row["id"], {"excluded": True}),
        review(client, caller, str(uuid.uuid4()), {"excluded": True}),
        review(client, caller, caller_row["id"], {"account_id": owner_account["id"]}),
        review(client, caller, caller_row["id"], {"account_id": str(uuid.uuid4())}),
        review(client, "no-such-scope", caller_row["id"], {"excluded": True}),
        client.get(f"/scopes/{caller}/imports/{owned_batch['id']}/validation"),
        client.get(f"/scopes/{caller}/imports/{uuid.uuid4()}/validation"),
    ]
    for response in attempts:
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert snapshot(db_path) == before


def test_corrections_resolve_findings_without_touching_staged_values(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, MESSY)
    chequing = account(client, PERSONAL)
    bad_date, bad_amount = records(client, PERSONAL, batch["id"])
    staged_before = snapshot(db_path, ("import_records",))
    for row in (bad_date, bad_amount):
        review(client, PERSONAL, row["id"], {"account_id": chequing["id"]})

    first = validation(client, PERSONAL, batch["id"])
    by_id = {r["record_id"]: codes(r) for r in first["rows"]}
    assert by_id[bad_date["id"]] == ["date_missing", "date_needs_review"]
    # The unparsable amount left the file's currency unknown (the importer only takes a header currency for a parsed
    # amount), so the row takes the assigned account's currency.
    assert by_id[bad_amount["id"]] == ["amount_missing", "amount_needs_review", "direction_missing"]

    assert review(client, PERSONAL, bad_date["id"], {"transaction_date": "2026-13-40"}).status_code == 422
    fixed_date = review(client, PERSONAL, bad_date["id"], {"transaction_date": "2026-02-04"}).json()
    assert fixed_date["eligible"] is True and fixed_date["effective"]["transaction_date"] == "2026-02-04"
    assert fixed_date["transaction_date"] is None  # the staged (original) value is unchanged

    partial = review(client, PERSONAL, bad_amount["id"], {"direction": "debit"}).json()
    assert codes(partial) == ["amount_missing"] and partial["currency_source"] == "account"
    fixed = review(client, PERSONAL, bad_amount["id"], {"amount_minor": 1999, "currency": "CAD", "description": "Synthetic Corrected"}).json()
    assert fixed["eligible"] is True
    assert fixed["effective"] == {"transaction_date": "2026-02-05", "description": "Synthetic Corrected", "direction": "debit",
                                  "amount_minor": 1999, "currency": "CAD"}
    assert validation(client, PERSONAL, batch["id"])["ready"] is True
    mismatch = review(client, PERSONAL, bad_amount["id"], {"currency": "USD"}).json()
    assert codes(mismatch) == ["account_currency_mismatch"]
    assert snapshot(db_path, ("import_records",)) == staged_before  # original extraction and provenance untouched


@pytest.mark.parametrize("body", [
    {}, {"scope_id": BUSINESS}, {"record_id": "x"}, {"status": "posted"}, {"debit_minor": 5}, {"document_id": "x"},
    {"source_locator": "row:9"}, {"amount_minor": 0}, {"amount_minor": 1.5}, {"amount_minor": -3}, {"direction": "up"},
    {"currency": "cad"}, {"transaction_date": "02/03/2026"}, {"description": "   "}, {"description": "x" * 501},
    {"excluded": "yes"}, {"overlap_confirmed": None},
])
def test_invalid_or_immutable_fields_are_rejected_without_writing(api, body):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    row = records(client, PERSONAL, batch["id"])[0]
    before = snapshot(db_path)
    assert review(client, PERSONAL, row["id"], body).status_code == 422
    assert snapshot(db_path) == before


def test_posted_rows_cannot_be_changed_through_staging(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    row = records(client, PERSONAL, batch["id"])[0]
    connection = sqlite3.connect(db_path)
    connection.execute("INSERT INTO import_record_reviews(record_id,scope_id,status) VALUES (?,?,'posted')", (row["id"], PERSONAL))
    connection.commit()
    connection.close()
    before = snapshot(db_path)
    response = review(client, PERSONAL, row["id"], {"excluded": True})
    assert (response.status_code, response.json()) == (409, {"detail": "This row has already been posted and can no longer be changed."})
    assert snapshot(db_path) == before
    assert validation(client, PERSONAL, batch["id"])["counts"]["posted"] == 1


def test_non_transaction_rows_must_be_excluded(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, "Note,Other\nhello,world\n")  # no recognisable columns
    (row,) = records(client, PERSONAL, batch["id"])
    result = validation(client, PERSONAL, batch["id"])
    assert codes(result["rows"][0]) == ["not_a_transaction"] and result["ready"] is False  # only the action that applies
    excluded = review(client, PERSONAL, row["id"], {"excluded": True}).json()
    assert excluded["review"]["status"] == "excluded" and excluded["findings"] == []
    after = validation(client, PERSONAL, batch["id"])
    assert after["counts"]["excluded"] == 1 and after["ready"] is False
    assert [f["code"] for f in after["batch_findings"]] == ["no_rows_to_post"]
    included = review(client, PERSONAL, row["id"], {"excluded": False}).json()
    assert included["review"]["status"] == "pending"


def test_overlap_and_cross_scope_rows_need_explicit_confirmation(api):
    client, _, _ = api
    import_csv(api, PERSONAL, CLEAN)
    overlap_batch = import_csv(api, PERSONAL, HEADER + "2026-02-01,Synthetic Clean Rent,TEST-REV,700.00,\n", name="other.csv")
    cross_batch = import_csv(api, BUSINESS, CLEAN)
    personal_account, business_account = account(client, PERSONAL), account(client, BUSINESS)
    (overlap_row,) = records(client, PERSONAL, overlap_batch["id"])
    first = review(client, PERSONAL, overlap_row["id"], {"account_id": personal_account["id"]}).json()
    assert codes(first) == ["overlap_unconfirmed"]
    assert review(client, PERSONAL, overlap_row["id"], {"overlap_confirmed": True}).json()["eligible"] is True
    for row in records(client, BUSINESS, cross_batch["id"]):
        assigned = review(client, BUSINESS, row["id"], {"account_id": business_account["id"]}).json()
        assert codes(assigned) == ["cross_scope_unconfirmed"]
        assert review(client, BUSINESS, row["id"], {"cross_scope_confirmed": True}).json()["eligible"] is True
    assert validation(client, BUSINESS, cross_batch["id"])["ready"] is True


def test_a_correction_that_creates_an_overlap_is_flagged(api):
    client, _, _ = api
    import_csv(api, PERSONAL, CLEAN)
    other = import_csv(api, PERSONAL, HEADER + "2026-03-09,Synthetic Clean Rent,TEST-REV,700.00,\n", name="later.csv")
    chequing = account(client, PERSONAL)
    (row,) = records(client, PERSONAL, other["id"])
    assert review(client, PERSONAL, row["id"], {"account_id": chequing["id"]}).json()["eligible"] is True
    moved = review(client, PERSONAL, row["id"], {"transaction_date": "2026-02-01"}).json()
    assert codes(moved) == ["overlap_unconfirmed"]


def test_batch_with_unprocessed_or_failed_files_is_not_ready(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    chequing = account(client, PERSONAL)
    for row in records(client, PERSONAL, batch["id"]):
        review(client, PERSONAL, row["id"], {"account_id": chequing["id"]})
    connection = sqlite3.connect(db_path)
    connection.execute("INSERT INTO import_batch_files(id,batch_id,relative_path,original_path,sha256,status,error_code) VALUES ('f-failed',?,'b.csv','x',?,'failed','parse_failed')",
                       (batch["id"], "c" * 64))
    connection.commit()
    connection.close()
    result = validation(client, PERSONAL, batch["id"])
    assert result["ready"] is False and [f["code"] for f in result["batch_findings"]] == ["files_need_retry"]


def test_rows_without_recorded_evidence_cannot_become_ready(api):
    client, db_path, _ = api
    connection = sqlite3.connect(db_path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("INSERT INTO import_batches(id,scope_id,selected_folder,status) VALUES ('legacy-b',?,'x','completed')", (PERSONAL,))
    connection.execute("INSERT INTO source_documents(id,scope_id,sha256,file_name,original_path,size_bytes,detected_format) VALUES ('legacy-d',?,?,'old.csv','x',1,'csv')", (PERSONAL, "d" * 64))
    connection.execute("INSERT INTO import_batch_files(id,batch_id,document_id,relative_path,original_path,sha256,status,record_count) VALUES ('legacy-f','legacy-b','legacy-d','old.csv','x',?,'parsed',1)", ("d" * 64,))
    connection.execute("INSERT INTO import_records(id,batch_file_id,source_locator,extraction_method,transaction_date,description,account_identifier,debit_minor,currency,record_json) VALUES ('legacy-r','legacy-f','row:2','csv','2026-01-01','Synthetic Legacy','TEST-OLD',100,'CAD','{}')")
    connection.commit()
    connection.close()
    chequing = account(client, PERSONAL)
    assigned = review(client, PERSONAL, "legacy-r", {"account_id": chequing["id"]}).json()
    assert codes(assigned) == ["evidence_not_recorded"]


def test_audit_records_meaningful_changes_only_and_no_values(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, MESSY)
    chequing = account(client, PERSONAL)
    row = records(client, PERSONAL, batch["id"])[1]
    review(client, PERSONAL, row["id"], {"account_id": chequing["id"]})
    review(client, PERSONAL, row["id"], {"account_id": chequing["id"]})  # no-op
    review(client, PERSONAL, row["id"], {"account_id": str(uuid.uuid4())})  # rejected
    review(client, PERSONAL, row["id"], {"amount_minor": 4242, "direction": "credit", "description": "Synthetic Private Text"})
    connection = sqlite3.connect(db_path)
    events = [(a, e, json.loads(p)) for a, e, p in connection.execute(
        "SELECT action, entity_id, after_json FROM audit_events WHERE action='staged_row_reviewed' ORDER BY rowid")]
    connection.close()
    assert [e[2]["changed_fields"] for e in events] == [["account_id"], ["amount_minor", "description", "direction"]]
    assert all(e[0] == "staged_row_reviewed" for e in events)
    assert all(e[1] == row["id"] and e[2]["scope_id"] == PERSONAL and e[2]["batch_id"] == batch["id"] for e in events)
    assert events[0][2]["account_id"] == chequing["id"]
    text = json.dumps(events)
    assert "Synthetic Private Text" not in text and "4242" not in text


def test_review_routes_require_the_run_token(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    row = records(client, PERSONAL, batch["id"])[0]
    anonymous = TestClient(app)
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        assert anonymous.patch(f"/scopes/{PERSONAL}/imports/records/{row['id']}/review", json={"excluded": True}, headers=headers).status_code == 401
        assert anonymous.get(f"/scopes/{PERSONAL}/imports/{batch['id']}/validation", headers=headers).status_code == 401


def test_an_import_of_only_already_imported_files_says_so(api):
    client, _, tmp_path = api
    folder = "repeat-folder"
    first = import_csv(api, PERSONAL, CLEAN, folder=folder)
    target = tmp_path / folder
    token = client.post(f"/scopes/{PERSONAL}/imports/preview", json={"selected_folder": str(target)}).json()["preview_token"]
    batch = client.post(f"/scopes/{PERSONAL}/imports/scan", json={"selected_folder": str(target), "preview_token": token}).json()
    again = client.post(f"/scopes/{PERSONAL}/imports/{batch['id']}/process").json()
    result = validation(client, PERSONAL, again["id"])
    assert result["ready"] is False and result["counts"]["rows"] == 0
    [finding] = result["batch_findings"]
    assert finding["code"] == "only_duplicate_files"
    assert "already been imported" in finding["message"]
    assert validation(client, PERSONAL, first["id"])["counts"]["rows"] == 2  # the rows stay in the first import


def test_history_shows_each_imports_rows_and_duplicate_files(api):
    client, _, tmp_path = api
    first = import_csv(api, PERSONAL, CLEAN, folder="history-folder")
    target = tmp_path / "history-folder"
    token = client.post(f"/scopes/{PERSONAL}/imports/preview", json={"selected_folder": str(target)}).json()["preview_token"]
    batch = client.post(f"/scopes/{PERSONAL}/imports/scan", json={"selected_folder": str(target), "preview_token": token}).json()
    again = client.post(f"/scopes/{PERSONAL}/imports/{batch['id']}/process").json()
    history = {item["id"]: item for item in client.get(f"/scopes/{PERSONAL}/imports").json()}
    assert (history[first["id"]]["record_count"], history[first["id"]]["duplicate_count"]) == (2, 0)
    assert (history[again["id"]]["record_count"], history[again["id"]]["duplicate_count"], history[again["id"]]["file_count"]) == (0, 1, 1)
