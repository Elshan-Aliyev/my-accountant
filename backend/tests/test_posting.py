import hashlib
import os
import shutil
import sqlite3
import threading
import uuid

import pytest
from test_staged_review import (  # noqa: F401  (``api`` is a fixture)
    BUSINESS,
    CLEAN,
    HEADER,
    NOT_FOUND,
    PERSONAL,
    account,
    api,
    codes,
    import_csv,
    records,
    review,
    validation,
)

from accounting.db import connect
from accounting.evidence import EvidenceError, verify_evidence
from accounting.posting import post_batch

LEDGER_TABLES = ("transactions", "import_record_reviews", "import_batch_postings", "import_records")


def import_files(api, scope, files):
    client, _, tmp_path = api
    folder = tmp_path / f"src-{uuid.uuid4().hex[:8]}"
    folder.mkdir()
    for name, content in files.items():
        (folder / name).write_text(content, encoding="utf-8")
    token = client.post(f"/scopes/{scope}/imports/preview", json={"selected_folder": str(folder)}).json()["preview_token"]
    batch = client.post(f"/scopes/{scope}/imports/scan", json={"selected_folder": str(folder), "preview_token": token}).json()
    return client.post(f"/scopes/{scope}/imports/{batch['id']}/process").json()


def assign_all(client, scope, batch_id, account_id):
    for row in records(client, scope, batch_id):
        assert review(client, scope, row["id"], {"account_id": account_id}).status_code == 200


def post(client, scope, batch_id):
    return client.post(f"/scopes/{scope}/imports/{batch_id}/post")


def ledger(db_path):
    connection = sqlite3.connect(db_path)
    data = {t: connection.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in LEDGER_TABLES}
    connection.close()
    return data


def audit_actions(db_path):
    connection = sqlite3.connect(db_path)
    rows = [r[0] for r in connection.execute("SELECT action FROM audit_events ORDER BY rowid")]
    connection.close()
    return rows


def count(db_path, table):
    connection = sqlite3.connect(db_path)
    value = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    connection.close()
    return value


def execute(db_path, *statements):
    connection = sqlite3.connect(db_path)
    for statement in statements:
        connection.execute(statement)
    connection.commit()
    connection.close()


def evidence_file(tmp_path, scope, document_id):
    return tmp_path / "evidence" / scope / f"{document_id}.evidence"


def ready_batch(api, scope=PERSONAL, content=CLEAN):
    client, _, _ = api
    batch = import_csv(api, scope, content)
    chequing = account(client, scope)
    assign_all(client, scope, batch["id"], chequing["id"])
    assert validation(client, scope, batch["id"])["ready"] is True
    return batch, chequing


