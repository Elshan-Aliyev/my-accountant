"""Rule check: definitive findings about vendor rules, each with a before/after fix the user accepts (synthetic data)."""

from test_categorization import category
from test_ledger_categories import audit, save
from test_register import seed
from test_rule_merchant_editing import add_rule, save_entry
from test_staged_review import BUSINESS, PERSONAL, api  # noqa: F401  (``api`` is a fixture)


def check(client, scope=PERSONAL):
    response = client.get(f"/scopes/{scope}/rules/check")
    assert response.status_code == 200, response.text
    return response.json()["findings"]


def tidy(client, ids, scope=PERSONAL):
    return client.post(f"/scopes/{scope}/rules/tidy", json={"finding_ids": ids})


def active_rules(client, scope=PERSONAL):
    return {r["match_text"]: r["category_name"] for r in client.get(f"/scopes/{scope}/vendor-rules").json() if r["is_active"]}


def cats(client, *names):
    return [category(client, PERSONAL, name).json()["id"] for name in names]


def test_a_clean_rule_set_has_no_findings(api):
    client, _, _ = api
    groceries, shopping = cats(client, "Groceries", "Shopping")
    add_rule(client, PERSONAL, "Synthetic Khorak", groceries)
    add_rule(client, PERSONAL, "Synthetic Khorak Toronto", shopping)  # an exception, on purpose: not a problem
    assert check(client) == []


def test_a_rule_a_shorter_rule_already_covers_is_redundant(api):
    client, _, _ = api
    [groceries] = cats(client, "Groceries")
    add_rule(client, PERSONAL, "Aliexpress", groceries)
    add_rule(client, PERSONAL, "Aliexpress Toronto", groceries)
    [finding] = check(client)
    assert finding["kind"] == "redundant"
    assert finding["before"] == ["aliexpress toronto → Groceries", "aliexpress → Groceries"]
    assert finding["after"] == ["aliexpress → Groceries"]
    assert tidy(client, [finding["id"]]).json() == {"applied": 1}
    assert active_rules(client) == {"aliexpress": "Groceries"}
    assert check(client) == []


def test_a_rule_your_own_choices_keep_overriding_is_switched_to_your_category(api):
    client, db_path, _ = api
    groceries, household = cats(client, "Groceries", "Household")
    add_rule(client, PERSONAL, "Synthetic Restore", groceries)
    ids = seed(db_path, PERSONAL, [("2026-03-0%d" % d, "SYNTHETIC RESTORE #%d" % d, 1000 + d, None) for d in range(1, 5)])
    save(client, PERSONAL, [(ids[0], household), (ids[1], household), (ids[2], household), (ids[3], groceries)])
    [finding] = check(client)
    assert finding["kind"] == "disagrees"
    assert finding["before"] == ["synthetic restore → Groceries"] and finding["after"] == ["synthetic restore → Household"]
    assert "3 of your 4" in finding["detail"]
    tidy(client, [finding["id"]])
    assert active_rules(client) == {"synthetic restore": "Household"}


def test_one_exception_is_not_a_disagreement(api):
    client, db_path, _ = api
    groceries, household = cats(client, "Groceries", "Household")
    add_rule(client, PERSONAL, "Synthetic Restore", groceries)
    ids = seed(db_path, PERSONAL, [("2026-03-01", "SYNTHETIC RESTORE", 1000, None), ("2026-03-02", "SYNTHETIC RESTORE", 2000, None)])
    save(client, PERSONAL, [(ids[0], household)])
    assert check(client) == []


def test_a_rule_for_a_deactivated_category_does_nothing_and_is_stopped(api):
    client, _, _ = api
    [old] = cats(client, "Old Category")
    add_rule(client, PERSONAL, "Synthetic Khorak", old)
    client.post(f"/scopes/{PERSONAL}/categories/{old}/deactivate")
    [finding] = check(client)
    assert finding["kind"] == "inactive_category" and finding["after"] == []
    tidy(client, [finding["id"]])
    rules = client.get(f"/scopes/{PERSONAL}/vendor-rules").json()
    assert [r["is_active"] for r in rules] == [False]


def test_a_merchant_list_entry_a_rule_always_overrides_is_removed(api):
    client, _, _ = api
    groceries, household = cats(client, "Groceries", "Household")
    add_rule(client, PERSONAL, "Synthetic Restore", groceries)
    assert save_entry(client, PERSONAL, "Synthetic Restore", household).status_code == 200
    [finding] = check(client)
    assert finding["kind"] == "merchant_clash"
    assert finding["before"] == ["synthetic restore → Groceries", "merchant list: synthetic restore → Household"]
    assert finding["after"] == ["synthetic restore → Groceries"]
    tidy(client, [finding["id"]])
    entries = client.get(f"/scopes/{PERSONAL}/merchant-list").json()["entries"]
    assert not any(e["key"] == "synthetic restore" and e["custom"] for e in entries)


