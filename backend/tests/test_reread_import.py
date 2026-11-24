"""Reading an unposted import again with the current importer, and excluding every non-transaction row at once."""
import json
import sqlite3

from test_posting import post, ready_batch
from test_staged_review import BUSINESS, CLEAN, HEADER, PERSONAL, api, import_csv, records, review, validation  # noqa: F401

import accounting.imports as imports

NOT_TRANSACTION = "Synthetic Export,Generated\nfoo,bar\n"


def reread(client, scope, batch_id):
    return client.post(f"/scopes/{scope}/imports/{batch_id}/reread")


def exclude_non_transactions(client, scope, batch_id):
    return client.post(f"/scopes/{scope}/imports/{batch_id}/exclude-non-transactions")


def audit(db_path, action):
    connection = sqlite3.connect(db_path)
    rows = [json.loads(a) for (a,) in connection.execute("SELECT after_json FROM audit_events WHERE action = ? ORDER BY rowid", (action,))]
    connection.close()
    return rows


def test_reread_replaces_the_rows_with_what_the_current_importer_reads(api, monkeypatch):
    client, db_path, tmp_path = api
    batch = import_csv(api, PERSONAL, CLEAN)
    first = records(client, PERSONAL, batch["id"])
    review(client, PERSONAL, first[0]["id"], {"description": "Synthetic edited"})
    original = imports._parse_csv
    monkeypatch.setattr(imports, "_parse_csv", lambda data: original(data) + original(
        (HEADER + "2026-02-03,Synthetic Third Row,TEST-REV,5.00,\n").encode()))
    response = reread(client, PERSONAL, batch["id"])
    assert response.status_code == 200
    body = response.json()
    assert (body["files_reread"], body["rows_before"], body["rows_after"]) == (1, 2, 3)
    after = records(client, PERSONAL, batch["id"])
    assert sorted(r["description"] for r in after) == ["Synthetic Clean Refund", "Synthetic Clean Rent", "Synthetic Third Row"]
    assert not {r["id"] for r in first} & {r["id"] for r in after}  # new rows; earlier edits are gone with the old rows
    [event] = audit(db_path, "import_file_reread")
    assert event["previous_record_count"] == 2 and event["record_count"] == 3 and event["source"] == "evidence"
    assert "Synthetic" not in json.dumps(audit(db_path, "import_file_reread") + audit(db_path, "import_batch_reread"))


def test_reread_uses_the_kept_copy_even_when_the_original_file_is_gone(api):
    client, _, tmp_path = api
    batch = import_csv(api, PERSONAL, CLEAN, folder="gone")
    (tmp_path / "gone" / "statement.csv").unlink()
    assert reread(client, PERSONAL, batch["id"]).json()["rows_after"] == 2


def test_a_posted_import_is_never_read_again(api):
    client, _, _ = api
    batch, _ = ready_batch(api)
    post(client, PERSONAL, batch["id"])
    before = records(client, PERSONAL, batch["id"])
    response = reread(client, PERSONAL, batch["id"])
    assert response.status_code == 409 and "posted" in response.json()["detail"]
    assert records(client, PERSONAL, batch["id"]) == before


def test_reread_is_scoped(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    assert reread(client, BUSINESS, batch["id"]).status_code == 404
    assert exclude_non_transactions(client, BUSINESS, batch["id"]).status_code == 404


def test_every_non_transaction_row_is_excluded_at_once(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, NOT_TRANSACTION)
    rows = records(client, PERSONAL, batch["id"])
    assert rows and all(r["findings"][0]["code"] == "not_a_transaction" for r in rows)
    body = exclude_non_transactions(client, PERSONAL, batch["id"]).json()
    assert body["excluded"] == len(rows)
    assert all(r["review"]["status"] == "excluded" for r in records(client, PERSONAL, batch["id"]))
    assert validation(client, PERSONAL, batch["id"])["counts"]["excluded"] == len(rows)
    assert exclude_non_transactions(client, PERSONAL, batch["id"]).json()["excluded"] == 0  # nothing left to do
    assert len(audit(db_path, "staged_row_reviewed")) == len(rows)


def test_real_transactions_are_never_excluded_by_the_bulk_action(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    assert exclude_non_transactions(client, PERSONAL, batch["id"]).json()["excluded"] == 0
    assert not any(r["review"]["status"] == "excluded" for r in records(client, PERSONAL, batch["id"]))


def test_validation_counts_the_rows_that_are_not_transactions(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, NOT_TRANSACTION)
    result = validation(client, PERSONAL, batch["id"])
    assert result["not_a_transaction_count"] == result["counts"]["needs_attention"] > 0
    exclude_non_transactions(client, PERSONAL, batch["id"])
    assert validation(client, PERSONAL, batch["id"])["not_a_transaction_count"] == 0
