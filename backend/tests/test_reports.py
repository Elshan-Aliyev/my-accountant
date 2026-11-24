"""Sprint 6: read-only category summary over the posted ledger (cash flow, known HST, undetermined tax kept apart)."""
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
from test_tax_workflow import tax

STATEMENT = HEADER + ("2026-05-01,Synthetic Hardware,TEST-RPT,113.00,\n"
                      "2026-05-02,Synthetic Groceries,TEST-RPT,42.50,\n"
                      "2026-05-03,Synthetic Bank Fee,TEST-RPT,3.00,\n"
                      "2026-05-04,Synthetic Store Refund,TEST-RPT,,11.30\n"
                      "2026-05-05,Synthetic Small Purchase,TEST-RPT,1.00,\n")
FIELDS = ("transaction_count", "money_out_minor", "money_in_minor", "net_cash_flow_minor", "tax_known_count",
          "hst_amount_minor", "before_hst_net_minor", "tax_undetermined_count", "tax_undetermined_cash_flow_minor")


def summary(client, scope, **params):
    return client.get(f"/scopes/{scope}/reports/category-summary", params=params)


def figures(entry):
    return tuple(entry[field] for field in FIELDS)


def post_statement(api, scope=PERSONAL):
    """Post the synthetic statement: supplies at HST 13%, groceries zero-rated, the bank fee uncategorized and undetermined."""
    client, _, _ = api
    batch = import_csv(api, scope, STATEMENT)
    chequing = account(client, scope)
    supplies = client.post(f"/scopes/{scope}/categories", json={"name": "Synthetic Supplies"}).json()
    food = client.post(f"/scopes/{scope}/categories", json={"name": "Synthetic Food"}).json()
    hst = tax(client, scope, "HST 13%", "included", 1300).json()
    zero = tax(client, scope, "Zero-rated", "zero_rated").json()
    plan = {"Synthetic Hardware": (supplies, hst), "Synthetic Groceries": (food, zero), "Synthetic Bank Fee": (None, None),
            "Synthetic Store Refund": (supplies, hst), "Synthetic Small Purchase": (supplies, hst)}
    for row in records(client, scope, batch["id"]):
        category, tax_category = plan[row["description"]]
        body = {"account_id": chequing["id"]} | ({"category_id": category["id"]} if category else {}) | (
            {"tax_category_id": tax_category["id"]} if tax_category else {})
        assert review(client, scope, row["id"], body).status_code == 200
    assert validation(client, scope, batch["id"])["ready"] is True
    assert post(client, scope, batch["id"]).status_code == 200
    return supplies, food


def seed(db_path, scope, rows):
    """Insert ledger rows directly: (date, currency, withdrawal, deposit, hst_treatment, hst, net)."""
    connection = sqlite3.connect(db_path)
    connection.execute("PRAGMA foreign_keys = ON")
    account_id = f"acct-{uuid.uuid4().hex[:8]}"
    connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES (?,?,?,?,'chequing','CAD')",
                       (account_id, scope, f"Synthetic {account_id}", f"synthetic {account_id}"))
    for date, currency, withdrawal, deposit, treatment, hst_minor, net in rows:
        connection.execute(
            "INSERT INTO transactions(id,scope_id,account_id,transaction_date,payment_source,description,original_currency,"
            "withdrawal_hst_minor,deposit_hst_minor,hst_treatment,hst_amount_minor,net_amount_minor) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(uuid.uuid4()), scope, account_id, date, "Synthetic", "Synthetic Seeded", currency, withdrawal, deposit,
             treatment, hst_minor, net))
    connection.commit()
    connection.close()


def snapshot(db_path):
    connection = sqlite3.connect(db_path)
    data = {t: connection.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall()
            for t in ("transactions", "audit_events", "import_records", "import_record_reviews")}
    connection.close()
    return data


def test_empty_scope_reports_nothing_rather_than_zero_totals(api):
    client, _, _ = api
    response = summary(client, PERSONAL)
    assert response.status_code == 200
    assert response.json() == {"scope_id": PERSONAL, "date_from": None, "date_to": None, "transaction_count": 0,
                               "amount_unknown_count": 0, "transfer_candidate_count": 0, "currencies": []}


