"""Adding and editing vendor rules and merchant-list entries from Settings (synthetic data only)."""
import json
import sqlite3

import pytest
from test_categorization import audit_payloads, category, rules
from test_merchant_list import enable_with_starter, merchant_list
from test_staged_review import (  # noqa: F401  (``api`` is a fixture)
    BUSINESS,
    HEADER,
    PERSONAL,
    api,
    import_csv,
    records,
)

import accounting.db as db
from accounting.db import connect, migrate

ROWS = HEADER + ("2026-03-01,C-IDP PURCHASE-6181 SYNTHETIC KHORAK MARKET,TEST-ED,40.00,\n"
                 "2026-03-02,SYNTHETIC KHORAK #12 TORONTO ON,TEST-ED,12.00,\n"
                 "2026-03-03,SYNTHETIC KHORAKI BAKERY,TEST-ED,8.00,\n"
                 "2026-03-04,ESSO 4521 TORONTO ON,TEST-ED,60.00,\n"
                 "2026-03-05,SYNTHETIC CORNER DELI,TEST-ED,9.00,\n")


def categories_of(client, scope, batch_id):
    return {row["description"]: (row["category"]["name"], row["category"]["source"]) for row in records(client, scope, batch_id)}


def add_rule(client, scope, text, category_id):
    return client.post(f"/scopes/{scope}/vendor-rules", json={"match_text": text, "category_id": category_id})


def save_entry(client, scope, merchant, category_id):
    return client.put(f"/scopes/{scope}/merchant-list/entries", json={"merchant": merchant, "category_id": category_id})


def remove_entry(client, scope, merchant):
    return client.post(f"/scopes/{scope}/merchant-list/entries/remove", json={"merchant": merchant})


def entry(client, scope, key):
    return [e for e in merchant_list(client, scope).json()["entries"] if e["key"] == key][0]


# --- rules ------------------------------------------------------------------------------------------------------

