"""Editing one posted transaction: its date, description and amount, a review flag, and Business/Personal use.

Also: where each transaction's category came from (the user, a rule or the merchant list), for colour coding.
"""

import json
import sqlite3

import pytest

import accounting.db as db
from accounting.db import connect, migrate
from test_categorization import category
from test_ledger_categories import audit, save
from test_posting import post, ready_batch
from test_register import register, seed
from test_staged_review import BUSINESS, PERSONAL, api  # noqa: F401  (``api`` is a fixture)

ROWS = [("2026-01-03", "Synthetic Khorak Market", 2500, None), ("2026-01-05", "Synthetic Refund Desk", None, 900)]


def edit(client, scope, tx_id, **changes):
    return client.patch(f"/scopes/{scope}/transactions/{tx_id}", json=changes)


def item(client, scope, tx_id, **params):
    return next(i for i in register(client, scope, page_size=1000, **params).json()["items"] if i["id"] == tx_id)


def row(db_path, tx_id):
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    found = connection.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    connection.close()
    return found


# --- core fields ---------------------------------------------------------------------------------------------

def test_edit_changes_date_description_and_amount_and_keeps_the_values_as_posted(api):
    client, db_path, _ = api
    out, _ = seed(db_path, PERSONAL, ROWS)
    response = edit(client, PERSONAL, out, transaction_date="2026-01-04", description="Synthetic Khorak Market Edited", amount_minor=2600)
    assert response.status_code == 200, response.text
    body = item(client, PERSONAL, out)
    assert body["cells"][0] == "2026-01-04" and body["cells"][2] == "Synthetic Khorak Market Edited" and body["cells"][5] == 2600
    assert body["edited"] is True
    assert body["as_posted"] == {"transaction_date": "2026-01-03", "description": "Synthetic Khorak Market", "amount_minor": 2500, "direction": "debit"}
    stored = row(db_path, out)
    assert stored["original_amount_minor"] == 2600 and stored["deposit_hst_minor"] == 0


def test_a_second_edit_keeps_the_first_as_posted_values(api):
    client, db_path, _ = api
    out, _ = seed(db_path, PERSONAL, ROWS)
    edit(client, PERSONAL, out, amount_minor=2600)
    edit(client, PERSONAL, out, amount_minor=2700)
    assert item(client, PERSONAL, out)["as_posted"]["amount_minor"] == 2500


def test_unedited_rows_have_no_as_posted_values(api):
    client, db_path, _ = api
    out, _ = seed(db_path, PERSONAL, ROWS)
    body = item(client, PERSONAL, out)
    assert body["edited"] is False and body["as_posted"] is None


def test_switching_direction_moves_the_amount_to_the_other_side(api):
    client, db_path, _ = api
    out, _ = seed(db_path, PERSONAL, ROWS)
    assert edit(client, PERSONAL, out, direction="credit").status_code == 200
    stored = row(db_path, out)
    assert (stored["withdrawal_hst_minor"], stored["deposit_hst_minor"], stored["original_amount_kind"]) == (0, 2500, "credit")


def test_tax_is_recalculated_from_the_rows_own_treatment(api):
    client, db_path, _ = api
    out, _ = seed(db_path, PERSONAL, ROWS)
    connection = sqlite3.connect(db_path)
    connection.execute("UPDATE transactions SET hst_treatment='included', tax_rate_bp=1300, withdrawal_ex_hst_minor=2212, "
                       "deposit_ex_hst_minor=0, hst_amount_minor=-288, net_amount_minor=-2212 WHERE id=?", (out,))
    connection.commit()
    connection.close()
    assert edit(client, PERSONAL, out, amount_minor=11300).status_code == 200
    stored = row(db_path, out)
    assert (stored["withdrawal_ex_hst_minor"], stored["hst_amount_minor"], stored["net_amount_minor"]) == (10000, -1300, -10000)


def test_undetermined_tax_stays_undetermined_after_an_edit(api):
    client, db_path, _ = api
    out, _ = seed(db_path, PERSONAL, ROWS)
    edit(client, PERSONAL, out, amount_minor=3000)
    stored = row(db_path, out)
    assert stored["hst_treatment"] == "undetermined" and stored["hst_amount_minor"] is None and stored["withdrawal_ex_hst_minor"] is None


@pytest.mark.parametrize("changes, message", [
    ({"transaction_date": "2026-02-30"}, "Dates must be YYYY-MM-DD."),
    ({"description": "   "}, "The description cannot be empty."),
    ({"amount_minor": 0}, None),
    ({"direction": "sideways"}, None),
    ({}, "Nothing to change."),
])
def test_invalid_edits_change_nothing(api, changes, message):
    client, db_path, _ = api
    out, _ = seed(db_path, PERSONAL, ROWS)
    before = dict(row(db_path, out))
    response = edit(client, PERSONAL, out, **changes)
    assert response.status_code == 422
    if message:
        assert response.json()["detail"] == message
    assert dict(row(db_path, out)) == before