def test_posted_transactions_are_summarized_by_category_with_known_and_undetermined_tax_apart(api):
    client, _, _ = api
    supplies, food = post_statement(api)
    body = summary(client, PERSONAL).json()
    assert body["transaction_count"] == 5 and body["amount_unknown_count"] == 0
    (cad,) = body["currencies"]
    assert cad["currency"] == "CAD"
    assert [(c["category_id"], c["category"]) for c in cad["categories"]] == [
        (food["id"], "Synthetic Food"), (supplies["id"], "Synthetic Supplies"), (None, None)]  # by name, Uncategorized last
    food_row, supplies_row, uncategorized = cad["categories"]
    # count, out, in, net cash flow, known-tax count, HST, before-HST, undetermined count, undetermined cash flow
    assert figures(supplies_row) == (3, 11400, 1130, -10270, 3, -1182, -9088, 0, 0)
    assert figures(food_row) == (1, 4250, 0, -4250, 1, 0, -4250, 0, 0)  # zero-rated: a known zero, not unknown
    assert figures(uncategorized) == (1, 300, 0, -300, 0, None, None, 1, -300)  # no known tax: HST is unknown, not 0
    assert figures(cad["totals"]) == (5, 15950, 1130, -14820, 4, -1182, -13338, 1, -300)
    # Known HST + before-HST reconcile to the cash flow of the rows whose tax is known.
    totals = cad["totals"]
    assert totals["hst_amount_minor"] + totals["before_hst_net_minor"] == totals["net_cash_flow_minor"] - totals["tax_undetermined_cash_flow_minor"]


def test_the_summary_matches_the_register_and_counts_each_transaction_once(api):
    client, _, _ = api
    post_statement(api)
    items = client.get(f"/scopes/{PERSONAL}/transactions").json()["items"]
    totals = summary(client, PERSONAL).json()["currencies"][0]["totals"]
    assert totals["transaction_count"] == len(items) == 5
    assert totals["money_out_minor"] == sum(i["cells"][5] for i in items)
    assert totals["money_in_minor"] == sum(i["cells"][6] for i in items)
    assert totals["hst_amount_minor"] == sum(i["cells"][9] for i in items if i["cells"][9] is not None)


def test_reports_are_isolated_by_scope(api):
    client, db_path, _ = api
    post_statement(api)
    seed(db_path, BUSINESS, [("2026-05-01", "CAD", 5000, 0, "undetermined", None, None)])
    business = summary(client, BUSINESS).json()
    assert business["scope_id"] == BUSINESS and business["transaction_count"] == 1
    assert figures(business["currencies"][0]["totals"]) == (1, 5000, 0, -5000, 0, None, None, 1, -5000)
    assert summary(client, PERSONAL).json()["transaction_count"] == 5
    assert summary(client, "no-such-scope").status_code == 404
    assert summary(client, "no-such-scope").json() == {"detail": "Scope not found"}


def test_the_date_range_is_inclusive_and_validated(api):
    client, _, _ = api
    post_statement(api)
    body = summary(client, PERSONAL, date_from="2026-05-02", date_to="2026-05-04").json()
    assert (body["date_from"], body["date_to"], body["transaction_count"]) == ("2026-05-02", "2026-05-04", 3)
    assert figures(body["currencies"][0]["totals"]) == (3, 4550, 1130, -3420, 2, 130, -3250, 1, -300)
    assert summary(client, PERSONAL, date_from="2026-05-05").json()["transaction_count"] == 1
    assert summary(client, PERSONAL, date_to="2026-05-01").json()["transaction_count"] == 1
    assert summary(client, PERSONAL, date_from="2026-06-01").json()["currencies"] == []
    for params in ({"date_from": "2026-02-30"}, {"date_to": "05/01/2026"}, {"date_from": "2026-5-1"},
                   {"date_from": "2026-05-04", "date_to": "2026-05-02"}):
        assert summary(client, PERSONAL, **params).status_code == 422


def test_currencies_are_never_mixed(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2026-05-01", "CAD", 11300, 0, "included", -1300, -10000),
                             ("2026-05-02", "USD", 0, 2000, "exempt", 0, 2000)])
    currencies = summary(client, PERSONAL).json()["currencies"]
    assert [c["currency"] for c in currencies] == ["CAD", "USD"]
    assert figures(currencies[0]["totals"]) == (1, 11300, 0, -11300, 1, -1300, -10000, 0, 0)
    assert figures(currencies[1]["totals"]) == (1, 0, 2000, 2000, 1, 0, 2000, 0, 0)


def test_rows_without_an_amount_or_with_incomplete_tax_are_not_counted_as_zero(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2026-05-01", "CAD", None, None, "undetermined", None, None),  # no amount at all
                             ("2026-05-02", "CAD", 500, 0, "included", None, None)])  # treatment without stored values
    body = summary(client, PERSONAL).json()
    assert (body["transaction_count"], body["amount_unknown_count"]) == (2, 1)
    assert figures(body["currencies"][0]["totals"]) == (1, 500, 0, -500, 0, None, None, 1, -500)