def test_a_rule_typed_in_settings_matches_merchants_that_start_with_it(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    created = add_rule(client, PERSONAL, "  Synthetic   KHORAK ", groceries["id"])
    assert created.status_code == 201
    rule = created.json()
    assert (rule["match_text"], rule["category_name"], rule["pending_matches"]) == ("synthetic khorak", "Groceries", 2)
    shown = categories_of(client, PERSONAL, batch["id"])
    assert shown["C-IDP PURCHASE-6181 SYNTHETIC KHORAK MARKET"] == ("Groceries", "rule")
    assert shown["SYNTHETIC KHORAK #12 TORONTO ON"] == ("Groceries", "rule")
    assert shown["SYNTHETIC KHORAKI BAKERY"] == (None, None)  # whole words only
    assert all("khorak" not in p.casefold() for p in audit_payloads(db_path, "vendor_rule_saved"))


def test_a_typed_rule_drops_the_bank_code_and_store_number(api):
    client, _, _ = api
    groceries = category(client, PERSONAL, "Groceries").json()
    rule = add_rule(client, PERSONAL, "C-IDP PURCHASE-6181 SYNTHETIC KHORAK #12 TORONTO ON", groceries["id"]).json()
    assert rule["match_text"] == "synthetic khorak"


def test_the_longest_matching_rule_wins(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    eating_out = category(client, PERSONAL, "Eating out").json()
    add_rule(client, PERSONAL, "synthetic", eating_out["id"])
    add_rule(client, PERSONAL, "synthetic khorak", groceries["id"])
    shown = categories_of(client, PERSONAL, batch["id"])
    assert shown["SYNTHETIC KHORAK #12 TORONTO ON"] == ("Groceries", "rule")
    assert shown["SYNTHETIC CORNER DELI"] == ("Eating out", "rule")


@pytest.mark.parametrize("text", ["", "ab", "C-IDP PURCHASE-6181", "12345", "x" * 201])
def test_a_rule_needs_a_merchant_name(api, text):
    client, _, _ = api
    groceries = category(client, PERSONAL, "Groceries").json()
    assert add_rule(client, PERSONAL, text, groceries["id"]).status_code == 422
    assert rules(client, PERSONAL) == []


def test_a_rule_needs_an_active_category_of_its_scope_and_a_new_name(api):
    client, _, _ = api
    groceries = category(client, PERSONAL, "Groceries").json()
    old = category(client, PERSONAL, "Old").json()
    client.post(f"/scopes/{PERSONAL}/categories/{old['id']}/deactivate")
    foreign = category(client, BUSINESS, "Foreign").json()
    assert add_rule(client, PERSONAL, "synthetic khorak", old["id"]).status_code == 409
    assert add_rule(client, PERSONAL, "synthetic khorak", foreign["id"]).status_code == 404
    assert add_rule(client, "no-such-scope", "synthetic khorak", groceries["id"]).status_code == 404
    assert add_rule(client, PERSONAL, "synthetic khorak", groceries["id"]).status_code == 201
    duplicate = add_rule(client, PERSONAL, "SYNTHETIC KHORAK", groceries["id"])
    assert duplicate.status_code == 409 and "already" in duplicate.json()["detail"]


def test_editing_a_rules_text_replaces_it_and_keeps_the_old_one_in_history(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    eating_out = category(client, PERSONAL, "Eating out").json()
    old = add_rule(client, PERSONAL, "synthetic khoraki", groceries["id"]).json()
    changed = client.patch(f"/scopes/{PERSONAL}/vendor-rules/{old['id']}", json={"match_text": "synthetic corner", "category_id": eating_out["id"]})
    assert changed.status_code == 200
    new = changed.json()
    assert new["id"] != old["id"] and (new["match_text"], new["category_name"], new["is_active"]) == ("synthetic corner", "Eating out", True)
    listed = {r["id"]: r for r in rules(client, PERSONAL)}
    assert listed[old["id"]]["is_active"] is False and listed[new["id"]]["is_active"] is True
    shown = categories_of(client, PERSONAL, batch["id"])
    assert shown["SYNTHETIC KHORAKI BAKERY"] == (None, None) and shown["SYNTHETIC CORNER DELI"] == ("Eating out", "rule")
    assert len(audit_payloads(db_path, "vendor_rule_deactivated")) == 1
    assert all("corner" not in p.casefold() for p in audit_payloads(db_path, "vendor_rule_saved"))


def test_editing_only_the_text_keeps_the_category_and_unchanged_text_changes_nothing(api):
    client, _, _ = api
    groceries = category(client, PERSONAL, "Groceries").json()
    old = add_rule(client, PERSONAL, "synthetic khorak", groceries["id"]).json()
    same = client.patch(f"/scopes/{PERSONAL}/vendor-rules/{old['id']}", json={"match_text": "SYNTHETIC  Khorak"}).json()
    assert same["id"] == old["id"]
    moved = client.patch(f"/scopes/{PERSONAL}/vendor-rules/{old['id']}", json={"match_text": "synthetic khorak market"}).json()
    assert (moved["match_text"], moved["category_id"]) == ("synthetic khorak market", groceries["id"])


def test_a_rules_text_cannot_be_changed_to_another_rules(api):
    client, _, _ = api
    groceries = category(client, PERSONAL, "Groceries").json()
    first = add_rule(client, PERSONAL, "synthetic khorak", groceries["id"]).json()
    add_rule(client, PERSONAL, "synthetic corner", groceries["id"])
    path = f"/scopes/{PERSONAL}/vendor-rules/{first['id']}"
    assert client.patch(path, json={"match_text": "synthetic corner"}).status_code == 409
    assert client.patch(path, json={"match_text": "ab"}).status_code == 422
    assert client.patch(path, json={}).status_code == 422
    assert [r["match_text"] for r in rules(client, PERSONAL) if r["is_active"]] == ["synthetic corner", "synthetic khorak"]


# --- merchant list ------------------------------------------------------------------------------------------------

def test_a_built_in_merchants_category_can_be_changed_and_reset(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    enable_with_starter(client, PERSONAL)
    eating_out = category(client, PERSONAL, "Eating out").json()
    assert categories_of(client, PERSONAL, batch["id"])["ESSO 4521 TORONTO ON"] == ("Fuel", "builtin")
    assert save_entry(client, PERSONAL, "esso", eating_out["id"]).status_code == 200
    esso = entry(client, PERSONAL, "esso")
    assert (esso["category"], esso["default_category"], esso["custom"], esso["category_id"]) == ("Eating out", "Fuel", False, eating_out["id"])
    assert categories_of(client, PERSONAL, batch["id"])["ESSO 4521 TORONTO ON"] == ("Eating out", "builtin")
    assert entry(client, BUSINESS, "esso")["category"] == "Fuel"  # other scopes keep the list as it is
    assert remove_entry(client, PERSONAL, "esso").status_code == 200
    assert entry(client, PERSONAL, "esso")["category"] == "Fuel"
    assert categories_of(client, PERSONAL, batch["id"])["ESSO 4521 TORONTO ON"] == ("Fuel", "builtin")
    assert [json.loads(p)["custom"] for p in audit_payloads(db_path, "merchant_list_entry_saved")] == [False]


def test_choosing_the_built_in_category_again_is_a_reset(api):
    client, _, _ = api
    enable_with_starter(client, PERSONAL)
    fuel = [c for c in client.get(f"/scopes/{PERSONAL}/categories").json() if c["name"] == "Fuel"][0]
    eating_out = category(client, PERSONAL, "Eating out").json()
    save_entry(client, PERSONAL, "esso", eating_out["id"])
    save_entry(client, PERSONAL, "esso", fuel["id"])
    esso = entry(client, PERSONAL, "esso")
    assert esso["category"] == "Fuel" and esso["category_id"] is None


def test_the_user_can_add_their_own_merchants(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    enable_with_starter(client, PERSONAL)
    groceries = [c for c in client.get(f"/scopes/{PERSONAL}/categories").json() if c["name"] == "Groceries"][0]
    saved = save_entry(client, PERSONAL, "C-IDP PURCHASE-6181 Synthetic Khorak", groceries["id"])
    assert saved.status_code == 200
    mine = entry(client, PERSONAL, "synthetic khorak")
    assert (mine["custom"], mine["category"], mine["match"], mine["pending_matches"], mine["default_category"]) == (True, "Groceries", "prefix", 2, None)
    assert saved.json()["entries"][0]["key"] == "synthetic khorak"  # the user's own merchants come first
    shown = categories_of(client, PERSONAL, batch["id"])
    assert shown["SYNTHETIC KHORAK #12 TORONTO ON"] == ("Groceries", "builtin")
    assert shown["SYNTHETIC KHORAKI BAKERY"] == (None, None)
    assert merchant_list(client, BUSINESS).json()["entry_count"] == merchant_list(client, PERSONAL).json()["entry_count"] - 1
    assert remove_entry(client, PERSONAL, "synthetic khorak").status_code == 200
    assert categories_of(client, PERSONAL, batch["id"])["SYNTHETIC KHORAK #12 TORONTO ON"] == (None, None)
    assert all("khorak" not in p.casefold() for action in ("merchant_list_entry_saved", "merchant_list_entry_removed")
               for p in audit_payloads(db_path, action))


def test_own_merchants_follow_the_list_switch_and_rules_still_come_first(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    client.post(f"/scopes/{PERSONAL}/categories/starter")
    groceries = [c for c in client.get(f"/scopes/{PERSONAL}/categories").json() if c["name"] == "Groceries"][0]
    eating_out = category(client, PERSONAL, "Eating out").json()
    save_entry(client, PERSONAL, "synthetic khorak", groceries["id"])
    assert categories_of(client, PERSONAL, batch["id"])["SYNTHETIC KHORAK #12 TORONTO ON"] == (None, None)  # list off
    merchant_list(client, PERSONAL, {"enabled": True})
    assert categories_of(client, PERSONAL, batch["id"])["SYNTHETIC KHORAK #12 TORONTO ON"] == ("Groceries", "builtin")
    add_rule(client, PERSONAL, "synthetic khorak", eating_out["id"])
    assert categories_of(client, PERSONAL, batch["id"])["SYNTHETIC KHORAK #12 TORONTO ON"] == ("Eating out", "rule")


def test_an_own_merchant_with_an_inactive_category_does_not_apply(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, ROWS)
    enable_with_starter(client, PERSONAL)
    treats = category(client, PERSONAL, "Treats").json()
    save_entry(client, PERSONAL, "synthetic corner", treats["id"])
    client.post(f"/scopes/{PERSONAL}/categories/{treats['id']}/deactivate")
    assert entry(client, PERSONAL, "synthetic corner")["category_available"] is False
    assert categories_of(client, PERSONAL, batch["id"])["SYNTHETIC CORNER DELI"] == (None, None)


@pytest.mark.parametrize("merchant", ["", "ab", "C-IDP PURCHASE-6181", "x" * 101])
def test_a_merchant_needs_a_name(api, merchant):
    client, _, _ = api
    groceries = category(client, PERSONAL, "Groceries").json()
    assert save_entry(client, PERSONAL, merchant, groceries["id"]).status_code == 422


def test_merchant_changes_need_an_active_category_of_the_scope_and_a_known_entry_to_remove(api):
    client, _, _ = api
    old = category(client, PERSONAL, "Old").json()
    client.post(f"/scopes/{PERSONAL}/categories/{old['id']}/deactivate")
    foreign = category(client, BUSINESS, "Foreign").json()
    assert save_entry(client, PERSONAL, "synthetic corner", old["id"]).status_code == 409
    assert save_entry(client, PERSONAL, "synthetic corner", foreign["id"]).status_code == 404
    assert remove_entry(client, PERSONAL, "synthetic corner").status_code == 404
    assert remove_entry(client, PERSONAL, "esso").status_code == 404  # nothing changed to reset
    assert save_entry(client, "no-such-scope", "synthetic corner", old["id"]).status_code == 404


def test_migration_12_adds_an_empty_entries_table(tmp_path, monkeypatch):
    real = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", 11)
    connection = connect(tmp_path / "v11.sqlite3")
    migrate(connection)
    monkeypatch.setattr(db, "SCHEMA_VERSION", real)
    migrate(connection, tmp_path / "backups")
    assert connection.execute("SELECT COUNT(*) FROM merchant_list_entries").fetchone()[0] == 0
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("INSERT INTO merchant_list_entries(scope_id, merchant_key, category_id, match) VALUES ('nope', 'abc', 'x', 'prefix')")
    connection.close()


# --- rules covered by a shorter rule --------------------------------------------------------------------------------

TOWN = HEADER + ("2026-03-06,SYNTHETIC SHOPPER TORONTO,TEST-ED,15.00,\n"
                 "2026-03-07,SYNTHETIC SHOPPER MARKHAM,TEST-ED,25.00,\n")


def test_remembering_does_not_add_a_rule_a_shorter_one_already_covers(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, TOWN)
    shopping = category(client, PERSONAL, "Shopping").json()
    gifts = category(client, PERSONAL, "Gifts").json()
    add_rule(client, PERSONAL, "synthetic shopper", shopping["id"])
    toronto, markham = records(client, PERSONAL, batch["id"])
    from test_staged_review import review
    review(client, PERSONAL, toronto["id"], {"category_id": shopping["id"], "remember_category": True})
    assert [r["match_text"] for r in rules(client, PERSONAL)] == ["synthetic shopper"]
    review(client, PERSONAL, markham["id"], {"category_id": gifts["id"], "remember_category": True})  # a real exception
    assert sorted(r["match_text"] for r in rules(client, PERSONAL)) == ["synthetic shopper", "synthetic shopper markham"]


def test_rules_a_shorter_rule_covers_are_flagged_and_can_be_stopped_together(api):
    client, db_path, _ = api
    shopping = category(client, PERSONAL, "Shopping").json()
    gifts = category(client, PERSONAL, "Gifts").json()
    connection = sqlite3.connect(db_path)  # rules learned before a shorter rule covered them
    for rule_id, key, category_id in (("r1", "synthetic shopper", shopping["id"]), ("r2", "synthetic shopper toronto", shopping["id"]),
                                      ("r3", "synthetic shopper markham", gifts["id"]), ("r4", "synthetic shopper toronto east", shopping["id"])):
        connection.execute("INSERT INTO vendor_rules(id, scope_id, match_key, category_id) VALUES (?, ?, ?, ?)", (rule_id, PERSONAL, key, category_id))
    connection.commit()
    connection.close()
    covered = {r["id"]: r["covered_by"] for r in rules(client, PERSONAL)}
    assert covered == {"r1": None, "r2": "synthetic shopper", "r3": None, "r4": "synthetic shopper toronto"}
    stopped = client.post(f"/scopes/{PERSONAL}/vendor-rules/stop-covered")
    assert stopped.status_code == 200 and stopped.json() == {"stopped": 2}
    assert sorted(r["id"] for r in rules(client, PERSONAL) if r["is_active"]) == ["r1", "r3"]
    assert len(audit_payloads(db_path, "vendor_rule_deactivated")) == 2
    assert client.post(f"/scopes/{PERSONAL}/vendor-rules/stop-covered").json() == {"stopped": 0}
    assert client.post("/scopes/no-such-scope/vendor-rules/stop-covered").status_code == 404