def test_another_scopes_transaction_cannot_be_edited(api):
    client, db_path, _ = api
    out, _ = seed(db_path, PERSONAL, ROWS)
    assert edit(client, BUSINESS, out, amount_minor=1).status_code == 404
    assert row(db_path, out)["original_amount_minor"] == 2500


def test_an_amount_in_a_confirmed_transfer_cannot_change_until_the_transfer_is_undone(api):
    client, db_path, _ = api
    [out] = seed(db_path, PERSONAL, [("2026-01-03", "Synthetic Transfer Out", 900, None)])
    [deposit] = seed(db_path, PERSONAL, [("2026-01-03", "Synthetic Transfer In", None, 900)])
    confirmed = client.post(f"/scopes/{PERSONAL}/transfers", json={"out_transaction_id": out, "in_transaction_id": deposit})
    assert confirmed.status_code in (200, 201), confirmed.text
    response = edit(client, PERSONAL, out, amount_minor=1000)
    assert response.status_code == 409 and "transfer" in response.json()["detail"]
    assert edit(client, PERSONAL, out, description="Synthetic Transfer Out Renamed").status_code == 200
    client.post(f"/scopes/{PERSONAL}/transfers/{confirmed.json()['id']}/undo")
    assert edit(client, PERSONAL, out, amount_minor=1000).status_code == 200


def test_edits_are_audited_by_field_name_only(api):
    client, db_path, _ = api
    out, _ = seed(db_path, PERSONAL, ROWS)
    edit(client, PERSONAL, out, description="Synthetic Private Words", amount_minor=2600)
    [(entity, before, after)] = audit(db_path, "transaction_edited")
    assert entity == out and json.loads(after)["fields"] == ["amount_minor", "description"]
    assert "Synthetic" not in (before or "") + after


# --- review flag ---------------------------------------------------------------------------------------------

def test_flag_with_a_note_and_filter_flagged_rows(api):
    client, db_path, _ = api
    out, deposit = seed(db_path, PERSONAL, ROWS)
    assert edit(client, PERSONAL, out, flagged=True, flag_note="Ask about this").status_code == 200
    body = item(client, PERSONAL, out)
    assert body["flagged"] is True and body["flag_note"] == "Ask about this" and body["edited"] is False
    flagged = register(client, PERSONAL, flagged="true").json()
    assert flagged["total"] == 1 and flagged["items"][0]["id"] == out
    edit(client, PERSONAL, out, flagged=False)
    body = item(client, PERSONAL, out)
    assert body["flagged"] is False and body["flag_note"] is None
    assert register(client, PERSONAL, flagged="true").json()["total"] == 0
    assert [json.loads(a)["flagged"] for _, _, a in audit(db_path, "transaction_flag_changed")] == [True, False]


# --- business / personal -------------------------------------------------------------------------------------

def test_use_defaults_to_the_scope_type_and_can_be_flipped_and_filtered(api):
    client, db_path, _ = api
    out, deposit = seed(db_path, PERSONAL, ROWS)
    [biz] = seed(db_path, BUSINESS, ROWS[:1])
    assert item(client, PERSONAL, out)["use_type"] == "personal"
    assert item(client, BUSINESS, biz)["use_type"] == "business"
    assert edit(client, PERSONAL, out, use_type="business").status_code == 200
    assert item(client, PERSONAL, out)["use_type"] == "business"
    assert [i["id"] for i in register(client, PERSONAL, use="business").json()["items"]] == [out]
    assert [i["id"] for i in register(client, PERSONAL, use="personal").json()["items"]] == [deposit]
    assert register(client, PERSONAL, use="other").status_code == 422
    [(_, before, after)] = audit(db_path, "transaction_use_changed")
    assert json.loads(before) == {"use_type": "personal"} and json.loads(after)["use_type"] == "business"
    assert row(db_path, out)["edited_at"] is None


# --- where the category came from ------------------------------------------------------------------------------

