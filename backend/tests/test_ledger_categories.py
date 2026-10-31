"""Changing the category of posted transactions: find them by description, pick many, set one category."""

import json
import sqlite3

import pytest

from test_categorization import category, rules
from test_register import ledger, register, seed
from test_staged_review import BUSINESS, PERSONAL, api  # noqa: F401  (``api`` is a fixture)

ROWS = [
    ("2026-01-03", "KHORAK MARKET #112 TORONTO ON", 2500, None),
    ("2026-01-05", "Khorak Market #87 Toronto ON", 1800, None),
    ("2026-01-07", "Synthetic Coffee House", 450, None),
    ("2026-01-09", "Synthetic 100% Refund_desk", None, 900),
]


def ids_of(client, scope, **params):
    return client.get(f"/scopes/{scope}/transactions/ids", params=params)


def save(client, scope, changes, remember=False):
    return client.post(f"/scopes/{scope}/transactions/category",
                       json={"changes": [{"transaction_id": tx, "category_id": cat} for tx, cat in changes], "remember": remember})


def set_category(client, scope, transaction_ids, category_id, remember=False):
    return save(client, scope, [(tx, category_id) for tx in dict.fromkeys(transaction_ids)], remember)


def categories_in_ledger(db_path):
    connection = sqlite3.connect(db_path)
    rows = dict(connection.execute("SELECT description, category_id FROM transactions"))
    connection.close()
    return rows


def audit(db_path, action):
    connection = sqlite3.connect(db_path)
    rows = connection.execute("SELECT entity_id, before_json, after_json FROM audit_events WHERE action = ? ORDER BY rowid", (action,)).fetchall()
    connection.close()
    return rows


def test_search_finds_descriptions_ignoring_case_and_reports_the_match_count(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS)
    body = register(client, PERSONAL, search="khorak").json()
    assert body["total"] == 2
    assert [item["cells"][2] for item in body["items"]] == ["Khorak Market #87 Toronto ON", "KHORAK MARKET #112 TORONTO ON"]
    assert all(item["category_id"] is None for item in body["items"])


def test_search_treats_wildcards_as_plain_text(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS)
    assert register(client, PERSONAL, search="100%").json()["total"] == 1
    assert register(client, PERSONAL, search="d_sk").json()["total"] == 0
    assert register(client, PERSONAL, search="_desk").json()["total"] == 1


