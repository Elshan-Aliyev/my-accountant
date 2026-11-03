"""End-to-end essential workflow through the real API: scan → process → evidence → review → validate → post → register.

Synthetic statements and a disposable database only (the ``api`` fixture). Each scenario walks the same
routes a user's desktop session calls, in order.
"""

import hashlib
import sqlite3

from test_posting import evidence_file, ledger
from test_register import COLUMNS
from test_staged_review import BUSINESS, HEADER, NOT_FOUND, PERSONAL, api, import_csv  # noqa: F401  (``api`` is a fixture)

STATEMENT = (HEADER
             + "2026-09-01,Synthetic Grocer,TEST-WF,45.10,\n"
             + "2026-09-02,Synthetic Salary,TEST-WF,,2500.00\n"
             + "2026-09-03,Synthetic Typo Cafe,TEST-WF,4.50,\n"
             + "2026-09-04,Synthetic Card Fee,TEST-WF,1.00,\n")


def workflow_batch(api, scope=BUSINESS, content=STATEMENT):
    """Steps 1–5: select a scope, register an account, scan and process a statement, check its evidence."""
    client, _, tmp_path = api
    assert scope in {s["id"] for s in client.get("/scopes").json()}
    created = client.post(f"/scopes/{scope}/accounts", json={"name": "Synthetic Operating", "account_type": "chequing", "currency": "CAD"})
    assert created.status_code == 201
    batch = import_csv(api, scope, content)
    assert batch["status"] == "completed" and batch["record_count"] == content.count("\n") - 1
    assert batch["id"] in [b["id"] for b in client.get(f"/scopes/{scope}/imports").json()]
    rows = client.get(f"/scopes/{scope}/imports/{batch['id']}/records?page_size=200").json()["items"]
    document_id = rows[0]["document_id"]
    path = evidence_file(tmp_path, scope, document_id)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == rows[0]["sha256"]  # verified copy of the original
    return client, batch, created.json(), rows


