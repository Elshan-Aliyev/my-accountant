"""Sprint 7: deterministic transfer candidates between a scope's own accounts, confirmed or dismissed by the user."""
import json
import sqlite3
import uuid

import pytest
from test_posting import post
from test_staged_review import (  # noqa: F401  (``api`` is a fixture)
    BUSINESS,
    HEADER,
    PERSONAL,
    account,
    api,
    import_csv,
    records,
    review,
    validation,
)

NOT_FOUND = {"detail": "Transfer resource not found"}


def accounts(db_path, scope, *names, currency="CAD"):
    connection = sqlite3.connect(db_path)
    ids = []
    for name in names:
        account_id = f"acct-{uuid.uuid4().hex[:8]}"
        connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES (?,?,?,?,'chequing',?)",
                           (account_id, scope, name, name.casefold(), currency))
        ids.append(account_id)
    connection.commit()
    connection.close()
    return ids


def tx(db_path, scope, account_id, date, out=0, into=0, description="Synthetic", currency="CAD"):
    tx_id = str(uuid.uuid4())
    connection = sqlite3.connect(db_path)
    connection.execute(
        "INSERT INTO transactions(id,scope_id,account_id,transaction_date,payment_source,description,original_currency,"
        "withdrawal_hst_minor,deposit_hst_minor) VALUES (?,?,?,?,?,?,?,?,?)",
        (tx_id, scope, account_id, date, "Synthetic", description, currency, out, into))
    connection.commit()
    connection.close()
    return tx_id


def transfers(client, scope):
    response = client.get(f"/scopes/{scope}/transfers")
    assert response.status_code == 200
    return response.json()


def pairs(body, key="candidates"):
    return [(c["out"]["transaction_id"], c["in"]["transaction_id"]) for c in body[key]]


def confirm(client, scope, out_id, in_id):
    return client.post(f"/scopes/{scope}/transfers", json={"out_transaction_id": out_id, "in_transaction_id": in_id})


def dismiss(client, scope, out_id, in_id):
    return client.post(f"/scopes/{scope}/transfers/dismissals", json={"out_transaction_id": out_id, "in_transaction_id": in_id})


def undo(client, scope, link_id):
    return client.post(f"/scopes/{scope}/transfers/{link_id}/undo")


def table(db_path, name):
    connection = sqlite3.connect(db_path)
    rows = connection.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall()
    connection.close()
    return rows


def audit(db_path, prefix="transfer_"):
    connection = sqlite3.connect(db_path)
    rows = [(a, json.loads(p)) for a, p in connection.execute(
        "SELECT action, after_json FROM audit_events WHERE action LIKE ? ORDER BY rowid", (prefix + "%",))]
    connection.close()
    return rows


@pytest.fixture
def ledger(api):
    """Chequing → Savings 500.00 (one day apart) plus near-misses that must not match."""
    _, db_path, _ = api
    chequing, savings, card = accounts(db_path, PERSONAL, "Synthetic Chequing", "Synthetic Savings", "Synthetic Card")
    (usd,) = accounts(db_path, PERSONAL, "Synthetic USD", currency="USD")
    ids = {
        "out": tx(db_path, PERSONAL, chequing, "2026-06-01", out=50000, description="Synthetic Online Transfer"),
        "in": tx(db_path, PERSONAL, savings, "2026-06-02", into=50000, description="Synthetic Deposit"),
        "same_account": tx(db_path, PERSONAL, chequing, "2026-06-01", into=50000),
        "one_cent_off": tx(db_path, PERSONAL, card, "2026-06-02", into=50001),
        "four_days": tx(db_path, PERSONAL, card, "2026-06-05", into=50000),
        "other_currency": tx(db_path, PERSONAL, usd, "2026-06-02", into=50000, currency="USD"),
        "another_out": tx(db_path, PERSONAL, savings, "2026-06-10", out=50000),  # no deposit within 3 days
    }
    return ids, {"chequing": chequing, "savings": savings, "card": card}


def test_candidates_need_different_accounts_same_currency_exact_amount_and_three_days(api, ledger):
    client, _, _ = api
    ids, _ = ledger
    body = transfers(client, PERSONAL)
    assert body["window_days"] == 3
    assert pairs(body) == [(ids["out"], ids["in"])]  # none of the near misses, and two withdrawals never pair
    (candidate,) = body["candidates"]
    assert (candidate["amount_minor"], candidate["currency"], candidate["days_apart"], candidate["ambiguous"]) == (50000, "CAD", 1, False)
    assert (candidate["out"]["account_name"], candidate["in"]["account_name"]) == ("Synthetic Chequing", "Synthetic Savings")
    assert (candidate["out"]["description"], candidate["in"]["date"]) == ("Synthetic Online Transfer", "2026-06-02")
    assert body["confirmed"] == [] and body["dismissed"] == []