def test_category_source_is_recorded_when_posting_and_when_the_user_changes_it(api):
    client, db_path, _ = api
    groceries = category(client, PERSONAL, "Groceries").json()
    created = client.post(f"/scopes/{PERSONAL}/vendor-rules", json={"match_text": "Synthetic Clean Rent", "category_id": groceries["id"]})
    assert created.status_code == 201, created.text
    batch, _ = ready_batch(api)
    posted = post(client, PERSONAL, batch["id"]).json()["transaction_ids"]
    sources = {i["cells"][2]: i["category_source"] for i in register(client, PERSONAL).json()["items"]}
    assert sources["Synthetic Clean Rent"] == "rule"
    assert set(sources.values()) <= {"rule", None}
    other = next(tx for tx in posted if item(client, PERSONAL, tx)["category_source"] is None)
    save(client, PERSONAL, [(other, groceries["id"])])
    assert item(client, PERSONAL, other)["category_source"] == "user"
    save(client, PERSONAL, [(other, None)])
    assert item(client, PERSONAL, other)["category_source"] is None


def test_transactions_filled_in_for_other_uncategorized_rows_count_as_rule_set(api):
    client, db_path, _ = api
    first, second = seed(db_path, PERSONAL, [("2026-01-03", "Synthetic Khorak Market #1", 100, None), ("2026-01-04", "Synthetic Khorak Market #2", 200, None)])
    groceries = category(client, PERSONAL, "Groceries").json()
    client.post(f"/scopes/{PERSONAL}/transactions/category",
                json={"changes": [{"transaction_id": first, "category_id": groceries["id"]}], "apply_to_uncategorized": True})
    assert item(client, PERSONAL, first)["category_source"] == "user"
    assert item(client, PERSONAL, second)["category_source"] == "rule"


def test_migration_15_backfills_category_sources_from_the_history(tmp_path, monkeypatch):
    real = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", 14)
    path = tmp_path / "v14.sqlite3"
    connection = connect(path)
    migrate(connection)
    connection.executescript(
        "INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('a','default-personal','Synthetic A','synthetic a','chequing','CAD');"
        "INSERT INTO expense_categories(id,scope_id,name,name_key) VALUES ('c','default-personal','Synthetic Cat','synthetic cat');")
    for tx, category_id in (("ruled", "c"), ("listed", "c"), ("changed", "c"), ("cleared", None), ("old", "c")):
        connection.execute("INSERT INTO transactions(id,scope_id,account_id,description,category_id) VALUES (?,?,?,?,?)",
                           (tx, PERSONAL, "a", "Synthetic", category_id))
    events = [("ruled", "transaction_posted", {"category_source": "rule"}), ("listed", "transaction_posted", {"category_source": "builtin"}),
              ("changed", "transaction_posted", {"category_source": "rule"}), ("changed", "transaction_category_changed", {"category_id": "c"}),
              ("cleared", "transaction_posted", {"category_source": "user"}), ("cleared", "transaction_category_changed", {"category_id": None})]
    for n, (tx, action, after) in enumerate(events):
        connection.execute("INSERT INTO audit_events(id,actor,action,entity_type,entity_id,after_json) VALUES (?,?,?,?,?,?)",
                           (f"e{n}", "user", action, "transaction", tx, json.dumps(after)))
    connection.commit()
    monkeypatch.setattr(db, "SCHEMA_VERSION", real)
    migrate(connection, tmp_path / "backups")
    sources = dict(connection.execute("SELECT id, category_source FROM transactions"))
    assert sources == {"ruled": "rule", "listed": "builtin", "changed": "user", "cleared": None, "old": "user"}
    connection.close()


def test_migration_15_is_fast_on_a_ledger_with_a_long_history(tmp_path, monkeypatch):
    """The app waits about 25 s for the service; the backfill must not scan the whole history once per transaction."""
    import time

    real = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", 14)
    connection = connect(tmp_path / "big.sqlite3")
    migrate(connection)
    connection.executescript(
        "INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('a','default-personal','Synthetic A','synthetic a','chequing','CAD');"
        "INSERT INTO expense_categories(id,scope_id,name,name_key) VALUES ('c','default-personal','Synthetic Cat','synthetic cat');")
    connection.executemany("INSERT INTO transactions(id,scope_id,account_id,description,category_id) VALUES (?,?,?,?,?)",
                           [(f"t{n}", PERSONAL, "a", "Synthetic", "c") for n in range(3000)])
    connection.executemany("INSERT INTO audit_events(id,actor,action,entity_type,entity_id,after_json) VALUES (?,?,?,?,?,?)",
                           [(f"e{n}", "user", "transaction_posted" if n % 4 else "transaction_category_changed", "transaction",
                             f"t{n % 3000}", json.dumps({"category_source": "rule"})) for n in range(12000)])
    connection.commit()
    monkeypatch.setattr(db, "SCHEMA_VERSION", real)
    start = time.perf_counter()
    migrate(connection, tmp_path / "backups")
    assert time.perf_counter() - start < 3
    connection.close()
