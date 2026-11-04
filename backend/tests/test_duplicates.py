"""Finding transactions posted twice, removing the extra copies (reversibly), and dismissing groups that are not duplicates."""

import json
import sqlite3

from test_categorization import category
from test_ledger_categories import audit, save
from test_posting import post, ready_batch
from test_register import register, seed
from test_staged_review import BUSINESS, HEADER, PERSONAL, api  # noqa: F401  (``api`` is a fixture)


def find(client, scope=PERSONAL):
    response = client.get(f"/scopes/{scope}/duplicates")
    assert response.status_code == 200, response.text
    return response.json()


def remove(client, ids, scope=PERSONAL):
    return client.post(f"/scopes/{scope}/transactions/remove", json={"transaction_ids": ids})


def restore(client, ids, scope=PERSONAL):
    return client.post(f"/scopes/{scope}/transactions/restore", json={"transaction_ids": ids})


def dismiss(client, ids, scope=PERSONAL):
    return client.post(f"/scopes/{scope}/duplicates/dismiss", json={"transaction_ids": ids})


def ids_in(group):
    return sorted(item["id"] for item in group["items"])


# --- finding -------------------------------------------------------------------------------------------------

def test_the_same_purchase_imported_twice_is_a_likely_duplicate_with_one_copy_ticked(api):
    client, db_path, _ = api
    [first] = seed(db_path, PERSONAL, [("2026-03-02", "AMZN MKTP CA*2K4LM8RT1", 4599, None)])
    [second] = seed(db_path, PERSONAL, [("2026-03-02", "Amzn Mktp CA*9ZZ81QQ2", 4599, None)])
    body = find(client)
    assert body["total"] == 1
    [group] = body["groups"]
    assert group["confidence"] == "likely" and ids_in(group) == sorted([first, second])
    assert group["keep_id"] == first  # nothing to choose between them: the one posted first is kept
    assert sorted(group["remove_ids"]) == [second]
    item = next(i for i in group["items"] if i["id"] == second)
    assert item["description"] == "Amzn Mktp CA*9ZZ81QQ2" and item["amount_minor"] == 4599 and item["direction"] == "debit"


def test_dates_up_to_three_days_apart_still_match_but_not_four(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1000, None)])
    seed(db_path, PERSONAL, [("2026-03-05", "Synthetic Khorak Market", 1000, None)])
    seed(db_path, PERSONAL, [("2026-03-20", "Synthetic Olive Branch", 2000, None)])
    seed(db_path, PERSONAL, [("2026-03-24", "Synthetic Olive Branch", 2000, None)])
    [group] = find(client)["groups"]
    assert {i["description"] for i in group["items"]} == {"Synthetic Khorak Market"}


def test_different_amounts_directions_or_currencies_never_match(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1000, None), ("2026-03-02", "Synthetic Refund", None, 500)])
    seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1001, None), ("2026-03-02", "Synthetic Refund", 500, None)])
    assert find(client)["total"] == 0


def test_same_day_same_amount_with_a_different_description_is_only_possible_and_nothing_is_ticked(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1000, None), ("2026-03-02", "Synthetic Payment Thank You", 1000, None)])
    [group] = find(client)["groups"]
    assert group["confidence"] == "possible" and group["remove_ids"] == []
    seed(db_path, PERSONAL, [("2026-03-09", "Synthetic Gym", 3000, None)])
    seed(db_path, PERSONAL, [("2026-03-09", "Synthetic Bakery", 3000, None)])  # other account, other name: not even possible
    assert find(client)["total"] == 1


def test_lines_of_one_statement_file_are_never_duplicates_of_each_other(api):
    client, _, _ = api
    content = HEADER + "2026-02-01,Synthetic Coffee,TEST-REV,4.50,\n2026-02-01,Synthetic Coffee,TEST-REV,4.50,\n"
    batch, _ = ready_batch(api, content=content)
    assert post(client, PERSONAL, batch["id"]).status_code == 200
    assert find(client)["total"] == 0


def test_the_copy_you_worked_on_is_the_one_kept(api):
    client, db_path, _ = api
    [plain] = seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1000, None)])
    [chosen] = seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1000, None)])
    groceries = category(client, PERSONAL, "Groceries").json()
    save(client, PERSONAL, [(chosen, groceries["id"])])
    [group] = find(client)["groups"]
    assert group["keep_id"] == chosen and group["remove_ids"] == [plain]


def test_groups_are_kept_to_their_own_scope(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1000, None)])
    seed(db_path, BUSINESS, [("2026-03-02", "Synthetic Khorak Market", 1000, None)])
    assert find(client)["total"] == 0 and find(client, BUSINESS)["total"] == 0
    assert client.get("/scopes/nope/duplicates").status_code == 404


