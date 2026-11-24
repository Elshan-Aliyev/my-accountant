"""Starter categories, merchant-key vendor rules and rule management (synthetic data only)."""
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

from accounting.categories import STARTER_CATEGORIES, is_prefix_only, merchant_key

STORES = HEADER + ("2026-03-01,SYNTHETIC BEANS #2231 TORONTO ON,TEST-LIB,4.50,\n"
                   "2026-03-02,SYNTHETIC BEANS #4410 OTTAWA ON,TEST-LIB,5.25,\n"
                   "2026-03-03,SYNTHETIC HARDWARE 0071 TORONTO ON,TEST-LIB,20.00,\n"
                   "2026-03-04,SYNTHETIC BEANS #9001 HALIFAX NS,TEST-LIB,3.10,\n")


def by_description(client, scope, batch_id):
    return {row["description"]: row for row in records(client, scope, batch_id)}


# --- merchant keys ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("description,key", [
    ("TIM HORTONS #2231 TORONTO ON", "tim hortons"),
    ("  Tim   Hortons #4410 Ottawa ON ", "tim hortons"),
    ("PETRO-CANADA 98132 TORONTO ON", "petro-canada"),
    ("SHELL C02331 OAKVILLE ON", "shell"),
    ("7-ELEVEN #33012 TORONTO", "7-eleven"),
    ("407 ETR BILL PAYMENT", "407 etr bill payment"),
    ("AMAZON.CA*2K4LM8RT1 AMAZON.CA", "amazon.ca"),
    ("AMZN MKTP CA*7H21Q09X2", "amzn mktp ca"),
    ("NETFLIX.COM 866-579-7172 ON", "netflix.com"),
    ("ROGERS ******4421", "rogers"),
    ("ONLINE BANKING TRANSFER - 4421", "online banking transfer"),
    ("POS PURCHASE SYNTHETIC DELI 0042", "synthetic deli"),
    ("PURCHASE INTEREST", "purchase interest"),  # a real word is never stripped
    ("IKEA NORTH YORK", "ikea north york"),
    ("UBER EATS HELP.UBER.COM ON", "uber eats help.uber.com"),
    ("POS 1234", "pos 1234"),  # nothing name-like is left: the exact key is kept
    ("", ""),
    # Bank transaction-type prefixes with their terminal or card number are not part of the merchant.
    ("C-IDP PURCHASE-6181 SYNTHETIC GROCER", "synthetic grocer"),
    ("C-IDP PURCHASE- 6181 SYNTHETIC GROCER TORONTO ON", "synthetic grocer toronto"),
    ("C-IDP PURCHASE-6181 TIM HORTONS #2231", "tim hortons"),
    ("C-IDP PURCHASE-6181 TABRIZ'S KITCHEN", "tabriz's kitchen"),
    ("IDP PURCHASE 1234 SYNTHETIC BAKERY", "synthetic bakery"),
    ("INTERAC PURCHASE SYNTHETIC CAFE", "synthetic cafe"),
    ("VISA DEBIT PURCHASE - 5678 SYNTHETIC SHOP", "synthetic shop"),
    ("OPOS 0042 SYNTHETIC DELI", "synthetic deli"),
    ("C-IDP PURCHASE-6181", "c-idp purchase-6181"),  # no merchant at all: the exact key is kept
    ("C-IDP REFUNDS-6181 SYNTHETIC SHOP", "synthetic shop"),  # another transaction word joined to the terminal number
    ("POS COFFEE HOUSE", "coffee house"),
    ("POS COFFEE-HOUSE 1234", "coffee-house"),  # a hyphenated name is not a transaction word
    # A refund or reversal names the merchant after the bank's words, like a purchase does.
    ("VISA DEBIT REFUND SYNTHETIC SHOP.CA", "synthetic shop.ca"),
    ("VISA DEBIT REVERSAL SYNTHETIC CAFE #12", "synthetic cafe"),
    ("VISA DEBIT RETURN - 5678 SYNTHETIC SHOP", "synthetic shop"),
    ("DEBIT REFUND SYNTHETIC SHOP", "synthetic shop"),
    ("VISA DEBIT REFUND", "visa debit refund"),  # no merchant at all: the exact key is kept
    # A phone wallet tag says how the card was used, not who was paid; the province before it goes too.
    ("SYNTHETIC MART THORNHILL ON (Apple Pay)", "synthetic mart thornhill"),
    ("SYNTHETIC CAFE #12 TORONTO ON (Google Pay)", "synthetic cafe"),
    ("SYNTHETIC TRANSIT (Apple Pay)", "synthetic transit"),
    ("(Apple Pay)", "(apple pay)"),  # nothing name-like is left: the exact key is kept
])
def test_merchant_key_drops_store_numbers_references_and_province(description, key):
    assert merchant_key(description) == key


