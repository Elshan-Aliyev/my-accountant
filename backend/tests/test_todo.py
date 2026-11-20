"""The To do list: what is waiting for the user in one scope, as counts."""

from test_categorization import category
from test_ledger_categories import save
from test_posting import post, ready_batch
from test_register import seed
from test_staged_review import BUSINESS, PERSONAL, account, api, import_csv  # noqa: F401  (``api`` is a fixture)
from test_staged_review import CLEAN


def todo(client, scope=PERSONAL):
    response = client.get(f"/scopes/{scope}/todo")
    assert response.status_code == 200, response.text
    return response.json()


def test_a_new_scope_only_has_getting_started_steps(api):
    client, _, _ = api
    body = todo(client)
    assert body["getting_started"] == {"has_account": False, "has_import": False, "has_posted": False}
    assert body["counts"] == {"rows_to_review": 0, "imports_to_finish": 0, "uncategorized": 0, "rule_fillable": 0, "flagged": 0,
                              "likely_duplicates": 0, "possible_duplicates": 0, "transfer_candidates": 0, "redundant_rules": 0}


def test_imported_rows_wait_for_review_until_posted(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    body = todo(client)
    assert body["getting_started"] == {"has_account": False, "has_import": True, "has_posted": False}
    assert body["counts"]["rows_to_review"] == 2 and body["counts"]["imports_to_finish"] == 1
    assert todo(client, BUSINESS)["counts"]["rows_to_review"] == 0


def test_posted_work_is_counted(api):
    client, db_path, _ = api
    batch, _ = ready_batch(api)
    post(client, PERSONAL, batch["id"])
    first, second, flagged = seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1000, None),
                                                      ("2026-03-03", "Synthetic Khorak Market", 1000, None),
                                                      ("2026-03-09", "Synthetic Olive Branch", 700, None)])
    client.patch(f"/scopes/{PERSONAL}/transactions/{flagged}", json={"flagged": True})
    body = todo(client)
    assert body["getting_started"] == {"has_account": True, "has_import": True, "has_posted": True}
    counts = body["counts"]
    assert counts["rows_to_review"] == 0 and counts["imports_to_finish"] == 0
    assert counts["uncategorized"] == 5 and counts["flagged"] == 1 and counts["likely_duplicates"] == 1
    groceries = category(client, PERSONAL, "Groceries").json()
    save(client, PERSONAL, [(first, groceries["id"])], remember=True)
    assert todo(client)["counts"]["rule_fillable"] == 1  # the second Khorak row: the new rule covers it


def test_redundant_rules_and_transfer_suggestions_are_counted(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2026-01-03", "Synthetic Transfer Out", 900, None)])
    seed(db_path, PERSONAL, [("2026-01-03", "Synthetic Transfer In", None, 900)])
    groceries = category(client, PERSONAL, "Groceries").json()
    for text in ("Synthetic Khorak", "Synthetic Khorak Market"):
        client.post(f"/scopes/{PERSONAL}/vendor-rules", json={"match_text": text, "category_id": groceries["id"]})
    counts = todo(client)["counts"]
    assert counts["transfer_candidates"] == 1 and counts["redundant_rules"] == 1


def test_unknown_scope(api):
    client, _, _ = api
    assert client.get("/scopes/nope/todo").status_code == 404