def test_filter_by_uncategorized_or_one_category(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    assert set_category(client, PERSONAL, ids[:1], groceries["id"]).status_code == 200
    assert register(client, PERSONAL, category="none").json()["total"] == 3
    only = register(client, PERSONAL, category=groceries["id"]).json()
    assert only["total"] == 1 and only["items"][0]["cells"][3] == "Groceries" and only["items"][0]["category_id"] == groceries["id"]
    assert register(client, PERSONAL, search="khorak", category="none").json()["total"] == 1


def test_ids_lists_every_match_across_pages(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, [(f"2026-02-{day:02d}", f"Khorak {day}", 100, None) for day in range(1, 29)] + ROWS[2:3])
    body = ids_of(client, PERSONAL, search="KHORAK").json()
    assert body["total"] == 28 and sorted(i["id"] for i in body["items"]) == sorted(ids[:28]) and {i["category_id"] for i in body["items"]} == {None}
    assert register(client, PERSONAL, search="khorak", page_size=5).json()["total"] == 28


def test_setting_a_category_on_many_changes_only_that_column(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    matches = [i["id"] for i in ids_of(client, PERSONAL, search="khorak").json()["items"]]
    before = ledger(db_path)
    result = set_category(client, PERSONAL, matches, groceries["id"]).json()
    assert result == {"changed": 2, "unchanged": 0, "rules_saved": 0, "also_applied": 0}
    after = ledger(db_path)
    columns = [d[0] for d in sqlite3.connect(db_path).execute("SELECT * FROM transactions").description]
    category_column, updated_column = columns.index("category_id"), columns.index("updated_at")
    for old, new in zip(before, after):
        changed = {i for i, (a, b) in enumerate(zip(old, new)) if a != b}
        assert changed <= {category_column, updated_column}
    assert categories_in_ledger(db_path) == {ROWS[0][1]: groceries["id"], ROWS[1][1]: groceries["id"], ROWS[2][1]: None, ROWS[3][1]: None}
    again = set_category(client, PERSONAL, [ids[0], ids[2]], groceries["id"]).json()
    assert again == {"changed": 1, "unchanged": 1, "rules_saved": 0, "also_applied": 0}


def test_one_save_can_hold_different_categories(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    coffee = category(client, PERSONAL, "Restaurants & Coffee").json()
    result = save(client, PERSONAL, [(ids[0], groceries["id"]), (ids[2], coffee["id"]), (ids[3], None)]).json()
    assert result == {"changed": 2, "unchanged": 1, "rules_saved": 0, "also_applied": 0}
    assert categories_in_ledger(db_path) == {ROWS[0][1]: groceries["id"], ROWS[1][1]: None, ROWS[2][1]: coffee["id"], ROWS[3][1]: None}


def test_the_same_transaction_twice_in_one_save_is_refused(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    before = ledger(db_path)
    response = save(client, PERSONAL, [(ids[0], groceries["id"]), (ids[0], None)])
    assert response.status_code == 422 and ledger(db_path) == before


def test_remember_skips_a_merchant_given_different_categories(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    coffee = category(client, PERSONAL, "Restaurants & Coffee").json()
    result = save(client, PERSONAL, [(ids[0], groceries["id"]), (ids[1], coffee["id"]), (ids[2], coffee["id"])], remember=True).json()
    assert result == {"changed": 3, "unchanged": 0, "rules_saved": 1, "also_applied": 0}
    assert [(r["match_text"], r["category_id"]) for r in rules(client, PERSONAL)] == [("synthetic coffee house", coffee["id"])]


def test_each_change_is_audited_with_ids_only(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    set_category(client, PERSONAL, ids[:2], groceries["id"])
    set_category(client, PERSONAL, ids[:1], None)
    events = audit(db_path, "transaction_category_changed")
    assert [(e[0], json.loads(e[1]), json.loads(e[2])) for e in events] == [
        (ids[0], {"category_id": None}, {"scope_id": PERSONAL, "category_id": groceries["id"]}),
        (ids[1], {"category_id": None}, {"scope_id": PERSONAL, "category_id": groceries["id"]}),
        (ids[0], {"category_id": groceries["id"]}, {"scope_id": PERSONAL, "category_id": None}),
    ]
    assert "khorak" not in json.dumps(events).casefold()


def test_clearing_makes_transactions_uncategorized_and_reports_follow(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    set_category(client, PERSONAL, ids[:2], groceries["id"])
    summary = client.get(f"/scopes/{PERSONAL}/reports/category-summary").json()["currencies"][0]["categories"]
    assert next(c for c in summary if c["category_id"] == groceries["id"])["transaction_count"] == 2
    set_category(client, PERSONAL, ids[:2], None)
    assert register(client, PERSONAL, category="none").json()["total"] == 4


def test_remember_saves_one_rule_per_merchant(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    result = set_category(client, PERSONAL, ids[:2], groceries["id"], remember=True).json()
    assert result == {"changed": 2, "unchanged": 0, "rules_saved": 1, "also_applied": 0}
    assert [(r["match_text"], r["category_id"]) for r in rules(client, PERSONAL)] == [("khorak market", groceries["id"])]


def test_remember_never_saves_a_rule_for_uncategorized(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    set_category(client, PERSONAL, ids[:1], groceries["id"])
    assert set_category(client, PERSONAL, ids[:1], None, remember=True).json() == {"changed": 1, "unchanged": 0, "rules_saved": 0, "also_applied": 0}
    assert rules(client, PERSONAL) == []


def test_inactive_or_foreign_categories_are_refused_and_nothing_changes(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    old = category(client, PERSONAL, "Synthetic Old").json()
    client.post(f"/scopes/{PERSONAL}/categories/{old['id']}/deactivate")
    foreign = category(client, BUSINESS, "Synthetic Business").json()
    before = ledger(db_path)
    assert set_category(client, PERSONAL, ids, old["id"]).status_code == 409
    assert set_category(client, PERSONAL, ids, foreign["id"]).status_code == 404
    assert ledger(db_path) == before


def test_a_transaction_of_another_scope_fails_the_whole_request(api):
    client, db_path, _ = api
    mine = seed(db_path, PERSONAL, ROWS)
    theirs = seed(db_path, BUSINESS, ROWS[:1])
    groceries = category(client, PERSONAL, "Groceries").json()
    before = ledger(db_path)
    response = set_category(client, PERSONAL, mine + theirs, groceries["id"])
    assert response.status_code == 404 and response.json() == {"detail": "Transaction not found"}
    assert ledger(db_path) == before


@pytest.mark.parametrize("body", [
    {"changes": []},
    {"changes": [{"transaction_id": f"x{i}", "category_id": None} for i in range(10001)]},
    {"changes": [{"transaction_id": "x", "category_id": None}], "extra": 1},
    {"changes": [{"transaction_id": "x"}]},
    {"transaction_ids": ["x"], "category_id": None},
])
def test_invalid_requests_are_rejected(api, body):
    client, _, _ = api
    assert client.post(f"/scopes/{PERSONAL}/transactions/category", json=body).status_code == 422


def test_unknown_scope_is_not_found(api):
    client, _, _ = api
    assert register(client, "nope", search="x").status_code == 404
    assert ids_of(client, "nope").status_code == 404
    assert set_category(client, "nope", ["x"], None).status_code == 404


def test_unknown_category_filter_matches_nothing(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS)
    assert register(client, PERSONAL, category="no-such-id").json()["total"] == 0


def test_apply_to_uncategorized_also_sets_other_uncategorized_rows_of_the_same_merchant(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS + [("2026-01-11", "Khorak Market #5 Toronto ON", 700, None)])
    groceries = category(client, PERSONAL, "Groceries").json()
    coffee = category(client, PERSONAL, "Restaurants & Coffee").json()
    set_category(client, PERSONAL, ids[4:5], coffee["id"])  # already categorized: never touched
    response = client.post(f"/scopes/{PERSONAL}/transactions/category", json={
        "changes": [{"transaction_id": ids[0], "category_id": groceries["id"]}], "apply_to_uncategorized": True})
    assert response.json() == {"changed": 1, "unchanged": 0, "rules_saved": 0, "also_applied": 1}
    assert categories_in_ledger(db_path) == {ROWS[0][1]: groceries["id"], ROWS[1][1]: groceries["id"], ROWS[2][1]: None,
                                             ROWS[3][1]: None, "Khorak Market #5 Toronto ON": coffee["id"]}
    assert rules(client, PERSONAL) == []
    assert len(audit(db_path, "transaction_category_changed")) == 3


def test_apply_to_uncategorized_skips_merchants_given_different_categories(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS + [("2026-01-11", "Khorak Market #5 Toronto ON", 700, None)])
    groceries = category(client, PERSONAL, "Groceries").json()
    coffee = category(client, PERSONAL, "Restaurants & Coffee").json()
    response = client.post(f"/scopes/{PERSONAL}/transactions/category", json={
        "changes": [{"transaction_id": ids[0], "category_id": groceries["id"]}, {"transaction_id": ids[1], "category_id": coffee["id"]}],
        "apply_to_uncategorized": True})
    assert response.json()["also_applied"] == 0
    assert categories_in_ledger(db_path)["Khorak Market #5 Toronto ON"] is None


def test_rule_matches_lists_uncategorized_posted_rows_an_active_rule_covers(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    set_category(client, PERSONAL, ids[:1], groceries["id"], remember=True)  # rule "khorak market"
    body = client.get(f"/scopes/{PERSONAL}/transactions/rule-matches").json()
    assert body["total"] == 1
    assert body["items"] == [{"id": ids[1], "category_id": groceries["id"], "currency": "CAD", "withdrawal_minor": 1800, "deposit_minor": None}]
    assert client.get(f"/scopes/{BUSINESS}/transactions/rule-matches").json() == {"scope_id": BUSINESS, "total": 0, "items": []}
    assert client.get("/scopes/nope/transactions/rule-matches").status_code == 404


def test_rule_matches_ignore_stopped_rules_and_inactive_categories(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    set_category(client, PERSONAL, ids[:1], groceries["id"], remember=True)
    client.post(f"/scopes/{PERSONAL}/categories/{groceries['id']}/deactivate")
    assert client.get(f"/scopes/{PERSONAL}/transactions/rule-matches").json()["total"] == 0


def test_remember_does_not_add_a_rule_a_shorter_one_already_covers(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    groceries = category(client, PERSONAL, "Groceries").json()
    assert client.post(f"/scopes/{PERSONAL}/vendor-rules", json={"match_text": "khorak", "category_id": groceries["id"]}).status_code == 201
    result = set_category(client, PERSONAL, ids[:2], groceries["id"], remember=True).json()
    assert result["rules_saved"] == 0
    assert [r["match_text"] for r in rules(client, PERSONAL)] == ["khorak"]