def test_a_rule_saved_with_a_wallet_tag_still_matches():
    from accounting.categories import rule_for
    rules = {"synthetic mart thornhill on (apple pay)": {"category_id": "c1"}}
    assert rule_for(rules, "SYNTHETIC MART THORNHILL ON (Apple Pay) 1234")["category_id"] == "c1"
    assert rule_for({"synthetic mart": {"category_id": "c2"}}, "SYNTHETIC MART THORNHILL ON (Apple Pay)")["category_id"] == "c2"
    # The longer, older rule still wins over a shorter one, as it did before.
    both = rules | {"synthetic mart": {"category_id": "c2"}}
    assert rule_for(both, "SYNTHETIC MART THORNHILL ON (Apple Pay)")["category_id"] == "c1"
    assert rule_for(both, "SYNTHETIC MART THORNHILL ON (Apple Pay) 4421")["category_id"] == "c1"


@pytest.mark.parametrize("key,prefix_only", [
    ("visa debit refund", True), ("visa debit reversal", True), ("c-idp", True), ("c-idp purchase-", True), ("c-idp refunds-", True), ("c-idp purchase-6181", True), ("pos", True), ("visa debit purchase", True),
    ("tim hortons", False), ("purchase interest", False), ("synthetic grocer", False),
])
def test_a_key_made_only_of_a_bank_prefix_is_recognised(key, prefix_only):
    assert is_prefix_only(key) is prefix_only


def test_a_rule_keyed_on_a_bank_prefix_is_flagged_and_matches_nothing(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, HEADER + "2026-01-05,C-IDP PURCHASE-6181 SYNTHETIC GROCER,TEST-LIB,12.00,\n"
                                              "2026-01-06,C-IDP PURCHASE-7300 SYNTHETIC GARAGE,TEST-LIB,40.00,\n")
    groceries = category(client, PERSONAL, "Groceries").json()
    connection = sqlite3.connect(db_path)
    connection.execute("INSERT INTO vendor_rules(id, scope_id, match_key, category_id) VALUES ('bad', ?, 'c-idp', ?)", (PERSONAL, groceries["id"]))
    connection.commit()
    connection.close()
    [rule] = rules(client, PERSONAL)
    assert rule["prefix_only"] is True and rule["pending_matches"] == 0
    assert all(row["category"]["id"] is None for row in records(client, PERSONAL, batch["id"]))
    rows = by_description(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rows["C-IDP PURCHASE-6181 SYNTHETIC GROCER"]["id"], {"category_id": groceries["id"], "remember_category": True})
    assert sorted(r["match_text"] for r in rules(client, PERSONAL)) == ["c-idp", "synthetic grocer"]
    assert by_description(client, PERSONAL, batch["id"])["C-IDP PURCHASE-7300 SYNTHETIC GARAGE"]["category"]["id"] is None


# --- merchant rules in review -----------------------------------------------------------------------------------

def test_remembering_saves_the_merchant_and_matches_other_stores(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, STORES)
    coffee = category(client, PERSONAL, "Restaurants & Coffee").json()
    rows = by_description(client, PERSONAL, batch["id"])
    saved = review(client, PERSONAL, rows["SYNTHETIC BEANS #2231 TORONTO ON"]["id"], {"category_id": coffee["id"], "remember_category": True})
    assert saved.status_code == 200
    [rule] = rules(client, PERSONAL)
    assert rule["match_text"] == "synthetic beans" and rule["match_kind"] == "merchant"
    rows = by_description(client, PERSONAL, batch["id"])
    for other in ("SYNTHETIC BEANS #4410 OTTAWA ON", "SYNTHETIC BEANS #9001 HALIFAX NS"):
        assert rows[other]["category"] == {"id": coffee["id"], "name": "Restaurants & Coffee", "source": "rule", "rule_id": rule["id"],
                                           "rule_match": "synthetic beans", "overrides": None}
    assert rows["SYNTHETIC HARDWARE 0071 TORONTO ON"]["category"]["id"] is None
    assert all("synthetic beans" not in p.casefold() for p in audit_payloads(db_path, "vendor_rule_saved"))


