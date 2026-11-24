import sqlite3
import uuid

import pytest
from test_posting import assign_all, post, ready_batch  # noqa: F401
from test_staged_review import (  # noqa: F401  (``api`` is a fixture)
    BUSINESS,
    CLEAN,
    HEADER,
    PERSONAL,
    account,
    api,
    import_csv,
    records,
    review,
)

COLUMNS = ["Date", "Payment Source", "Description", "Expense Category", "Tax category", "Withdrawal (HST)",
           "Deposit (HST)", "Withdrawal (-HST)", "Deposit (-HST)", "HST Amount $", "HST", "Net Amount"]
NOT_FOUND = {"detail": "Scope not found"}


def register(client, scope, **params):
    return client.get(f"/scopes/{scope}/transactions", params=params)


def seed(db_path, scope, rows, account_name="Synthetic Seeded"):
    """Insert synthetic ledger rows directly (date, description, withdrawal, deposit); returns their IDs in insertion order."""
    connection = sqlite3.connect(db_path)
    connection.execute("PRAGMA foreign_keys = ON")
    account_id = f"acct-{uuid.uuid4().hex[:8]}"
    connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES (?,?,?,?,'chequing','CAD')",
                       (account_id, scope, f"{account_name} {account_id}", f"{account_name} {account_id}".casefold()))
    ids = []
    for date, description, withdrawal, deposit in rows:
        tx_id = str(uuid.uuid4())
        connection.execute(
            "INSERT INTO transactions(id,scope_id,account_id,transaction_date,payment_source,description,original_amount_minor,"
            "original_amount_kind,withdrawal_hst_minor,deposit_hst_minor) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (tx_id, scope, account_id, date, account_name, description, withdrawal or deposit,
             "debit" if withdrawal else "credit", withdrawal, deposit))
        ids.append(tx_id)
    connection.commit()
    connection.close()
    return ids


def ledger(db_path):
    connection = sqlite3.connect(db_path)
    rows = connection.execute("SELECT * FROM transactions ORDER BY rowid").fetchall()
    connection.close()
    return rows


def test_empty_register(api):
    client, _, _ = api
    response = register(client, PERSONAL)
    assert response.status_code == 200
    assert response.json() == {"scope_id": PERSONAL, "columns": COLUMNS, "page": 1, "page_size": 50, "total": 0, "totals": [], "items": []}


def test_posted_batch_appears_with_all_twelve_columns(api):
    client, db_path, _ = api
    batch, chequing = ready_batch(api)
    result = post(client, PERSONAL, batch["id"]).json()
    body = register(client, PERSONAL).json()
    assert body["columns"] == COLUMNS and body["total"] == 2
    refund, rent = body["items"]  # newest date first
    assert [rent["id"], refund["id"]] == result["transaction_ids"]
    assert rent["cells"] == ["2026-02-01", "Synthetic Chequing", "Synthetic Clean Rent", None, None,
                             70000, 0, None, None, None, "undetermined", None]
    assert refund["cells"] == ["2026-02-02", "Synthetic Chequing", "Synthetic Clean Refund", None, None,
                               0, 1250, None, None, None, "undetermined", None]
    assert rent["currency"] == "CAD" and rent["account_id"] == chequing["id"] and rent["account_name"] == "Synthetic Chequing"
    assert rent["source_record_id"] == records(client, PERSONAL, batch["id"])[0]["id"]


def test_one_transaction_and_stored_values_not_staged_ones(api):
    client, _, _ = api
    batch, _ = ready_batch(api, content=HEADER + "2026-03-03,Synthetic Single,TEST-ONE,10.00,\n")
    (row,) = records(client, PERSONAL, batch["id"])
    review(client, PERSONAL, row["id"], {"description": "Synthetic Corrected Single", "amount_minor": 1001})
    post(client, PERSONAL, batch["id"])
    (item,) = register(client, PERSONAL).json()["items"]
    assert item["cells"][2] == "Synthetic Corrected Single" and item["cells"][5] == 1001  # the ledger's values, not the staged 1000