def evidence_hashes(tmp_path):
    root = tmp_path / "evidence"
    return {p.relative_to(root): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


# --- successful posting and transaction mapping -------------------------------------------------------------

def test_ready_batch_posts_every_included_row_exactly_once(api):
    client, db_path, tmp_path = api
    batch, chequing = ready_batch(api)
    rows = records(client, PERSONAL, batch["id"])
    evidence_before = evidence_hashes(tmp_path)
    response = post(client, PERSONAL, batch["id"])
    assert response.status_code == 200
    result = response.json()
    assert result["batch_id"] == batch["id"] and result["scope_id"] == PERSONAL and result["status"] == "posted"
    assert result["already_posted"] is False and result["posted_count"] == 2 and result["excluded_count"] == 0
    assert len(result["transaction_ids"]) == 2 and result["posted_at"]
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    posted = connection.execute("SELECT * FROM transactions ORDER BY transaction_date").fetchall()
    assert [t["id"] for t in posted] == result["transaction_ids"]
    assert [t["source_record_id"] for t in posted] == [r["id"] for r in rows]
    rent, refund = posted
    assert (rent["scope_id"], rent["account_id"], rent["transaction_date"], rent["description"], rent["payment_source"]) == (
        PERSONAL, chequing["id"], "2026-02-01", "Synthetic Clean Rent", "Synthetic Chequing")
    assert (rent["original_amount_minor"], rent["original_amount_kind"], rent["original_currency"]) == (70000, "debit", "CAD")
    assert (rent["withdrawal_hst_minor"], rent["deposit_hst_minor"]) == (70000, 0)
    assert (refund["original_amount_minor"], refund["original_amount_kind"]) == (1250, "credit")
    assert (refund["withdrawal_hst_minor"], refund["deposit_hst_minor"]) == (0, 1250)
    for tx in posted:  # tax is never invented
        assert tx["hst_treatment"] == "undetermined"
        assert [tx[c] for c in ("withdrawal_ex_hst_minor", "deposit_ex_hst_minor", "hst_amount_minor", "net_amount_minor",
                                "category_id", "tax_category")] == [None] * 6
    assert {r[0] for r in connection.execute("SELECT status FROM import_record_reviews")} == {"posted"}
    staged = connection.execute("SELECT transaction_date, description, debit_minor, credit_minor FROM import_records ORDER BY rowid").fetchall()
    assert [tuple(r) for r in staged] == [("2026-02-01", "Synthetic Clean Rent", 70000, None), ("2026-02-02", "Synthetic Clean Refund", None, 1250)]
    connection.close()
    assert evidence_hashes(tmp_path) == evidence_before  # evidence is read, never written
    after = validation(client, PERSONAL, batch["id"])
    assert after["ready"] is False and after["counts"]["posted"] == 2
    assert after["posting"]["transaction_ids"] == result["transaction_ids"]
    assert [r["review"]["status"] for r in records(client, PERSONAL, batch["id"])] == ["posted", "posted"]


def test_post_ready_rows_and_leave_unresolved_rows_editable_for_a_later_pass(api):
    client, db_path, _ = api
    content = HEADER + (
        "2026-02-01,Synthetic Ready Rent,TEST-REV,70.00,\n"
        "2026-02-02,Synthetic Needs Amount,TEST-REV,not-a-number,\n"
    )
    batch = import_csv(api, PERSONAL, content)
    account_row = account(client, PERSONAL)
    assign_all(client, PERSONAL, batch["id"], account_row["id"])
    before = validation(client, PERSONAL, batch["id"])
    assert before["counts"]["ready"] == 1 and before["counts"]["needs_attention"] == 1
    assert before["ready_for_posting"] is True and before["ready"] is False

    first_pass = post(client, PERSONAL, batch["id"])

    assert first_pass.status_code == 200, first_pass.text
    partial = first_pass.json()
    assert partial["status"] == "partial" and partial["posted_count"] == 1 and partial["remaining_count"] == 1
    assert count(db_path, "transactions") == 1
    rows = records(client, PERSONAL, batch["id"])
    posted = next(row for row in rows if row["review"]["status"] == "posted")
    unresolved = next(row for row in rows if row["review"]["status"] == "pending")
    assert posted["eligible"] is False
    assert "amount_needs_review" in codes(unresolved)
    assert review(client, PERSONAL, unresolved["id"], {"amount_minor": 1234, "direction": "debit"}).status_code == 200
    assert validation(client, PERSONAL, batch["id"])["ready_for_posting"] is True

    second_pass = post(client, PERSONAL, batch["id"])

    assert second_pass.status_code == 200 and second_pass.json()["status"] == "posted"
    assert second_pass.json()["posted_count"] == 2
    assert count(db_path, "transactions") == 2
    assert validation(client, PERSONAL, batch["id"])["posting"]["posted_count"] == 2
    assert post(client, PERSONAL, batch["id"]).json()["already_posted"] is True


def test_posted_transaction_fills_the_twelve_register_columns_in_order(api):
    client, db_path, _ = api
    batch, _ = ready_batch(api)
    post(client, PERSONAL, batch["id"])
    connection = sqlite3.connect(db_path)
    register = connection.execute(
        "SELECT t.transaction_date, t.payment_source, t.description, c.name, t.tax_category, t.withdrawal_hst_minor, "
        "t.deposit_hst_minor, t.withdrawal_ex_hst_minor, t.deposit_ex_hst_minor, t.hst_amount_minor, t.hst_treatment, "
        "t.net_amount_minor FROM transactions t LEFT JOIN expense_categories c ON c.id = t.category_id ORDER BY t.transaction_date").fetchall()
    connection.close()
    assert register == [
        ("2026-02-01", "Synthetic Chequing", "Synthetic Clean Rent", None, None, 70000, 0, None, None, None, "undetermined", None),
        ("2026-02-02", "Synthetic Chequing", "Synthetic Clean Refund", None, None, 0, 1250, None, None, None, "undetermined", None),
    ]


def test_corrections_are_posted_and_staged_values_kept(api):
    client, db_path, _ = api
    batch, _ = ready_batch(api)
    rent = records(client, PERSONAL, batch["id"])[0]
    review(client, PERSONAL, rent["id"], {"transaction_date": "2026-02-03", "description": "Synthetic Corrected Rent",
                                          "direction": "credit", "amount_minor": 69999})
    assert post(client, PERSONAL, batch["id"]).status_code == 200
    connection = sqlite3.connect(db_path)
    tx = connection.execute("SELECT transaction_date, description, original_amount_minor, original_amount_kind, withdrawal_hst_minor, "
                            "deposit_hst_minor FROM transactions WHERE source_record_id = ?", (rent["id"],)).fetchone()
    staged = connection.execute("SELECT transaction_date, description, debit_minor FROM import_records WHERE id = ?", (rent["id"],)).fetchone()
    connection.close()
    assert tx == ("2026-02-03", "Synthetic Corrected Rent", 69999, "credit", 0, 69999)
    assert staged == ("2026-02-01", "Synthetic Clean Rent", 70000)


def test_success_is_audited_with_identifiers_and_counts_only(api):
    client, db_path, _ = api
    batch, chequing = ready_batch(api)
    result = post(client, PERSONAL, batch["id"]).json()
    connection = sqlite3.connect(db_path)
    events = connection.execute("SELECT action, entity_type, entity_id, after_json FROM audit_events "
                                "WHERE action IN ('import_batch_posted', 'transaction_posted') ORDER BY rowid").fetchall()
    connection.close()
    assert [e[0] for e in events].count("transaction_posted") == 2
    (batch_event,) = [e for e in events if e[0] == "import_batch_posted"]
    assert batch_event[1:3] == ("import_batch", batch["id"])
    for _, entity_type, entity_id, after in events:
        assert "Synthetic" not in after and "70000" not in after and "2026-02" not in after  # no descriptions, amounts or dates
    assert all(tx_id in batch_event[3] for tx_id in result["transaction_ids"])
    assert '"posted_count": 2' in batch_event[3] and '"excluded_count": 0' in batch_event[3] and PERSONAL in batch_event[3]
    assert {e[2] for e in events if e[0] == "transaction_posted"} == set(result["transaction_ids"])
    assert all(chequing["id"] in e[3] for e in events if e[0] == "transaction_posted")


# --- idempotency, retry and concurrency ---------------------------------------------------------------------

def test_retry_after_success_returns_the_original_result_without_new_transactions(api):
    client, db_path, _ = api
    batch, _ = ready_batch(api)
    first = post(client, PERSONAL, batch["id"]).json()
    state = ledger(db_path)
    events = audit_actions(db_path)
    second = post(client, PERSONAL, batch["id"])
    assert second.status_code == 200
    assert second.json() == first | {"already_posted": True}
    assert ledger(db_path) == state and audit_actions(db_path) == events  # a retry writes nothing at all


def test_concurrent_posting_attempts_create_one_set_of_transactions(api):
    _, db_path, tmp_path = api
    batch, _ = ready_batch(api)
    barrier, results, errors = threading.Barrier(4), [], []

    def attempt():
        connection = connect(db_path)
        try:
            barrier.wait()
            results.append(post_batch(connection, PERSONAL, batch["id"], tmp_path / "evidence"))
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=attempt) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert sorted(r["already_posted"] for r in results) == [False, True, True, True]
    assert len({tuple(r["transaction_ids"]) for r in results}) == 1
    assert count(db_path, "transactions") == 2 and count(db_path, "import_batch_postings") == 1