def test_large_amounts_stay_exact(api):
    client, db_path, _ = api
    big = 9_007_199_254_740_993  # above 2**53: would be inexact as a float
    seed(db_path, PERSONAL, [("2026-05-01", "CAD", 0, big, "zero_rated", 0, big), ("2026-05-02", "CAD", 0, 1, "zero_rated", 0, 1),
                             ("2026-05-03", "CAD", big, 0, "included", -1, -(big - 1)), ("2026-05-04", "CAD", 2, 0, "exempt", 0, -2)])
    totals = summary(client, PERSONAL).json()["currencies"][0]["totals"]
    assert totals["money_in_minor"] == big + 1 and totals["money_out_minor"] == big + 2 and totals["net_cash_flow_minor"] == -1
    assert totals["hst_amount_minor"] == -1 and totals["before_hst_net_minor"] == 0
    assert all(type(value) is int for value in totals.values())  # integers end to end, never floats


def test_the_report_reads_only_the_ledger_and_changes_nothing(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, STATEMENT.replace("Small Purchase,TEST-RPT,1.00", "Small Purchase,TEST-RPT,2.00"))  # never posted
    assert summary(client, PERSONAL).json()["transaction_count"] == 0
    post_statement(api, BUSINESS)
    before = snapshot(db_path)
    summary(client, BUSINESS)
    summary(client, BUSINESS, date_from="2026-05-01", date_to="2026-05-31")
    assert snapshot(db_path) == before
    assert len(records(client, PERSONAL, batch["id"])) == 5


@pytest.mark.parametrize("scope", [PERSONAL, BUSINESS])
def test_renamed_or_deactivated_categories_keep_their_posted_totals(api, scope):
    client, _, _ = api
    supplies, _ = post_statement(api, scope)
    client.patch(f"/scopes/{scope}/categories/{supplies['id']}", json={"name": "Synthetic Hardware Supplies"})
    client.post(f"/scopes/{scope}/categories/{supplies['id']}/deactivate")
    entry = next(c for c in summary(client, scope).json()["currencies"][0]["categories"] if c["category_id"] == supplies["id"])
    assert entry["category"] == "Synthetic Hardware Supplies" and figures(entry) == (3, 11400, 1130, -10270, 3, -1182, -9088, 0, 0)


def test_confirmed_transfers_leave_the_category_rows_but_stay_in_the_total(api):
    client, db_path, _ = api
    post_statement(api)
    chequing, savings, card = (account(client, PERSONAL, name)["id"] for name in ("Synthetic Transfer A", "Synthetic Transfer B", "Synthetic Transfer C"))
    connection = sqlite3.connect(db_path)
    for tx_id, account_id, date, out, into in (("t-out", chequing, "2026-05-10", 50000, 0), ("t-in", savings, "2026-05-11", 0, 50000),
                                               ("c-out", chequing, "2026-05-20", 2500, 0), ("c-in", card, "2026-05-20", 0, 2500)):
        connection.execute("INSERT INTO transactions(id,scope_id,account_id,transaction_date,payment_source,description,withdrawal_hst_minor,"
                           "deposit_hst_minor) VALUES (?,?,?,?,?,?,?,?)", (tx_id, PERSONAL, account_id, date, "Synthetic", "Synthetic Move", out, into))
    connection.commit()
    connection.close()
    before = summary(client, PERSONAL).json()
    assert before["transfer_candidate_count"] == 2 and before["currencies"][0]["transfers"] is None
    assert client.post(f"/scopes/{PERSONAL}/transfers", json={"out_transaction_id": "t-out", "in_transaction_id": "t-in"}).status_code == 201
    body = summary(client, PERSONAL).json()
    (cad,) = body["currencies"]
    assert body["transfer_candidate_count"] == 1  # the unconfirmed pair still awaits review and stays in its category
    assert figures(cad["transfers"]) == (2, 50000, 50000, 0, 0, None, None, 2, 0)
    uncategorized = next(c for c in cad["categories"] if c["category_id"] is None)
    assert figures(uncategorized) == (3, 2800, 2500, -300, 0, None, None, 3, -300)  # bank fee + the unconfirmed pair
    assert figures(cad["totals"]) == (9, 68450, 53630, -14820, 4, -1182, -13338, 5, -300)  # every posted transaction once
    assert sum(c["transaction_count"] for c in cad["categories"]) + cad["transfers"]["transaction_count"] == cad["totals"]["transaction_count"]
    one_leg = summary(client, PERSONAL, date_from="2026-05-11").json()["currencies"][0]["transfers"]
    assert figures(one_leg) == (1, 0, 50000, 50000, 0, None, None, 1, 50000)  # a range can cut a transfer; its leg is still a transfer


def test_a_date_range_never_matches_a_malformed_stored_date(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("not-a-date", "CAD", 100, 0, "undetermined", None, None),  # sorts after "2026-…" as text
                             ("2026-05-01", "CAD", 200, 0, "undetermined", None, None)])
    assert summary(client, PERSONAL).json()["transaction_count"] == 2  # without a range, every row is still counted
    ranged = summary(client, PERSONAL, date_from="2026-01-01").json()
    assert ranged["transaction_count"] == 1 and ranged["currencies"][0]["totals"]["money_out_minor"] == 200
