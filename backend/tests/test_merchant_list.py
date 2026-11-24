"""The built-in Canadian merchant list: data rules, opt-in per scope, precedence, exclusions and posting."""
import json
import sqlite3

import pytest
from test_categorization import audit_payloads, category, rules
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
)

import accounting.db as db
from accounting.categories import STARTER_CATEGORIES, merchant_key
from accounting.db import connect, migrate
from accounting.merchant_list import ENTRIES

ROWS = HEADER + ("2026-03-01,TIM HORTONS #2231 TORONTO ON,TEST-ML,4.50,\n"
                 "2026-03-02,TIM HORTONS #2231 TORONTO ON,TEST-ML,,4.50\n"   # a refund: money in
                 "2026-03-03,COSTCO WHOLESALE W535 TORONTO,TEST-ML,120.00,\n"
                 "2026-03-04,METRO 512 ETOBICOKE ON,TEST-ML,30.00,\n"
                 "2026-03-05,METRO VANCOUVER UTILITY,TEST-ML,80.00,\n"
                 "2026-03-06,PETRO-CANADA 98132 TORONTO ON,TEST-ML,55.00,\n"
                 "2026-03-07,ROGERS BANK PAYMENT,TEST-ML,200.00,\n"
                 "2026-03-08,SYNTHETIC LOCAL BAKERY,TEST-ML,9.00,\n")


def by_description(client, scope, batch_id):
    out = {}
    for row in records(client, scope, batch_id):
        key = row["description"] + (" (in)" if row["credit_minor"] is not None else "")
        out[key] = row
    return out


def merchant_list(client, scope, body=None):
    path = f"/scopes/{scope}/merchant-list"
    return client.patch(path, json=body) if body is not None else client.get(path)


def exclude(client, scope, key, excluded=True):
    return client.patch(f"/scopes/{scope}/merchant-list/entry", json={"merchant_key": key, "excluded": excluded})


def enable_with_starter(client, scope):
    client.post(f"/scopes/{scope}/categories/starter")
    assert merchant_list(client, scope, {"enabled": True}).status_code == 200


# --- the data ---------------------------------------------------------------------------------------------------

def test_entries_are_normalized_unique_and_map_to_starter_categories():
    keys = [entry.key for entry in ENTRIES]
    assert len(keys) == len(set(keys)) and len(keys) >= 150
    for entry in ENTRIES:
        assert entry.category in STARTER_CATEGORIES, entry
        assert entry.match in ("prefix", "exact"), entry
        assert entry.key == entry.key.strip().casefold() and "  " not in entry.key, entry
        assert merchant_key(entry.key) == entry.key, entry  # the same form a statement line is reduced to


@pytest.mark.parametrize("ambiguous", ["costco", "costco wholesale", "walmart", "amazon", "amazon.ca", "amzn mktp ca", "canadian tire",
                                       "e-transfer", "interac e-transfer", "payroll", "payment thank you", "transfer", "atm"])
def test_ambiguous_merchants_transfers_and_income_are_not_listed(ambiguous):
    assert ambiguous not in {entry.key for entry in ENTRIES}


# --- opt-in and matching ------------------------------------------------------------------------------------------