def patch(client, scope, record_id, body):
    response = client.patch(f"/scopes/{scope}/imports/records/{record_id}/review", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def validation(client, scope, batch_id):
    return client.get(f"/scopes/{scope}/imports/{batch_id}/validation").json()


def post(client, scope, batch_id):
    return client.post(f"/scopes/{scope}/imports/{batch_id}/post")


def test_the_essential_workflow_end_to_end(api):
    client, batch, operating, rows = workflow_batch(api)
    _, db_path, tmp_path = api
    grocer, salary, cafe, fee = rows
    staged_before = sqlite3.connect(db_path).execute("SELECT * FROM import_records ORDER BY rowid").fetchall()
    evidence_before = evidence_file(tmp_path, BUSINESS, grocer["document_id"]).read_bytes()

    # 6–7: review, assign the account, correct a field, exclude a row.
    before = validation(client, BUSINESS, batch["id"])
    assert before["ready"] is False and before["counts"]["needs_attention"] == 4
    for row in (grocer, salary, cafe):
        assert patch(client, BUSINESS, row["id"], {"account_id": operating["id"]})["eligible"] is True
    corrected = patch(client, BUSINESS, cafe["id"], {"description": "Synthetic Corner Cafe"})
    assert corrected["effective"]["description"] == "Synthetic Corner Cafe" and corrected["description"] == "Synthetic Typo Cafe"
    assert patch(client, BUSINESS, fee["id"], {"excluded": True})["review"]["status"] == "excluded"

    # 8: readiness agrees with what posting will do.
    ready = validation(client, BUSINESS, batch["id"])
    assert ready["ready"] is True and ready["counts"] == {"rows": 4, "excluded": 1, "posted": 0, "ready": 3, "needs_attention": 0}

    # 9–10: post; every included row exactly once.
    result = post(client, BUSINESS, batch["id"])
    assert result.status_code == 200
    posted = result.json()
    assert (posted["posted_count"], posted["excluded_count"], posted["already_posted"]) == (3, 1, False)
    connection = sqlite3.connect(db_path)
    sources = [r[0] for r in connection.execute("SELECT source_record_id FROM transactions ORDER BY rowid")]
    assert sources == [grocer["id"], salary["id"], cafe["id"]]

    # 11: the register shows the ledger's stored values in the 12-column order, newest first.
    register = client.get(f"/scopes/{BUSINESS}/transactions").json()
    assert register["columns"] == COLUMNS and register["total"] == 3
    assert [item["cells"] for item in register["items"]] == [
        ["2026-09-03", "Synthetic Operating", "Synthetic Corner Cafe", None, None, 450, 0, None, None, None, "undetermined", None],
        ["2026-09-02", "Synthetic Operating", "Synthetic Salary", None, None, 0, 250000, None, None, None, "undetermined", None],
        ["2026-09-01", "Synthetic Operating", "Synthetic Grocer", None, None, 4510, 0, None, None, None, "undetermined", None],
    ]
    assert sorted(item["id"] for item in register["items"]) == sorted(posted["transaction_ids"])

    # 12: a retry (e.g. after a lost response) returns the same posting and creates nothing.
    state = ledger(db_path)
    retry = post(client, BUSINESS, batch["id"]).json()
    assert retry == posted | {"already_posted": True} and ledger(db_path) == state
    assert client.get(f"/scopes/{BUSINESS}/transactions").json() == register

    # Posted reviews are frozen; the staged values and the evidence are exactly as imported.
    for row, body in ((cafe, {"description": "Synthetic Late Edit"}), (fee, {"excluded": False})):
        assert client.patch(f"/scopes/{BUSINESS}/imports/records/{row['id']}/review", json=body).status_code == 409
    assert connection.execute("SELECT * FROM import_records ORDER BY rowid").fetchall() == staged_before
    assert evidence_file(tmp_path, BUSINESS, grocer["document_id"]).read_bytes() == evidence_before
    actions = [r[0] for r in connection.execute("SELECT action FROM audit_events ORDER BY rowid")]
    assert actions.count("transaction_posted") == 3 and actions.count("import_batch_posted") == 1
    assert "import_batch_post_rejected" not in actions
    connection.close()

    # 13: the other scope sees none of it.
    base = f"/scopes/{PERSONAL}"
    for path in (f"/imports/{batch['id']}", f"/imports/{batch['id']}/records", f"/imports/{batch['id']}/validation",
                 f"/imports/records/{grocer['id']}", f"/accounts/{operating['id']}"):
        assert client.get(base + path).status_code == 404
    assert post(client, PERSONAL, batch["id"]).status_code == 404
    assert client.get(f"{base}/imports").json() == [] and client.get(f"{base}/accounts").json() == []
    assert client.get(f"{base}/transactions").json()["total"] == 0


def test_an_inactive_account_blocks_the_batch_until_reassigned(api):
    client, batch, operating, rows = workflow_batch(api)
    for row in rows:
        patch(client, BUSINESS, row["id"], {"account_id": operating["id"]})
    client.post(f"/scopes/{BUSINESS}/accounts/{operating['id']}/deactivate")
    assert validation(client, BUSINESS, batch["id"])["ready"] is False
    blocked = post(client, BUSINESS, batch["id"])
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "batch_not_ready"
    replacement = client.post(f"/scopes/{BUSINESS}/accounts", json={"name": "Synthetic New Operating", "account_type": "chequing", "currency": "CAD"}).json()
    for row in rows:
        patch(client, BUSINESS, row["id"], {"account_id": replacement["id"]})
    assert post(client, BUSINESS, batch["id"]).json()["posted_count"] == 4


def test_missing_evidence_blocks_posting_with_a_readable_reason(api):
    client, batch, operating, rows = workflow_batch(api)
    _, db_path, tmp_path = api
    for row in rows:
        patch(client, BUSINESS, row["id"], {"account_id": operating["id"]})
    evidence_file(tmp_path, BUSINESS, rows[0]["document_id"]).unlink()
    blocked = post(client, BUSINESS, batch["id"])
    detail = blocked.json()["detail"]
    assert blocked.status_code == 409 and detail["code"] == "evidence_unavailable"
    assert detail["message"].startswith("The saved copy of a source file") and len(detail["rows"]) == 4
    assert client.get(f"/scopes/{BUSINESS}/transactions").json()["total"] == 0


def test_ready_rows_post_while_an_unresolved_duplicate_remains_staged(api):
    client, first, operating, rows = workflow_batch(api)
    for row in rows:
        patch(client, BUSINESS, row["id"], {"account_id": operating["id"]})
    post(client, BUSINESS, first["id"])
    overlapping = import_csv(api, BUSINESS, HEADER + "2026-09-04,Synthetic Card Fee,TEST-WF,1.00,\n2026-09-05,Synthetic New Row,TEST-WF,7.00,\n",
                             name="next.csv")
    duplicate, new = client.get(f"/scopes/{BUSINESS}/imports/{overlapping['id']}/records").json()["items"]
    for row in (duplicate, new):
        patch(client, BUSINESS, row["id"], {"account_id": operating["id"]})
    partial = post(client, BUSINESS, overlapping["id"])
    assert partial.status_code == 200 and partial.json()["status"] == "partial"
    assert partial.json()["posted_count"] == 1 and partial.json()["remaining_count"] == 1
    staged = client.get(f"/scopes/{BUSINESS}/imports/{overlapping['id']}/records").json()["items"]
    assert next(row for row in staged if row["id"] == duplicate["id"])["review"]["status"] == "pending"
    assert next(row for row in staged if row["id"] == new["id"])["review"]["status"] == "posted"
    assert client.get(f"/scopes/{BUSINESS}/transactions").json()["total"] == 5
    patch(client, BUSINESS, duplicate["id"], {"excluded": True})  # same fee as earlier statement
    final = post(client, BUSINESS, overlapping["id"]).json()
    assert final["status"] == "posted" and final["posted_count"] == 1 and final["excluded_count"] == 1
    assert client.get(f"/scopes/{BUSINESS}/transactions").json()["total"] == 5


def test_a_failure_while_posting_leaves_no_partial_ledger(api):
    client, batch, operating, rows = workflow_batch(api)
    _, db_path, _ = api
    for row in rows:
        patch(client, BUSINESS, row["id"], {"account_id": operating["id"]})
    connection = sqlite3.connect(db_path)
    connection.execute("CREATE TRIGGER inject BEFORE INSERT ON transactions WHEN (SELECT COUNT(*) FROM transactions) >= 2 "
                       "BEGIN SELECT RAISE(ABORT, 'injected'); END")
    connection.commit()
    failed = post(client, BUSINESS, batch["id"])
    assert failed.status_code == 500 and failed.json()["detail"]["code"] == "posting_failed"
    assert client.get(f"/scopes/{BUSINESS}/transactions").json()["total"] == 0
    assert validation(client, BUSINESS, batch["id"])["posting"] is None
    connection.execute("DROP TRIGGER inject")
    connection.commit()
    connection.close()
    assert post(client, BUSINESS, batch["id"]).json()["posted_count"] == 4


def test_an_impossible_corrected_date_gets_a_readable_message(api):
    client, _, _, rows = workflow_batch(api)
    response = client.patch(f"/scopes/{BUSINESS}/imports/records/{rows[0]['id']}/review", json={"transaction_date": "2026-02-30"})
    assert response.status_code == 422
    assert response.json()["detail"][0]["msg"] == "Value error, Enter the date as YYYY-MM-DD."