def test_exactly_three_days_matches_and_descriptions_are_ignored(api):
    client, db_path, _ = api
    a, b = accounts(db_path, PERSONAL, "Synthetic A", "Synthetic B")
    out_id = tx(db_path, PERSONAL, a, "2026-02-27", out=100, description="Synthetic Coffee")
    in_id = tx(db_path, PERSONAL, b, "2026-03-02", into=100, description="Synthetic Salary")  # across month end: 3 days
    assert pairs(transfers(client, PERSONAL)) == [(out_id, in_id)]
    assert transfers(client, PERSONAL)["candidates"][0]["days_apart"] == 3


def test_one_leg_matching_several_partners_is_flagged_ambiguous(api, ledger):
    client, db_path, _ = api
    ids, acct = ledger
    second = tx(db_path, PERSONAL, acct["card"], "2026-05-30", into=50000)
    body = transfers(client, PERSONAL)
    assert sorted(pairs(body)) == sorted([(ids["out"], ids["in"]), (ids["out"], second)])
    assert all(c["ambiguous"] for c in body["candidates"])


def test_confirming_links_the_pair_without_changing_the_ledger(api, ledger):
    client, db_path, _ = api
    ids, acct = ledger
    rival = tx(db_path, PERSONAL, acct["card"], "2026-06-02", into=50000)  # loses once 'out' is confirmed elsewhere
    before = table(db_path, "transactions")
    response = confirm(client, PERSONAL, ids["out"], ids["in"])
    assert response.status_code == 201
    link = response.json()
    assert (link["status"], link["out"]["transaction_id"], link["in"]["transaction_id"], link["amount_minor"]) == ("confirmed", ids["out"], ids["in"], 50000)
    assert table(db_path, "transactions") == before
    body = transfers(client, PERSONAL)
    assert pairs(body) == [] and pairs(body, "confirmed") == [(ids["out"], ids["in"])]
    assert rival not in {leg for pair in pairs(body) for leg in pair}
    assert audit(db_path) == [("transfer_confirmed", {"scope_id": PERSONAL, "out_transaction_id": ids["out"],
                                                       "in_transaction_id": ids["in"], "amount_minor": 50000, "status": "confirmed"})]


@pytest.mark.parametrize("pair", [("out", "four_days"), ("out", "same_account"), ("out", "one_cent_off"),
                                  ("out", "other_currency"), ("in", "out"), ("out", "another_out")])
def test_only_a_current_candidate_can_be_confirmed(api, ledger, pair):
    client, db_path, _ = api
    ids, _ = ledger
    response = confirm(client, PERSONAL, ids[pair[0]], ids[pair[1]])
    assert response.status_code == 409
    assert response.json()["detail"].startswith("These transactions are not a transfer candidate")
    assert table(db_path, "transfer_links") == [] and audit(db_path) == []


def test_a_transaction_is_in_at_most_one_transfer_and_retries_do_not_duplicate(api, ledger):
    client, db_path, _ = api
    ids, acct = ledger
    other_in = tx(db_path, PERSONAL, acct["card"], "2026-06-01", into=50000)
    assert confirm(client, PERSONAL, ids["out"], ids["in"]).status_code == 201
    assert confirm(client, PERSONAL, ids["out"], ids["in"]).status_code == 409
    assert confirm(client, PERSONAL, ids["out"], other_in).status_code == 409
    assert len(table(db_path, "transfer_links")) == 1


def test_scopes_are_isolated(api, ledger):
    client, db_path, _ = api
    ids, _ = ledger
    (biz,) = accounts(db_path, BUSINESS, "Synthetic Business")
    biz_in = tx(db_path, BUSINESS, biz, "2026-06-02", into=50000)
    assert pairs(transfers(client, BUSINESS)) == []  # Personal's withdrawal never pairs with a Business deposit
    assert confirm(client, PERSONAL, ids["out"], biz_in).status_code == 404
    assert confirm(client, BUSINESS, ids["out"], ids["in"]).json() == NOT_FOUND
    link = confirm(client, PERSONAL, ids["out"], ids["in"]).json()
    assert undo(client, BUSINESS, link["id"]).status_code == 404
    assert transfers(client, BUSINESS)["confirmed"] == []
    assert client.get("/scopes/no-such-scope/transfers").status_code == 404


