"""Sprint 4: scope-owned expense categories and exact vendor rules, applied in the review layer and posted."""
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

COFFEE = HEADER + ("2026-03-01,Synthetic Coffee Shop,TEST-CAT,4.50,\n"
                   "2026-03-02,Synthetic Office Supply,TEST-CAT,20.00,\n"
                   "2026-03-03,synthetic  coffee SHOP,TEST-CAT,5.25,\n")
NOT_FOUND = {"detail": "Category not found"}


def category(client, scope, name):
    return client.post(f"/scopes/{scope}/categories", json={"name": name})


def rules(client, scope):
    return client.get(f"/scopes/{scope}/vendor-rules").json()


def by_description(client, scope, batch_id):
    return {row["description"]: row for row in records(client, scope, batch_id)}


def audit_payloads(db_path, action):
    connection = sqlite3.connect(db_path)
    rows = [r[0] for r in connection.execute("SELECT after_json FROM audit_events WHERE action=? ORDER BY rowid", (action,))]
    connection.close()
    return rows


# --- categories -----------------------------------------------------------------------------------------------

def test_categories_are_created_listed_renamed_and_deactivated(api):
    client, db_path, _ = api
    created = category(client, PERSONAL, "  Meals   and  Coffee ")
    assert created.status_code == 201
    meals = created.json()
    assert (meals["name"], meals["scope_id"], meals["is_active"]) == ("Meals and Coffee", PERSONAL, True)
    assert category(client, PERSONAL, "meals AND coffee").status_code == 409  # case-insensitive duplicate
    category(client, PERSONAL, "Office")
    renamed = client.patch(f"/scopes/{PERSONAL}/categories/{meals['id']}", json={"name": "Meals"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Meals"
    assert client.post(f"/scopes/{PERSONAL}/categories/{meals['id']}/deactivate").json()["is_active"] is False
    listed = client.get(f"/scopes/{PERSONAL}/categories").json()
    assert [(c["name"], c["is_active"]) for c in listed] == [("Office", True), ("Meals", False)]
    for action in ("category_created", "category_updated", "category_deactivated"):
        assert audit_payloads(db_path, action) and all("Meals" not in p for p in audit_payloads(db_path, action))  # no names in audit


@pytest.mark.parametrize("body", [{"name": ""}, {"name": "x" * 81}, {"name": "ok", "scope_id": BUSINESS}, {"name": "bad\x07"}])
def test_invalid_category_input_is_rejected(api, body):
    client, _, _ = api
    response = client.post(f"/scopes/{PERSONAL}/categories", json=body)
    assert response.status_code == 422
    if "scope_id" not in body:
        assert response.json()["detail"][0]["msg"] == "Value error, Enter a category name of 1 to 80 characters."


def test_categories_are_isolated_by_scope(api):
    client, _, _ = api
    business = category(client, BUSINESS, "Equipment").json()
    assert category(client, PERSONAL, "Equipment").status_code == 201  # same name is fine in another scope
    assert client.get(f"/scopes/{PERSONAL}/categories").json()[0]["id"] != business["id"]
    for response in (client.patch(f"/scopes/{PERSONAL}/categories/{business['id']}", json={"name": "Taken"}),
                     client.post(f"/scopes/{PERSONAL}/categories/{business['id']}/deactivate"),
                     client.get("/scopes/no-such-scope/categories")):
        assert (response.status_code, response.json()) == (404, NOT_FOUND)


# --- review layer -------------------------------------------------------------------------------------------

def test_a_category_is_assigned_in_review_without_touching_staged_values(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, COFFEE)
    meals = category(client, PERSONAL, "Meals").json()
    row = by_description(client, PERSONAL, batch["id"])["Synthetic Office Supply"]
    saved = review(client, PERSONAL, row["id"], {"category_id": meals["id"]}).json()
    assert saved["review"]["category_id"] == meals["id"]
    assert saved["category"] == {"id": meals["id"], "name": "Meals", "source": "user", "rule_id": None, "rule_match": None, "overrides": None}
    assert saved["description"] == "Synthetic Office Supply"
    assert review(client, PERSONAL, row["id"], {"category_id": None}).json()["category"] == {"id": None, "name": None, "source": None, "rule_id": None, "rule_match": None, "overrides": None}
    assert '"changed_fields": ["category_id"]' in audit_payloads(db_path, "staged_row_reviewed")[-1]


def test_foreign_unknown_or_inactive_categories_are_refused(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, COFFEE)
    row = records(client, PERSONAL, batch["id"])[0]
    foreign = category(client, BUSINESS, "Business Only").json()
    for category_id in (foreign["id"], str(uuid.uuid4())):
        response = review(client, PERSONAL, row["id"], {"category_id": category_id})
        assert response.status_code == 404
    closed = category(client, PERSONAL, "Closed").json()
    client.post(f"/scopes/{PERSONAL}/categories/{closed['id']}/deactivate")
    assert review(client, PERSONAL, row["id"], {"category_id": closed["id"]}).status_code == 409


def test_a_category_deactivated_after_assignment_blocks_posting(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, HEADER + "2026-03-04,Synthetic Taxi,TEST-CAT,9.00,\n")
    (row,) = records(client, PERSONAL, batch["id"])
    chequing, travel = account(client, PERSONAL), category(client, PERSONAL, "Travel").json()
    review(client, PERSONAL, row["id"], {"account_id": chequing["id"], "category_id": travel["id"]})
    client.post(f"/scopes/{PERSONAL}/categories/{travel['id']}/deactivate")
    result = validation(client, PERSONAL, batch["id"])
    assert result["ready"] is False and [f["code"] for f in result["rows"][0]["findings"]] == ["category_inactive"]
    assert post(client, PERSONAL, batch["id"]).status_code == 409


# --- vendor rules -------------------------------------------------------------------------------------------

def test_remembering_a_category_creates_an_exact_rule_for_matching_descriptions(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, COFFEE)
    meals = category(client, PERSONAL, "Meals").json()
    rows = by_description(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rows["Synthetic Coffee Shop"]["id"], {"category_id": meals["id"], "remember_category": True})
    (rule,) = rules(client, PERSONAL)
    assert (rule["match_text"], rule["category_id"], rule["category_name"], rule["is_active"]) == ("synthetic coffee shop", meals["id"], "Meals", True)
    after = by_description(client, PERSONAL, batch["id"])
    other = after["synthetic  coffee SHOP"]  # whitespace and case differ, the normalized text is identical
    assert other["category"] == {"id": meals["id"], "name": "Meals", "source": "rule", "rule_id": rule["id"], "rule_match": "synthetic coffee shop", "overrides": None}
    assert other["review"]["category_id"] is None  # a rule suggestion is not written into the row's review
    assert after["Synthetic Office Supply"]["category"]["id"] is None  # no fuzzy matching
    assert audit_payloads(db_path, "vendor_rule_saved")


def test_an_explicit_choice_overrides_the_rule_and_corrections_change_what_matches(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, COFFEE)
    meals, office = category(client, PERSONAL, "Meals").json(), category(client, PERSONAL, "Office").json()
    rows = by_description(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rows["Synthetic Coffee Shop"]["id"], {"category_id": meals["id"], "remember_category": True})
    other = rows["synthetic  coffee SHOP"]
    assert review(client, PERSONAL, other["id"], {"category_id": office["id"]}).json()["category"]["source"] == "user"
    supply = rows["Synthetic Office Supply"]
    moved = review(client, PERSONAL, supply["id"], {"description": "Synthetic Coffee Shop"}).json()  # corrected description now matches
    assert moved["category"]["source"] == "rule" and moved["category"]["name"] == "Meals"


def test_remembering_again_repoints_the_rule_and_deactivated_rules_stop_applying(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, COFFEE)
    meals, snacks = category(client, PERSONAL, "Meals").json(), category(client, PERSONAL, "Snacks").json()
    rows = by_description(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rows["Synthetic Coffee Shop"]["id"], {"category_id": meals["id"], "remember_category": True})
    review(client, PERSONAL, rows["Synthetic Coffee Shop"]["id"], {"category_id": snacks["id"], "remember_category": True})
    (rule,) = [r for r in rules(client, PERSONAL) if r["is_active"]]
    assert rule["category_name"] == "Snacks"
    assert by_description(client, PERSONAL, batch["id"])["synthetic  coffee SHOP"]["category"]["name"] == "Snacks"
    assert client.post(f"/scopes/{PERSONAL}/vendor-rules/{rule['id']}/deactivate").json()["is_active"] is False
    assert by_description(client, PERSONAL, batch["id"])["synthetic  coffee SHOP"]["category"]["source"] is None
    client.post(f"/scopes/{PERSONAL}/vendor-rules/{rule['id']}/deactivate")  # repeating it changes nothing


def test_a_rule_to_a_deactivated_category_is_ignored(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, COFFEE)
    meals = category(client, PERSONAL, "Meals").json()
    rows = by_description(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rows["Synthetic Coffee Shop"]["id"], {"category_id": meals["id"], "remember_category": True})
    client.post(f"/scopes/{PERSONAL}/categories/{meals['id']}/deactivate")
    other = by_description(client, PERSONAL, batch["id"])["synthetic  coffee SHOP"]
    assert other["category"]["source"] is None and other["findings"] == [f for f in other["findings"] if f["code"] != "category_inactive"]


def test_remember_needs_a_category_and_a_description(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, COFFEE)
    row = records(client, PERSONAL, batch["id"])[0]
    response = review(client, PERSONAL, row["id"], {"remember_category": True})
    assert response.status_code == 409 and rules(client, PERSONAL) == []


def test_rules_never_cross_scopes(api):
    client, _, _ = api
    personal = import_csv(api, PERSONAL, COFFEE)
    business = import_csv(api, BUSINESS, COFFEE.replace("TEST-CAT", "TEST-BIZ"))
    meals = category(client, PERSONAL, "Meals").json()
    row = by_description(client, PERSONAL, personal["id"])["Synthetic Coffee Shop"]
    review(client, PERSONAL, row["id"], {"category_id": meals["id"], "remember_category": True})
    assert rules(client, BUSINESS) == []
    assert all(r["category"]["source"] is None for r in records(client, BUSINESS, business["id"]))
    rule_id = rules(client, PERSONAL)[0]["id"]
    response = client.post(f"/scopes/{BUSINESS}/vendor-rules/{rule_id}/deactivate")
    assert response.status_code == 404 and rules(client, PERSONAL)[0]["is_active"] is True


# --- posting and the register -------------------------------------------------------------------------------

def test_posting_records_the_effective_category_and_the_register_shows_it(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, COFFEE)
    chequing = account(client, PERSONAL)
    meals, office = category(client, PERSONAL, "Meals").json(), category(client, PERSONAL, "Office").json()
    rows = by_description(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rows["Synthetic Coffee Shop"]["id"], {"account_id": chequing["id"], "category_id": meals["id"], "remember_category": True})
    review(client, PERSONAL, rows["synthetic  coffee SHOP"]["id"], {"account_id": chequing["id"]})  # categorized by the rule
    review(client, PERSONAL, rows["Synthetic Office Supply"]["id"], {"account_id": chequing["id"]})  # left uncategorized
    assert post(client, PERSONAL, batch["id"]).status_code == 200
    register = {item["cells"][2]: item["cells"] for item in client.get(f"/scopes/{PERSONAL}/transactions").json()["items"]}
    assert register["Synthetic Coffee Shop"][3] == "Meals" and register["synthetic  coffee SHOP"][3] == "Meals"
    assert register["Synthetic Office Supply"][3] is None  # shown as Uncategorized
    for cells in register.values():  # tax stays undetermined: categorizing never invents tax values
        assert (cells[4], cells[7], cells[8], cells[9], cells[10], cells[11]) == (None, None, None, None, "undetermined", None)
    posted = audit_payloads(db_path, "transaction_posted")
    assert sum('"category_source": "rule"' in p for p in posted) == 1 and sum('"category_source": "user"' in p for p in posted) == 1
    # Posted rows are frozen: the category can no longer change, and later rule changes do not touch the ledger.
    assert review(client, PERSONAL, rows["Synthetic Coffee Shop"]["id"], {"category_id": office["id"]}).status_code == 409
    client.post(f"/scopes/{PERSONAL}/vendor-rules/{rules(client, PERSONAL)[0]['id']}/deactivate")
    after = {item["cells"][2]: item["cells"][3] for item in client.get(f"/scopes/{PERSONAL}/transactions").json()["items"]}
    assert after["synthetic  coffee SHOP"] == "Meals"


def test_category_routes_require_the_run_token(api):
    client, _, _ = api
    assert client.get(f"/scopes/{PERSONAL}/categories", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get(f"/scopes/{PERSONAL}/vendor-rules", headers={"Authorization": "Bearer wrong"}).status_code == 401