def test_an_exact_rule_wins_over_a_merchant_rule_and_a_user_choice_wins_over_both(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, STORES)
    coffee = category(client, PERSONAL, "Restaurants & Coffee").json()
    office = category(client, PERSONAL, "Office Supplies").json()
    rows = by_description(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rows["SYNTHETIC BEANS #2231 TORONTO ON"]["id"], {"category_id": coffee["id"], "remember_category": True})
    # A rule saved before merchant keys existed: the whole normalized description.
    connection = sqlite3.connect(db_path)
    connection.execute("INSERT INTO vendor_rules(id, scope_id, match_key, category_id) VALUES ('exact', ?, ?, ?)",
                       (PERSONAL, "synthetic beans #4410 ottawa on", office["id"]))
    connection.commit()
    connection.close()
    rows = by_description(client, PERSONAL, batch["id"])
    assert rows["SYNTHETIC BEANS #4410 OTTAWA ON"]["category"]["rule_id"] == "exact"
    assert rows["SYNTHETIC BEANS #9001 HALIFAX NS"]["category"]["name"] == "Restaurants & Coffee"
    chosen = review(client, PERSONAL, rows["SYNTHETIC BEANS #9001 HALIFAX NS"]["id"], {"category_id": office["id"]}).json()
    assert chosen["category"]["source"] == "user" and chosen["category"]["id"] == office["id"]


def test_a_rule_is_only_learned_when_asked(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, STORES)
    coffee = category(client, PERSONAL, "Restaurants & Coffee").json()
    row = by_description(client, PERSONAL, batch["id"])["SYNTHETIC BEANS #2231 TORONTO ON"]
    review(client, PERSONAL, row["id"], {"category_id": coffee["id"]})
    assert rules(client, PERSONAL) == []


# --- rule management --------------------------------------------------------------------------------------------

def test_rules_list_how_many_unposted_rows_they_categorize(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, STORES)
    coffee = category(client, PERSONAL, "Restaurants & Coffee").json()
    office = category(client, PERSONAL, "Office Supplies").json()
    rows = by_description(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rows["SYNTHETIC BEANS #2231 TORONTO ON"]["id"], {"category_id": coffee["id"], "remember_category": True})
    assert rules(client, PERSONAL)[0]["pending_matches"] == 2  # the remembered row has its own choice
    review(client, PERSONAL, rows["SYNTHETIC BEANS #4410 OTTAWA ON"]["id"], {"excluded": True})
    review(client, PERSONAL, rows["SYNTHETIC BEANS #9001 HALIFAX NS"]["id"], {"category_id": office["id"]})
    assert rules(client, PERSONAL)[0]["pending_matches"] == 0


def test_a_rule_can_be_pointed_at_another_category(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, STORES)
    coffee = category(client, PERSONAL, "Restaurants & Coffee").json()
    groceries = category(client, PERSONAL, "Groceries").json()
    rows = by_description(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rows["SYNTHETIC BEANS #2231 TORONTO ON"]["id"], {"category_id": coffee["id"], "remember_category": True})
    rule = rules(client, PERSONAL)[0]
    changed = client.patch(f"/scopes/{PERSONAL}/vendor-rules/{rule['id']}", json={"category_id": groceries["id"]})
    assert changed.status_code == 200 and changed.json()["category_name"] == "Groceries"
    assert by_description(client, PERSONAL, batch["id"])["SYNTHETIC BEANS #4410 OTTAWA ON"]["category"]["name"] == "Groceries"
    assert json.loads(audit_payloads(db_path, "vendor_rule_saved")[-1])["category_id"] == groceries["id"]