def test_posted_rows_cannot_be_corrected_or_included_afterwards(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    chequing = account(client, PERSONAL)
    rent, refund = records(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rent["id"], {"account_id": chequing["id"]})
    review(client, PERSONAL, refund["id"], {"excluded": True})
    assert post(client, PERSONAL, batch["id"]).status_code == 200
    state = ledger(db_path)
    for record_id, body in ((rent["id"], {"description": "Synthetic Late Change"}), (refund["id"], {"excluded": False}),
                            (refund["id"], {"account_id": chequing["id"]})):
        response = review(client, PERSONAL, record_id, body)
        assert response.status_code == 409
    assert ledger(db_path) == state


# --- the batch is all or nothing ----------------------------------------------------------------------------

def test_one_invalid_included_row_does_not_block_a_ready_row(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    chequing = account(client, PERSONAL)
    rent, refund = records(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rent["id"], {"account_id": chequing["id"]})  # the refund has no account
    response = post(client, PERSONAL, batch["id"])
    assert response.status_code == 200 and response.json()["status"] == "partial"
    assert count(db_path, "transactions") == 1
    assert next(row for row in records(client, PERSONAL, batch["id"]) if row["id"] == rent["id"])["review"]["status"] == "posted"
    unresolved = next(row for row in records(client, PERSONAL, batch["id"]) if row["id"] == refund["id"])
    assert unresolved["review"]["status"] == "pending" and codes(unresolved) == ["account_missing"]
    assert "import_batch_posted" not in audit_actions(db_path) and "transaction_posted" in audit_actions(db_path)


def test_excluded_rows_are_not_posted_and_are_counted(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    chequing = account(client, PERSONAL)
    rent, refund = records(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rent["id"], {"account_id": chequing["id"]})
    review(client, PERSONAL, refund["id"], {"excluded": True})
    result = post(client, PERSONAL, batch["id"]).json()
    assert (result["posted_count"], result["excluded_count"]) == (1, 1)
    connection = sqlite3.connect(db_path)
    assert connection.execute("SELECT source_record_id FROM transactions").fetchall() == [(rent["id"],)]
    assert connection.execute("SELECT status FROM import_record_reviews WHERE record_id = ?", (refund["id"],)).fetchone() == ("excluded",)
    connection.close()


def test_batch_with_no_included_rows_does_not_report_a_posting(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    for row in records(client, PERSONAL, batch["id"]):
        review(client, PERSONAL, row["id"], {"excluded": True})
    response = post(client, PERSONAL, batch["id"])
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "batch_not_ready"
    assert [f["code"] for f in detail["batch_findings"]] == ["no_rows_to_post"]
    assert count(db_path, "transactions") == 0 and count(db_path, "import_batch_postings") == 0


def test_failed_files_allow_ready_rows_to_post_but_stay_retryable(api):
    client, db_path, _ = api
    batch, _ = ready_batch(api)
    execute(db_path, f"INSERT INTO import_batch_files(id,batch_id,relative_path,original_path,sha256,status,error_code) "
                     f"VALUES ('f-failed','{batch['id']}','b.csv','x','{'c' * 64}','failed','parse_failed')")
    response = post(client, PERSONAL, batch["id"])
    assert response.status_code == 200 and response.json()["status"] == "partial"
    assert response.json()["remaining_files"] == 1
    assert count(db_path, "transactions") == 2
    assert count(db_path, "import_batch_postings") == 0


def test_unprocessed_files_block_partial_posting(api):
    client, db_path, _ = api
    batch, _ = ready_batch(api)
    execute(db_path, f"INSERT INTO import_batch_files(id,batch_id,relative_path,original_path,sha256,status) "
                     f"VALUES ('f-discovered','{batch['id']}','b.csv','x','{'d' * 64}','discovered')")
    response = post(client, PERSONAL, batch["id"])
    assert response.status_code == 409
    assert [finding["code"] for finding in response.json()["detail"]["batch_findings"]] == ["files_not_processed"]
    assert count(db_path, "transactions") == 0


INJECTIONS = {
    "transaction insert": "CREATE TRIGGER inject BEFORE INSERT ON transactions WHEN (SELECT COUNT(*) FROM transactions) >= 1 "
                          "BEGIN SELECT RAISE(ABORT, 'injected'); END",
    "review status update": "CREATE TRIGGER inject BEFORE UPDATE ON import_record_reviews WHEN NEW.status = 'posted' "
                            "BEGIN SELECT RAISE(ABORT, 'injected'); END",
    "success audit": "CREATE TRIGGER inject BEFORE INSERT ON audit_events WHEN NEW.action = 'import_batch_posted' "
                     "BEGIN SELECT RAISE(ABORT, 'injected'); END",
    "batch posting record": "CREATE TRIGGER inject BEFORE INSERT ON import_batch_postings BEGIN SELECT RAISE(ABORT, 'injected'); END",
}


@pytest.mark.parametrize("step", INJECTIONS)
def test_a_failure_at_any_step_rolls_back_everything(api, step):
    client, db_path, _ = api
    batch, _ = ready_batch(api)
    state = ledger(db_path)
    execute(db_path, INJECTIONS[step])
    response = post(client, PERSONAL, batch["id"])
    assert response.status_code == 500
    assert response.json() == {"detail": {"code": "posting_failed", "message": "Posting could not be completed. Nothing was posted; you can try again.", "rows": [], "batch_findings": []}}
    assert ledger(db_path) == state
    assert not {"import_batch_posted", "transaction_posted"} & set(audit_actions(db_path))
    execute(db_path, "DROP TRIGGER inject")
    retried = post(client, PERSONAL, batch["id"])  # nothing was left half-done, so a retry simply works
    assert retried.status_code == 200 and retried.json()["posted_count"] == 2 and count(db_path, "transactions") == 2


def test_interruption_before_commit_leaves_nothing_posted(api, monkeypatch):
    _, db_path, tmp_path = api
    batch, _ = ready_batch(api)
    state = ledger(db_path)

    class Interrupted(sqlite3.Connection):
        def commit(self):
            raise KeyboardInterrupt  # the process is stopped just before the commit

    connection = sqlite3.connect(db_path, factory=Interrupted)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    with pytest.raises(KeyboardInterrupt):
        post_batch(connection, PERSONAL, batch["id"], tmp_path / "evidence")
    connection.close()
    assert ledger(db_path) == state


# --- mandatory evidence re-verification ---------------------------------------------------------------------

def _blocked_by_evidence(client, db_path, batch_id, tmp_path):
    state = ledger(db_path)
    response = post(client, PERSONAL, batch_id)
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "evidence_unavailable"
    assert str(tmp_path) not in response.text and "evidence\\" not in response.text and ".evidence" not in response.text
    assert detail["rows"] and all(row["findings"][0]["code"] == "evidence_unverified" for row in detail["rows"])
    assert ledger(db_path) == state and count(db_path, "transactions") == 0
    return detail


def test_missing_evidence_blocks_posting_even_with_an_old_audit_event(api):
    client, db_path, tmp_path = api
    batch, _ = ready_batch(api)
    document_id = records(client, PERSONAL, batch["id"])[0]["document_id"]
    assert "import_evidence_preserved" in audit_actions(db_path)
    evidence_file(tmp_path, PERSONAL, document_id).unlink()
    assert validation(client, PERSONAL, batch["id"])["ready"] is True  # the audit trail alone still says "recorded"
    _blocked_by_evidence(client, db_path, batch["id"], tmp_path)


def test_modified_evidence_blocks_posting_and_is_left_untouched(api):
    client, db_path, tmp_path = api
    batch, _ = ready_batch(api)
    path = evidence_file(tmp_path, PERSONAL, records(client, PERSONAL, batch["id"])[0]["document_id"])
    path.write_bytes(path.read_bytes() + b"tampered")
    tampered = path.read_bytes()
    _blocked_by_evidence(client, db_path, batch["id"], tmp_path)
    assert path.read_bytes() == tampered  # never repaired, replaced or deleted


@pytest.mark.parametrize("change", ["document only", "document and batch file"])
def test_an_incorrect_recorded_hash_blocks_posting(api, change):
    client, db_path, tmp_path = api
    batch, _ = ready_batch(api)
    document_id = records(client, PERSONAL, batch["id"])[0]["document_id"]
    statements = [f"UPDATE source_documents SET sha256 = '{'e' * 64}' WHERE id = '{document_id}'"]
    if change == "document and batch file":
        statements.append(f"UPDATE import_batch_files SET sha256 = '{'e' * 64}' WHERE document_id = '{document_id}'")
    execute(db_path, *statements)
    _blocked_by_evidence(client, db_path, batch["id"], tmp_path)


def test_a_document_from_another_scope_blocks_posting(api):
    client, db_path, tmp_path = api
    batch, _ = ready_batch(api)
    other = import_csv(api, BUSINESS, HEADER + "2026-02-09,Synthetic Business Row,TEST-BIZ,5.00,\n")
    other_document = records(client, BUSINESS, other["id"])[0]["document_id"]
    # Simulate a damaged database whose scope triggers were bypassed.
    execute(db_path, "DROP TRIGGER import_batch_files_scope_update",
            f"UPDATE import_batch_files SET document_id = '{other_document}' WHERE batch_id = '{batch['id']}'")
    _blocked_by_evidence(client, db_path, batch["id"], tmp_path)


def test_evidence_reached_through_a_junction_is_rejected(api):
    _winapi = pytest.importorskip("_winapi")
    client, db_path, tmp_path = api
    batch, _ = ready_batch(api)
    scope_dir = tmp_path / "evidence" / PERSONAL
    outside = tmp_path / "outside-evidence"
    shutil.move(str(scope_dir), str(outside))
    _winapi.CreateJunction(str(outside), str(scope_dir))  # same bytes, but outside the evidence folder
    _blocked_by_evidence(client, db_path, batch["id"], tmp_path)


def test_evidence_that_is_a_symbolic_link_is_rejected(api):
    client, db_path, tmp_path = api
    batch, _ = ready_batch(api)
    path = evidence_file(tmp_path, PERSONAL, records(client, PERSONAL, batch["id"])[0]["document_id"])
    copy = path.with_name("copy.bin")
    shutil.copyfile(path, copy)
    path.unlink()
    try:
        os.symlink(copy, path)  # inside the folder and with the right bytes, but not the evidence file itself
    except OSError:
        pytest.skip("creating symbolic links is not permitted for this user")
    _blocked_by_evidence(client, db_path, batch["id"], tmp_path)


@pytest.mark.parametrize("scope_id,document_id", [("..", "doc"), (PERSONAL, "..\\..\\x"), (PERSONAL, "a/b"), ("", "doc")])
def test_unsafe_evidence_identifiers_are_rejected(tmp_path, scope_id, document_id):
    with pytest.raises(EvidenceError) as raised:
        verify_evidence(tmp_path / "evidence", scope_id, document_id, "a" * 64)
    assert raised.value.code == "evidence_identifier_invalid"


# --- scope and accounts -------------------------------------------------------------------------------------

@pytest.mark.parametrize("owner,caller", [(PERSONAL, BUSINESS), (BUSINESS, PERSONAL)])
def test_another_scopes_batch_cannot_be_posted(api, owner, caller):
    client, db_path, _ = api
    batch, _ = ready_batch(api, owner)
    state, events = ledger(db_path), audit_actions(db_path)
    for response in (post(client, caller, batch["id"]), post(client, caller, str(uuid.uuid4())), post(client, "no-such-scope", batch["id"])):
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert ledger(db_path) == state and audit_actions(db_path) == events


def test_an_account_deactivated_after_assignment_blocks_posting(api):
    client, db_path, _ = api
    batch, chequing = ready_batch(api)
    client.post(f"/scopes/{PERSONAL}/accounts/{chequing['id']}/deactivate")
    response = post(client, PERSONAL, batch["id"])
    assert response.status_code == 409
    assert {codes(row)[0] for row in response.json()["detail"]["rows"]} == {"account_inactive"}
    assert count(db_path, "transactions") == 0


def test_posting_route_requires_the_run_token(api):
    client, _, _ = api
    batch, _ = ready_batch(api)
    response = client.post(f"/scopes/{PERSONAL}/imports/{batch['id']}/post", headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 401


# --- duplicates and overlaps on effective values -------------------------------------------------------------

def test_two_corrected_rows_that_now_match_in_one_batch_block_posting(api):
    client, db_path, _ = api
    batch = import_files(api, PERSONAL, {
        "a.csv": HEADER + "2026-04-01,Synthetic Gym,TEST-DUP,50.00,\n",
        "b.csv": HEADER + "2026-04-02,Synthetic Gym,TEST-DUP,50.00,\n",
    })
    chequing = account(client, PERSONAL)
    assign_all(client, PERSONAL, batch["id"], chequing["id"])
    assert validation(client, PERSONAL, batch["id"])["ready"] is True
    for row in records(client, PERSONAL, batch["id"]):  # both corrected to the same new date
        review(client, PERSONAL, row["id"], {"transaction_date": "2026-04-05"})
    response = post(client, PERSONAL, batch["id"])
    assert response.status_code == 409
    flagged = response.json()["detail"]["rows"]
    assert len(flagged) == 2 and all("overlap_unconfirmed" in codes(row) for row in flagged)
    assert count(db_path, "transactions") == 0


def test_a_corrected_row_matching_a_posted_row_from_another_statement_is_blocked(api):
    client, db_path, _ = api
    first, chequing = ready_batch(api)
    assert post(client, PERSONAL, first["id"]).status_code == 200
    later = import_csv(api, PERSONAL, HEADER + "2026-03-09,Synthetic Clean Rent,TEST-REV,700.00,\n", name="later.csv")
    (row,) = records(client, PERSONAL, later["id"])
    review(client, PERSONAL, row["id"], {"account_id": chequing["id"], "transaction_date": "2026-02-01"})
    response = post(client, PERSONAL, later["id"])
    assert response.status_code == 409 and codes(response.json()["detail"]["rows"][0]) == ["overlap_unconfirmed"]
    assert count(db_path, "transactions") == 2
    review(client, PERSONAL, row["id"], {"overlap_confirmed": True})  # the user decides it is a separate transaction
    assert post(client, PERSONAL, later["id"]).status_code == 200 and count(db_path, "transactions") == 3


def test_a_ledger_transaction_on_the_same_account_is_detected_across_statement_identifiers(api):
    client, db_path, _ = api
    first, chequing = ready_batch(api)
    post(client, PERSONAL, first["id"])
    # Same account, same transaction, but the second statement labels the account differently.
    other = import_csv(api, PERSONAL, HEADER + "2026-02-01,Synthetic Clean Rent,TEST-OTHER-LABEL,700.00,\n", name="relabelled.csv")
    (row,) = records(client, PERSONAL, other["id"])
    assert "overlap_candidate" not in row["review_reasons"]  # the importer could not see this one
    assigned = review(client, PERSONAL, row["id"], {"account_id": chequing["id"]}).json()
    assert codes(assigned) == ["overlap_unconfirmed"]
    assert post(client, PERSONAL, other["id"]).status_code == 409 and count(db_path, "transactions") == 2


def test_recurring_payments_are_not_treated_as_duplicates(api):
    client, db_path, _ = api
    same_statement = HEADER + "2026-05-01,Synthetic Coffee,TEST-REC,4.50,\n2026-05-01,Synthetic Coffee,TEST-REC,4.50,\n"
    batch, chequing = ready_batch(api, content=same_statement)
    assert post(client, PERSONAL, batch["id"]).json()["posted_count"] == 2
    next_month = import_csv(api, PERSONAL, HEADER + "2026-06-01,Synthetic Coffee,TEST-REC,4.50,\n", name="june.csv")
    assign_all(client, PERSONAL, next_month["id"], chequing["id"])
    assert post(client, PERSONAL, next_month["id"]).status_code == 200
    assert count(db_path, "transactions") == 3


def test_an_identical_row_in_another_scope_is_not_a_duplicate_here(api):
    client, db_path, _ = api
    business, _ = ready_batch(api, BUSINESS, HEADER + "2026-07-01,Synthetic Shared,TEST-X,9.00,\n")
    assert post(client, BUSINESS, business["id"]).status_code == 200
    reordered = "Date,Description,Account Number,Credit CAD,Debit CAD\n2026-07-01,Synthetic Shared,TEST-X,,9.00\n"  # same row, different file
    personal, _ = ready_batch(api, PERSONAL, reordered)
    assert post(client, PERSONAL, personal["id"]).status_code == 200
    assert count(db_path, "transactions") == 2


# --- recovery ----------------------------------------------------------------------------------------------

def test_a_recovery_set_taken_after_posting_verifies(api):
    from accounting.recovery import create_recovery_set, verify_recovery_set

    client, db_path, tmp_path = api
    batch, _ = ready_batch(api)
    post(client, PERSONAL, batch["id"])
    manifest = create_recovery_set(db_path, tmp_path / "evidence", tmp_path / "sets", "posted")
    assert verify_recovery_set(tmp_path / "sets" / manifest["set_name"])["status"] == "verified"