def test_known_tax_values_and_categories_are_shown_as_stored(api):
    client, db_path, _ = api
    (tx_id,) = seed(db_path, PERSONAL, [("2026-04-01", "Synthetic Taxed", 11300, None)])
    connection = sqlite3.connect(db_path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("INSERT INTO expense_categories(id,scope_id,name,tax_category) VALUES ('cat-1',?,'Synthetic Supplies','Taxable')", (PERSONAL,))
    connection.execute("UPDATE transactions SET category_id='cat-1', tax_category='Taxable', deposit_hst_minor=0, withdrawal_ex_hst_minor=10000, "
                       "deposit_ex_hst_minor=0, hst_amount_minor=1300, hst_treatment='included', net_amount_minor=-10000 WHERE id=?", (tx_id,))
    connection.commit()
    connection.close()
    (item,) = register(client, PERSONAL).json()["items"]
    assert item["cells"] == ["2026-04-01", "Synthetic Seeded", "Synthetic Taxed", "Synthetic Supplies", "Taxable",
                             11300, 0, 10000, 0, 1300, "included", -10000]


def test_amounts_stay_exact_integers(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2026-05-01", "Synthetic Big", 900_719_925_474_099, None), ("2026-05-02", "Synthetic Cent", None, 1)])
    cent, big = register(client, PERSONAL).json()["items"]
    assert big["cells"][5] == 900_719_925_474_099 and isinstance(big["cells"][5], int)
    assert cent["cells"][6] == 1 and cent["cells"][5] is None  # unknown stays unknown, not 0


def test_pagination_is_stable_and_complete_with_equal_dates(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, [("2026-06-01", f"Synthetic Same Day {i}", 100 + i, None) for i in range(7)]
               + [("2026-06-02", "Synthetic Later", 5, None)])
    pages = [register(client, PERSONAL, page=n, page_size=3).json() for n in (1, 2, 3, 4)]
    assert [p["total"] for p in pages] == [8] * 4
    seen = [item["id"] for p in pages for item in p["items"]]
    assert pages[3]["items"] == []
    # Newest date first; equal dates in reverse posting order; every row exactly once.
    assert seen == [ids[7]] + list(reversed(ids[:7]))
    assert [p["items"] for p in (register(client, PERSONAL, page=n, page_size=3).json() for n in (1, 2, 3))] == [p["items"] for p in pages[:3]]


@pytest.mark.parametrize("params", [{"page": 0}, {"page": -1}, {"page_size": 0}, {"page_size": 1001}, {"page_size": 100000},
                                    {"page": "x"}, {"page_size": "1.5"}])
def test_invalid_or_excessive_paging_is_rejected(api, params):
    client, _, _ = api
    assert register(client, PERSONAL, **params).status_code == 422


def test_maximum_page_size_is_accepted(api):
    client, _, _ = api
    assert register(client, PERSONAL, page_size=200).json()["page_size"] == 200


def test_unknown_scope_is_not_found(api):
    client, _, _ = api
    response = register(client, "no-such-scope")
    assert (response.status_code, response.json()) == (404, NOT_FOUND)


def test_scopes_are_isolated_across_every_page(api):
    client, db_path, _ = api
    personal = set(seed(db_path, PERSONAL, [("2026-07-01", f"Synthetic Personal {i}", 10, None) for i in range(5)]))
    business = set(seed(db_path, BUSINESS, [("2026-07-01", f"Synthetic Business {i}", 20, None) for i in range(4)]))
    for scope, expected in ((PERSONAL, personal), (BUSINESS, business)):
        pages = [register(client, scope, page=n, page_size=2).json() for n in (1, 2, 3, 4)]
        seen = [item["id"] for p in pages for item in p["items"]]
        assert set(seen) == expected and len(seen) == len(expected)
        assert all(p["total"] == len(expected) and p["scope_id"] == scope for p in pages)


def test_staged_excluded_and_unposted_rows_never_appear(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, CLEAN)
    chequing = account(client, PERSONAL)
    rent, refund = records(client, PERSONAL, batch["id"])
    review(client, PERSONAL, rent["id"], {"account_id": chequing["id"]})
    review(client, PERSONAL, refund["id"], {"excluded": True})
    import_csv(api, PERSONAL, HEADER + "2026-08-01,Synthetic Never Posted,TEST-NP,3.00,\n", name="unposted.csv")
    assert register(client, PERSONAL).json()["total"] == 0  # staged rows are not ledger rows
    post(client, PERSONAL, batch["id"])
    items = register(client, PERSONAL).json()["items"]
    assert [item["source_record_id"] for item in items] == [rent["id"]]


def test_reads_and_reposting_never_change_the_ledger(api):
    client, db_path, _ = api
    batch, _ = ready_batch(api)
    post(client, PERSONAL, batch["id"])
    before = ledger(db_path)
    first = register(client, PERSONAL).json()
    assert post(client, PERSONAL, batch["id"]).json()["already_posted"] is True
    for _ in range(3):
        assert register(client, PERSONAL).json() == first
    assert ledger(db_path) == before


def test_register_is_read_only(api):
    client, _, _ = api
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)(f"/scopes/{PERSONAL}/transactions").status_code == 405


def test_register_requires_the_run_token(api):
    client, _, _ = api
    assert client.get(f"/scopes/{PERSONAL}/transactions", headers={"Authorization": "Bearer wrong"}).status_code == 401