def test_a_rule_cannot_point_at_an_inactive_or_foreign_category(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, STORES)
    coffee = category(client, PERSONAL, "Restaurants & Coffee").json()
    old = category(client, PERSONAL, "Old").json()
    client.post(f"/scopes/{PERSONAL}/categories/{old['id']}/deactivate")
    foreign = category(client, BUSINESS, "Business Coffee").json()
    row = by_description(client, PERSONAL, batch["id"])["SYNTHETIC BEANS #2231 TORONTO ON"]
    review(client, PERSONAL, row["id"], {"category_id": coffee["id"], "remember_category": True})
    rule = rules(client, PERSONAL)[0]
    path = f"/scopes/{PERSONAL}/vendor-rules/{rule['id']}"
    assert client.patch(path, json={"category_id": old["id"]}).status_code == 409
    assert client.patch(path, json={"category_id": foreign["id"]}).status_code == 404
    assert client.patch(f"/scopes/{BUSINESS}/vendor-rules/{rule['id']}", json={"category_id": foreign["id"]}).status_code == 404
    assert rules(client, PERSONAL)[0]["category_id"] == coffee["id"]


def test_rule_changes_never_touch_posted_transactions(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, STORES)
    chequing = account(client, PERSONAL)
    coffee = category(client, PERSONAL, "Restaurants & Coffee").json()
    groceries = category(client, PERSONAL, "Groceries").json()
    rows = records(client, PERSONAL, batch["id"])
    for row in rows:
        review(client, PERSONAL, row["id"], {"account_id": chequing["id"]})
    first = by_description(client, PERSONAL, batch["id"])["SYNTHETIC BEANS #2231 TORONTO ON"]
    review(client, PERSONAL, first["id"], {"category_id": coffee["id"], "remember_category": True})
    assert post(client, PERSONAL, batch["id"]).status_code == 200
    before = sqlite3.connect(db_path).execute("SELECT id, category_id FROM transactions ORDER BY id").fetchall()
    client.patch(f"/scopes/{PERSONAL}/vendor-rules/{rules(client, PERSONAL)[0]['id']}", json={"category_id": groceries["id"]})
    assert sqlite3.connect(db_path).execute("SELECT id, category_id FROM transactions ORDER BY id").fetchall() == before
    assert rules(client, PERSONAL)[0]["pending_matches"] == 0


# --- starter categories -----------------------------------------------------------------------------------------

def starter(client, scope):
    return client.post(f"/scopes/{scope}/categories/starter")


def test_starter_categories_are_added_once_per_scope(api):
    client, db_path, _ = api
    first = starter(client, PERSONAL)
    assert first.status_code == 200 and first.json()["created"] == len(STARTER_CATEGORIES) and first.json()["skipped"] == 0
    names = {c["name"] for c in client.get(f"/scopes/{PERSONAL}/categories").json()}
    assert names == set(STARTER_CATEGORIES)
    again = starter(client, PERSONAL).json()
    assert again["created"] == 0 and again["skipped"] == len(STARTER_CATEGORIES)
    assert len(client.get(f"/scopes/{PERSONAL}/categories").json()) == len(STARTER_CATEGORIES)
    assert client.get(f"/scopes/{BUSINESS}/categories").json() == []  # the other scope is untouched
    events = [json.loads(p) for p in audit_payloads(db_path, "starter_categories_added")]
    assert events == [{"scope_id": PERSONAL, "created": len(STARTER_CATEGORIES), "skipped": 0}]  # a no-op writes nothing


def test_starter_categories_never_rename_or_reactivate_the_users_own(api):
    client, _, _ = api
    mine = category(client, PERSONAL, "groceries").json()
    retired = category(client, PERSONAL, "FUEL").json()
    client.post(f"/scopes/{PERSONAL}/categories/{retired['id']}/deactivate")
    result = starter(client, PERSONAL).json()
    assert result["created"] == len(STARTER_CATEGORIES) - 2 and result["skipped"] == 2
    listed = {c["id"]: c for c in client.get(f"/scopes/{PERSONAL}/categories").json()}
    assert listed[mine["id"]]["name"] == "groceries" and listed[mine["id"]]["is_active"] is True
    assert listed[retired["id"]]["name"] == "FUEL" and listed[retired["id"]]["is_active"] is False


def test_starter_categories_hold_no_tax_meaning_and_add_no_tax_categories(api):
    client, _, _ = api
    starter(client, PERSONAL)
    assert client.get(f"/scopes/{PERSONAL}/tax-categories").json() == []
    lowered = " ".join(STARTER_CATEGORIES).casefold()
    for word in ("deductible", "hst", "gst", "itc", "transfer", "income", "refund", "uncategorized"):
        assert word not in lowered


def test_starter_categories_for_an_unknown_scope_are_not_found(api):
    client, _, _ = api
    assert starter(client, "no-such-scope").status_code == 404