# --- removing and restoring ----------------------------------------------------------------------------------

def test_a_removed_copy_leaves_the_register_totals_reports_and_exports_and_can_be_restored(api):
    client, db_path, _ = api
    [keep] = seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1000, None)])
    [extra] = seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1000, None)])
    response = remove(client, [extra])
    assert response.status_code == 200 and response.json() == {"removed": 1}
    body = register(client, PERSONAL).json()
    assert [i["id"] for i in body["items"]] == [keep] and body["totals"][0]["money_out_minor"] == 1000
    assert [i["id"] for i in register(client, PERSONAL, removed="true").json()["items"]] == [extra]
    summary = client.get(f"/scopes/{PERSONAL}/reports/category-summary").json()
    assert summary["transaction_count"] == 1 and summary["currencies"][0]["totals"]["money_out_minor"] == 1000
    assert client.get(f"/scopes/{PERSONAL}/reports/period-summary").json()["transaction_count"] == 1
    assert client.get(f"/scopes/{PERSONAL}/exports/register/preview").json()["currencies"] == [{"currency": "CAD", "row_count": 1}]
    assert find(client)["total"] == 0
    assert client.patch(f"/scopes/{PERSONAL}/transactions/{extra}", json={"flagged": True}).status_code == 404
    [(entity, _, after)] = audit(db_path, "transaction_removed")
    assert entity == extra and json.loads(after)["reason"] == "duplicate"
    assert restore(client, [extra]).json() == {"restored": 1}
    assert register(client, PERSONAL).json()["total"] == 2 and find(client)["total"] == 1
    assert [e for e, _, _ in audit(db_path, "transaction_restored")] == [extra]


def test_a_transaction_in_a_confirmed_transfer_is_never_removed(api):
    client, db_path, _ = api
    [out] = seed(db_path, PERSONAL, [("2026-01-03", "Synthetic Transfer Out", 900, None)])
    [deposit] = seed(db_path, PERSONAL, [("2026-01-03", "Synthetic Transfer In", None, 900)])
    [other] = seed(db_path, PERSONAL, [("2026-01-04", "Synthetic Other", 5, None)])
    assert client.post(f"/scopes/{PERSONAL}/transfers", json={"out_transaction_id": out, "in_transaction_id": deposit}).status_code == 201
    response = remove(client, [other, out])
    assert response.status_code == 409 and "transfer" in response.json()["detail"]
    assert register(client, PERSONAL).json()["total"] == 3  # all or nothing


def test_removed_transactions_are_not_suggested_as_transfers(api):
    client, db_path, _ = api
    [out] = seed(db_path, PERSONAL, [("2026-01-03", "Synthetic Transfer Out", 900, None)])
    seed(db_path, PERSONAL, [("2026-01-03", "Synthetic Transfer In", None, 900)])
    assert len(client.get(f"/scopes/{PERSONAL}/transfers").json()["candidates"]) == 1
    remove(client, [out])
    assert client.get(f"/scopes/{PERSONAL}/transfers").json()["candidates"] == []


def test_another_scopes_or_unknown_transactions_cannot_be_removed(api):
    client, db_path, _ = api
    [tx] = seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1000, None)])
    assert remove(client, [tx], scope=BUSINESS).status_code == 404
    assert remove(client, [tx, "missing"]).status_code == 404
    assert register(client, PERSONAL).json()["total"] == 1


# --- not duplicates ------------------------------------------------------------------------------------------

def test_a_group_marked_not_duplicates_is_not_shown_again_but_a_new_copy_is(api):
    client, db_path, _ = api
    [a] = seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1000, None)])
    [b] = seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Khorak Market", 1000, None)])
    assert dismiss(client, [a, b]).json() == {"dismissed": 1}
    assert find(client)["total"] == 0
    [c] = seed(db_path, PERSONAL, [("2026-03-03", "Synthetic Khorak Market", 1000, None)])
    [group] = find(client)["groups"]
    assert c in ids_in(group)
    assert dismiss(client, [a]).status_code == 422  # a group needs two transactions


def test_possible_groups_with_closer_descriptions_come_first(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2026-03-02", "Synthetic Alpha Store", 1000, None), ("2026-03-02", "Synthetic Beta", 1000, None),
                             ("2026-03-05", "Synthetic Gamma Shop Toronto", 2000, None), ("2026-03-05", "Synthetic Gamma Shop", 2000, None)])
    [close, far] = find(client)["groups"]
    assert {i["description"] for i in close["items"]} == {"Synthetic Gamma Shop Toronto", "Synthetic Gamma Shop"}
    assert close["similarity"] > far["similarity"] and close["confidence"] == far["confidence"] == "possible"