def test_dismissing_stops_suggesting_only_that_pair(api, ledger):
    client, db_path, _ = api
    ids, acct = ledger
    second = tx(db_path, PERSONAL, acct["card"], "2026-06-03", into=50000)
    response = dismiss(client, PERSONAL, ids["out"], ids["in"])
    assert response.status_code == 201 and response.json()["status"] == "dismissed"
    body = transfers(client, PERSONAL)
    assert pairs(body) == [(ids["out"], second)]  # the legs can still pair with others
    assert body["candidates"][0]["ambiguous"] is False
    assert pairs(body, "dismissed") == [(ids["out"], ids["in"])]
    assert confirm(client, PERSONAL, ids["out"], ids["in"]).status_code == 409  # undo the dismissal first
    assert dismiss(client, PERSONAL, ids["out"], ids["in"]).status_code == 409


def test_undo_withdraws_a_decision_and_the_pair_is_suggested_again(api, ledger):
    client, db_path, _ = api
    ids, _ = ledger
    confirmed = confirm(client, PERSONAL, ids["out"], ids["in"]).json()
    undone = undo(client, PERSONAL, confirmed["id"])
    assert undone.status_code == 200 and undone.json()["status"] == "withdrawn"
    assert undo(client, PERSONAL, confirmed["id"]).status_code == 409  # already withdrawn
    assert pairs(transfers(client, PERSONAL)) == [(ids["out"], ids["in"])]
    dismissed = dismiss(client, PERSONAL, ids["out"], ids["in"]).json()
    assert undo(client, PERSONAL, dismissed["id"]).json()["status"] == "withdrawn"
    again = confirm(client, PERSONAL, ids["out"], ids["in"])
    assert again.status_code == 201
    assert [s for (s,) in sqlite3.connect(db_path).execute("SELECT status FROM transfer_links ORDER BY rowid")] == ["withdrawn", "withdrawn", "confirmed"]
    assert [a for a, _ in audit(db_path)] == ["transfer_confirmed", "transfer_withdrawn", "transfer_dismissed", "transfer_withdrawn", "transfer_confirmed"]
    assert undo(client, PERSONAL, "no-such-link").json() == NOT_FOUND


@pytest.mark.parametrize("body", [{}, {"out_transaction_id": "a"}, {"out_transaction_id": "a", "in_transaction_id": "a"},
                                  {"out_transaction_id": "a", "in_transaction_id": "b", "status": "confirmed"}])
def test_malformed_requests_are_refused(api, body):
    client, _, _ = api
    assert client.post(f"/scopes/{PERSONAL}/transfers", json=body).status_code == 422


def test_transactions_posted_through_the_workflow_can_be_confirmed(api):
    client, db_path, _ = api
    statement = HEADER + "2026-06-01,Synthetic Transfer To Savings,TEST-TRF,500.00,\n2026-06-02,Synthetic Transfer From Chequing,TEST-TRF,,500.00\n"
    batch = import_csv(api, PERSONAL, statement)
    chequing, savings = account(client, PERSONAL, "Synthetic Chequing"), account(client, PERSONAL, "Synthetic Savings")
    out_row, in_row = records(client, PERSONAL, batch["id"])
    review(client, PERSONAL, out_row["id"], {"account_id": chequing["id"]})
    review(client, PERSONAL, in_row["id"], {"account_id": savings["id"]})
    assert validation(client, PERSONAL, batch["id"])["ready"] is True
    assert post(client, PERSONAL, batch["id"]).status_code == 200
    (candidate,) = transfers(client, PERSONAL)["candidates"]
    assert confirm(client, PERSONAL, candidate["out"]["transaction_id"], candidate["in"]["transaction_id"]).status_code == 201
    register = client.get(f"/scopes/{PERSONAL}/transactions").json()
    assert register["total"] == 2 and len(register["columns"]) == 12  # the register is unchanged


def test_transfer_suggestions_are_fast_on_a_large_ledger(api):
    """The To do list and both reports count transfer suggestions on every load."""
    import time

    from accounting.db import connect
    from accounting.transfers import candidate_count

    _, db_path, _ = api
    connection = connect(db_path)
    connection.executescript(
        "INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('big-a','default-personal','Synthetic Big A','synthetic big a','chequing','CAD');"
        "INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('big-b','default-personal','Synthetic Big B','synthetic big b','savings','CAD');")
    connection.executemany(
        "INSERT INTO transactions(id,scope_id,account_id,transaction_date,description,withdrawal_hst_minor,deposit_hst_minor) VALUES (?,?,?,?,?,?,?)",
        [(f"big{n}", "default-personal", "big-a" if n % 2 else "big-b", f"2026-{1 + n % 12:02d}-{1 + n % 28:02d}", "Synthetic",
          (n * 37) % 90000 + 1 if n % 3 else 0, 0 if n % 3 else (n * 37) % 90000 + 1) for n in range(6000)])
    connection.commit()
    start = time.perf_counter()
    candidate_count(connection, "default-personal")
    assert time.perf_counter() - start < 0.5
    connection.close()