def test_the_list_is_off_until_the_user_turns_it_on(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    client.post(f"/scopes/{PERSONAL}/categories/starter")
    state = merchant_list(client, PERSONAL).json()
    assert state["enabled"] is False and state["entry_count"] == len(ENTRIES)
    assert all(row["category"]["id"] is None for row in records(client, PERSONAL, batch["id"]))


def test_money_out_rows_of_listed_merchants_are_categorized_and_nothing_else(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    enable_with_starter(client, PERSONAL)
    rows = by_description(client, PERSONAL, batch["id"])
    coffee = rows["TIM HORTONS #2231 TORONTO ON"]["category"]
    assert (coffee["name"], coffee["source"], coffee["rule_id"], coffee["rule_match"]) == ("Restaurants & Coffee", "builtin", None, "tim hortons")
    assert rows["METRO 512 ETOBICOKE ON"]["category"]["name"] == "Groceries"
    assert rows["PETRO-CANADA 98132 TORONTO ON"]["category"]["name"] == "Fuel"
    for untouched in ("TIM HORTONS #2231 TORONTO ON (in)", "COSTCO WHOLESALE W535 TORONTO", "METRO VANCOUVER UTILITY",
                      "ROGERS BANK PAYMENT", "SYNTHETIC LOCAL BAKERY"):
        assert rows[untouched]["category"]["id"] is None, untouched


def test_the_users_rules_and_choices_come_before_the_list(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    enable_with_starter(client, PERSONAL)
    treats = category(client, PERSONAL, "Treats").json()
    rows = by_description(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rows["TIM HORTONS #2231 TORONTO ON"]["id"], {"category_id": treats["id"], "remember_category": True})
    rows = by_description(client, PERSONAL, batch["id"])
    assert rows["TIM HORTONS #2231 TORONTO ON"]["category"]["source"] == "user"
    assert rules(client, PERSONAL)[0]["match_text"] == "tim hortons"
    fuel_row = rows["PETRO-CANADA 98132 TORONTO ON"]
    office = [c for c in client.get(f"/scopes/{PERSONAL}/categories").json() if c["name"] == "Office Supplies"][0]
    chosen = review(client, PERSONAL, fuel_row["id"], {"category_id": office["id"]}).json()
    assert chosen["category"]["source"] == "user" and chosen["category"]["name"] == "Office Supplies"


def test_an_entry_does_nothing_when_its_category_is_not_in_the_scope(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    category(client, PERSONAL, "Fuel")
    assert merchant_list(client, PERSONAL, {"enabled": True}).status_code == 200
    rows = by_description(client, PERSONAL, batch["id"])
    assert rows["PETRO-CANADA 98132 TORONTO ON"]["category"]["name"] == "Fuel"
    assert rows["TIM HORTONS #2231 TORONTO ON"]["category"]["id"] is None
    state = merchant_list(client, PERSONAL).json()
    assert 0 < state["entries_without_category"] < len(ENTRIES)


def test_an_inactive_category_is_not_suggested(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    enable_with_starter(client, PERSONAL)
    fuel = [c for c in client.get(f"/scopes/{PERSONAL}/categories").json() if c["name"] == "Fuel"][0]
    client.post(f"/scopes/{PERSONAL}/categories/{fuel['id']}/deactivate")
    assert by_description(client, PERSONAL, batch["id"])["PETRO-CANADA 98132 TORONTO ON"]["category"]["id"] is None


# --- exclusions and scopes ----------------------------------------------------------------------------------------

def test_an_entry_can_be_switched_off_and_on_per_scope(api):
    client, db_path, _ = api
    personal = import_csv(api, PERSONAL, ROWS)
    business = import_csv(api, BUSINESS, ROWS)
    enable_with_starter(client, PERSONAL)
    enable_with_starter(client, BUSINESS)
    assert exclude(client, PERSONAL, "tim hortons").status_code == 200
    assert by_description(client, PERSONAL, personal["id"])["TIM HORTONS #2231 TORONTO ON"]["category"]["id"] is None
    assert by_description(client, BUSINESS, business["id"])["TIM HORTONS #2231 TORONTO ON"]["category"]["source"] == "builtin"
    entry = [e for e in merchant_list(client, PERSONAL).json()["entries"] if e["key"] == "tim hortons"][0]
    assert entry["excluded"] is True and entry["pending_matches"] == 0
    exclude(client, PERSONAL, "tim hortons", excluded=False)
    assert by_description(client, PERSONAL, personal["id"])["TIM HORTONS #2231 TORONTO ON"]["category"]["source"] == "builtin"
    changes = [json.loads(p) for p in audit_payloads(db_path, "merchant_list_entry_changed")]
    assert [c["excluded"] for c in changes] == [True, False]


def test_entry_counts_unposted_matches(api):
    client, _, _ = api
    import_csv(api, PERSONAL, ROWS)
    enable_with_starter(client, PERSONAL)
    entries = {e["key"]: e for e in merchant_list(client, PERSONAL).json()["entries"]}
    assert entries["tim hortons"]["pending_matches"] == 1 and entries["tim hortons"]["category_available"] is True
    assert entries["petro-canada"]["pending_matches"] == 1


def test_switching_the_list_writes_one_audit_event_each_time_it_changes(api):
    client, db_path, _ = api
    merchant_list(client, PERSONAL, {"enabled": True})
    merchant_list(client, PERSONAL, {"enabled": True})
    merchant_list(client, PERSONAL, {"enabled": False})
    assert [json.loads(p)["enabled"] for p in audit_payloads(db_path, "merchant_list_changed")] == [True, False]
    assert merchant_list(client, BUSINESS).json()["enabled"] is False


@pytest.mark.parametrize("body", [{}, {"enabled": "yes"}, {"enabled": True, "scope_id": BUSINESS}])
def test_invalid_list_changes_are_rejected(api, body):
    client, _, _ = api
    assert merchant_list(client, PERSONAL, body).status_code == 422


def test_unknown_entries_and_scopes_are_not_found(api):
    client, _, _ = api
    assert exclude(client, PERSONAL, "no such merchant").status_code == 404
    assert merchant_list(client, "no-such-scope").status_code == 404
    assert merchant_list(client, "no-such-scope", {"enabled": True}).status_code == 404


# --- posting --------------------------------------------------------------------------------------------------

def test_posting_records_the_list_category_and_its_source(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, HEADER + "2026-03-01,TIM HORTONS #2231 TORONTO ON,TEST-ML,4.50,\n")
    chequing = account(client, PERSONAL)
    enable_with_starter(client, PERSONAL)
    row = records(client, PERSONAL, batch["id"])[0]
    review(client, PERSONAL, row["id"], {"account_id": chequing["id"]})
    assert post(client, PERSONAL, batch["id"]).status_code == 200
    connection = sqlite3.connect(db_path)
    (category_id,) = connection.execute("SELECT category_id FROM transactions").fetchone()
    (name,) = connection.execute("SELECT name FROM expense_categories WHERE id = ?", (category_id,)).fetchone()
    connection.close()
    assert name == "Restaurants & Coffee"
    assert json.loads(audit_payloads(db_path, "transaction_posted")[0])["category_source"] == "builtin"
    merchant_list(client, PERSONAL, {"enabled": False})  # later changes never touch posted transactions
    connection = sqlite3.connect(db_path)
    assert connection.execute("SELECT category_id FROM transactions").fetchone()[0] == category_id
    connection.close()


# --- migration 11 ---------------------------------------------------------------------------------------------

def test_migration_11_adds_empty_merchant_list_tables(tmp_path, monkeypatch):
    real = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", 10)
    connection = connect(tmp_path / "v10.sqlite3")
    migrate(connection)
    monkeypatch.setattr(db, "SCHEMA_VERSION", real)
    migrate(connection, tmp_path / "backups")
    assert connection.execute("SELECT COUNT(*) FROM merchant_list_settings").fetchone()[0] == 0  # off everywhere
    assert connection.execute("SELECT COUNT(*) FROM merchant_list_exclusions").fetchone()[0] == 0
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("INSERT INTO merchant_list_settings(scope_id, enabled) VALUES ('no-such-scope', 1)")
    connection.close()


# --- exceptions -------------------------------------------------------------------------------------------------

def test_a_row_can_be_an_exception_without_changing_the_list_or_any_rule(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, HEADER + "2026-03-01,ESSO 4521 TORONTO ON,TEST-EX,3.25,\n2026-03-02,ESSO 4521 TORONTO ON,TEST-EX,60.00,\n")
    enable_with_starter(client, PERSONAL)
    snack, fuel = records(client, PERSONAL, batch["id"])
    restaurants = [c for c in client.get(f"/scopes/{PERSONAL}/categories").json() if c["name"] == "Restaurants & Coffee"][0]
    saved = review(client, PERSONAL, snack["id"], {"category_id": restaurants["id"]}).json()
    assert saved["category"]["source"] == "user" and saved["category"]["name"] == "Restaurants & Coffee"
    assert saved["category"]["overrides"] == {"name": "Fuel", "source": "builtin", "match": "esso"}
    assert rules(client, PERSONAL) == []
    other = [r for r in records(client, PERSONAL, batch["id"]) if r["id"] == fuel["id"]][0]
    assert (other["category"]["name"], other["category"]["source"]) == ("Fuel", "builtin")
    entry = [e for e in merchant_list(client, PERSONAL).json()["entries"] if e["key"] == "esso"][0]
    assert entry["pending_matches"] == 1  # the exception is no longer counted as the list's row
    cleared = review(client, PERSONAL, snack["id"], {"category_id": None}).json()
    assert (cleared["category"]["source"], cleared["category"]["overrides"]) == ("builtin", None)  # back to the list


def test_an_exception_to_a_vendor_rule_leaves_the_rule_alone(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    coffee = category(client, PERSONAL, "Coffee").json()
    treats = category(client, PERSONAL, "Treats").json()
    first = [r for r in records(client, PERSONAL, batch["id"]) if r["description"] == "TIM HORTONS #2231 TORONTO ON"][0]
    review(client, PERSONAL, first["id"], {"category_id": coffee["id"], "remember_category": True})
    refund = [r for r in records(client, PERSONAL, batch["id"]) if r["credit_minor"] is not None][0]
    assert refund["category"]["source"] == "rule"
    saved = review(client, PERSONAL, refund["id"], {"category_id": treats["id"]}).json()
    assert saved["category"]["overrides"] == {"name": "Coffee", "source": "rule", "match": "tim hortons"}
    assert [(r["match_text"], r["category_name"]) for r in rules(client, PERSONAL)] == [("tim hortons", "Coffee")]


def test_a_choice_that_agrees_with_the_rule_is_not_an_exception(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    enable_with_starter(client, PERSONAL)
    row = [r for r in records(client, PERSONAL, batch["id"]) if r["description"] == "PETRO-CANADA 98132 TORONTO ON"][0]
    saved = review(client, PERSONAL, row["id"], {"category_id": row["category"]["id"]}).json()
    assert saved["category"]["source"] == "user" and saved["category"]["overrides"] is None