def test_rules_sharing_leading_words_and_category_are_combined(api):
    client, _, _ = api
    [shopping] = cats(client, "Shopping")
    for text in ("Aliexpress Toronto", "Aliexpress Montreal", "Aliexpress Ottawa"):
        add_rule(client, PERSONAL, text, shopping)
    [finding] = check(client)
    assert finding["kind"] == "combine"
    assert finding["before"] == ["aliexpress montreal → Shopping", "aliexpress ottawa → Shopping", "aliexpress toronto → Shopping"]
    assert finding["after"] == ["aliexpress → Shopping"]
    tidy(client, [finding["id"]])
    assert active_rules(client) == {"aliexpress": "Shopping"}


def test_rules_are_not_combined_over_a_different_category_your_choices_or_a_common_word(api):
    client, db_path, _ = api
    shopping, travel, groceries = cats(client, "Shopping", "Travel", "Groceries")
    add_rule(client, PERSONAL, "Uber Eats", shopping)
    add_rule(client, PERSONAL, "Uber Trip", travel)  # different categories under "uber"
    add_rule(client, PERSONAL, "The Keg", groceries)
    add_rule(client, PERSONAL, "The Bay", groceries)  # "the" is too common to be a rule
    add_rule(client, PERSONAL, "Synthetic Mart East", shopping)
    add_rule(client, PERSONAL, "Synthetic Mart West", shopping)
    [other] = seed(db_path, PERSONAL, [("2026-03-01", "SYNTHETIC MART NORTH", 500, None)])
    save(client, PERSONAL, [(other, groceries)])  # "synthetic mart" would take this one from Groceries
    assert check(client) == []


def test_tidying_is_all_or_nothing_and_refuses_findings_that_no_longer_exist(api):
    client, db_path, _ = api
    [groceries] = cats(client, "Groceries")
    add_rule(client, PERSONAL, "Aliexpress", groceries)
    add_rule(client, PERSONAL, "Aliexpress Toronto", groceries)
    [finding] = check(client)
    response = tidy(client, [finding["id"], "redundant:missing"])
    assert response.status_code == 409 and "check again" in response.json()["detail"]
    assert len(active_rules(client)) == 2
    assert tidy(client, [finding["id"]]).status_code == 200
    assert tidy(client, [finding["id"]]).status_code == 409
    assert audit(db_path, "rules_tidied")


def test_findings_belong_to_their_scope(api):
    client, _, _ = api
    [groceries] = cats(client, "Groceries")
    add_rule(client, PERSONAL, "Aliexpress", groceries)
    add_rule(client, PERSONAL, "Aliexpress Toronto", groceries)
    assert check(client, BUSINESS) == []
    [finding] = check(client)
    assert tidy(client, [finding["id"]], scope=BUSINESS).status_code == 409
    assert client.get("/scopes/nope/rules/check").status_code == 404


def test_the_check_is_fast_with_many_rules_and_choices(api):
    """The To do list runs the check on every load."""
    import time

    from accounting.db import connect
    from accounting.rule_quality import check_rules

    client, db_path, _ = api
    [groceries] = cats(client, "Groceries")
    connection = connect(db_path)
    connection.executemany("INSERT INTO vendor_rules(id, scope_id, match_key, category_id) VALUES (?,?,?,?)",
                           [(f"r{n}", PERSONAL, f"synthetic shop{n} branch{n % 7}", groceries) for n in range(400)])
    connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES ('a','default-personal','A','a','chequing','CAD')")
    connection.executemany("INSERT INTO transactions(id,scope_id,account_id,description,category_id,category_source) VALUES (?,?,?,?,?,'user')",
                           [(f"t{n}", PERSONAL, "a", f"SYNTHETIC SHOP{n % 500} BRANCH{n % 7} #{n}", groceries) for n in range(3000)])
    connection.commit()
    start = time.perf_counter()
    check_rules(connection, PERSONAL)
    assert time.perf_counter() - start < 1
    connection.close()


def test_a_rule_on_bank_wording_alone_is_stopped(api):
    import sqlite3
    client, db_path, _ = api
    [refunds] = cats(client, "Refunds")
    connection = sqlite3.connect(db_path)
    connection.execute("INSERT INTO vendor_rules(id, scope_id, match_key, category_id) VALUES ('bank', ?, 'visa debit refund', ?)", (PERSONAL, refunds))
    connection.commit()
    connection.close()
    [finding] = check(client)
    assert finding["kind"] == "bank_words" and finding["before"] == ["visa debit refund → Refunds"] and finding["after"] == []
    assert "names no merchant" in finding["detail"]
    assert tidy(client, [finding["id"]]).status_code == 200 and active_rules(client) == {}
