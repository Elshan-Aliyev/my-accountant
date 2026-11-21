"""Step 5: charts and comparison with last year: the same span of two calendar years, by month and by category."""
import sqlite3
import time
import uuid

import pytest

from accounting.db import connect
from accounting.reports import year_comparison
from test_staged_review import BUSINESS, PERSONAL, api  # noqa: F401  (``api`` is a fixture)


def seed(db_path, scope, rows, category=None):
    """Insert ledger rows: (date, currency, withdrawal_minor, deposit_minor); returns their ids."""
    connection = sqlite3.connect(db_path)
    connection.execute("PRAGMA foreign_keys = ON")
    account_id = f"acct-{uuid.uuid4().hex[:8]}"
    connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency) VALUES (?,?,?,?,'chequing','CAD')",
                       (account_id, scope, f"Synthetic {account_id}", f"synthetic {account_id}"))
    category_id = None
    if category:
        category_id = connection.execute("SELECT id FROM expense_categories WHERE scope_id = ? AND name = ?", (scope, category)).fetchone()
        if category_id is None:
            category_id = (f"cat-{uuid.uuid4().hex[:8]}",)
            connection.execute("INSERT INTO expense_categories(id, scope_id, name, name_key) VALUES (?,?,?,?)",
                               (category_id[0], scope, category, category.casefold()))
        category_id = category_id[0]
    ids = []
    for date, currency, withdrawal, deposit in rows:
        ids.append(str(uuid.uuid4()))
        connection.execute(
            "INSERT INTO transactions(id,scope_id,account_id,transaction_date,payment_source,description,original_currency,"
            "withdrawal_hst_minor,deposit_hst_minor,hst_treatment,category_id) VALUES (?,?,?,?,?,?,?,?,?,'undetermined',?)",
            (ids[-1], scope, account_id, date, "Synthetic", "Synthetic Seeded", currency, withdrawal, deposit, category_id))
    connection.commit()
    connection.close()
    return ids


def compare(client, scope, **params):
    return client.get(f"/scopes/{scope}/reports/year-comparison", params=params)


def test_empty_scope_has_no_years(api):
    client, _, _ = api
    data = compare(client, PERSONAL).json()
    assert data["years"] == [] and data["year"] is None and data["months"] == [] and data["categories"] == []


def test_a_running_year_is_compared_with_the_same_dates_last_year(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2025-03-10", "CAD", 5000, 0), ("2025-11-30", "CAD", 9900, 0), ("2025-12-20", "CAD", 7700, 0)], "Food")
    seed(db_path, PERSONAL, [("2026-03-05", "CAD", 6000, 0), ("2026-11-21", "CAD", 1000, 0)], "Food")
    seed(db_path, PERSONAL, [("2026-04-01", "CAD", 0, 250000)])
    data = compare(client, PERSONAL).json()
    assert data["year"] == 2026 and data["previous_year"] == 2025 and data["years"] == [2026, 2025]
    assert data["currency"] == "CAD" and data["through"] == "11-21"
    # Last year counts only up to Nov 21: the Nov 30 and Dec 20 purchases are outside the same span.
    assert data["totals"]["current"] == {"money_out_minor": 7000, "money_in_minor": 250000, "transaction_count": 3, "uncategorized_out_minor": 0}
    assert data["totals"]["previous"] == {"money_out_minor": 5000, "money_in_minor": 0, "transaction_count": 1, "uncategorized_out_minor": 0}
    march = data["months"][2]
    assert march == {"month": 3, "current_out_minor": 6000, "previous_out_minor": 5000, "current_in_minor": 0, "previous_in_minor": 0}
    # Months after the cut-off have no figures yet in either year.
    assert data["months"][11]["current_out_minor"] is None and data["months"][11]["previous_out_minor"] is None
    assert data["months"][10]["previous_out_minor"] == 0  # Nov 1-21 last year: nothing (the Nov 30 one is later)
    food = next(c for c in data["categories"] if c["category"] == "Food")
    assert (food["current_out_minor"], food["previous_out_minor"]) == (7000, 5000)


def test_a_finished_year_is_compared_in_full(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2024-12-31", "CAD", 100, 0), ("2025-12-31", "CAD", 300, 0), ("2026-01-02", "CAD", 900, 0)])
    data = compare(client, PERSONAL, year=2025).json()
    assert data["year"] == 2025 and data["through"] is None
    assert data["totals"]["current"]["money_out_minor"] == 300 and data["totals"]["previous"]["money_out_minor"] == 100
    assert [m["current_out_minor"] for m in data["months"]][-1] == 300


def test_confirmed_transfers_removed_rows_and_other_currencies_are_left_out(api):
    client, db_path, _ = api
    out_id, = seed(db_path, PERSONAL, [("2026-02-01", "CAD", 40000, 0)])
    in_id, = seed(db_path, PERSONAL, [("2026-02-01", "CAD", 0, 40000)])
    gone, = seed(db_path, PERSONAL, [("2026-02-02", "CAD", 1234, 0)])
    seed(db_path, PERSONAL, [("2026-02-03", "USD", 999, 0)])
    seed(db_path, PERSONAL, [("2026-02-04", "CAD", 500, 0)])
    connection = sqlite3.connect(db_path)
    connection.execute("INSERT INTO transfer_links(id, scope_id, out_transaction_id, in_transaction_id, status) VALUES ('l1', ?, ?, ?, 'confirmed')",
                       (PERSONAL, out_id, in_id))
    connection.execute("UPDATE transactions SET removed_at = '2026-02-05T00:00:00Z', removed_reason = 'duplicate' WHERE id = ?", (gone,))
    connection.commit()
    connection.close()
    data = compare(client, PERSONAL).json()
    assert data["currencies"] == ["CAD", "USD"] and data["currency"] == "CAD"
    assert data["totals"]["current"] == {"money_out_minor": 500, "money_in_minor": 0, "transaction_count": 1, "uncategorized_out_minor": 500}
    assert compare(client, PERSONAL, currency="USD").json()["totals"]["current"]["money_out_minor"] == 999


def test_categories_are_sorted_by_spending_and_scopes_stay_apart(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2026-01-05", "CAD", 100, 0)], "Small")
    seed(db_path, PERSONAL, [("2025-01-05", "CAD", 9000, 0)], "Gone now")
    seed(db_path, PERSONAL, [("2026-01-06", "CAD", 5000, 0)], "Big")
    seed(db_path, BUSINESS, [("2026-01-06", "CAD", 777777, 0)], "Other scope")
    data = compare(client, PERSONAL, year=2026).json()
    assert [c["category"] for c in data["categories"]] == ["Gone now", "Big", "Small"]
    assert data["categories"][0]["current_out_minor"] == 0


def test_bad_requests_are_refused(api):
    client, _, _ = api
    assert compare(client, "missing").status_code == 404
    assert compare(client, PERSONAL, year=1800).status_code == 422
    assert compare(client, PERSONAL, currency="cad!").status_code == 422


def test_feb_29_cut_off_maps_to_feb_28_last_year(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2027-02-28", "CAD", 50, 0), ("2028-02-29", "CAD", 70, 0)])
    data = compare(client, PERSONAL).json()
    assert data["year"] == 2028 and data["through"] == "02-29"
    assert data["totals"]["previous"]["money_out_minor"] == 50


def test_comparison_is_fast_on_a_large_ledger(api):
    _, db_path, _ = api
    seed(db_path, PERSONAL, [(f"{2024 + i % 3}-{1 + i % 12:02d}-{1 + i % 28:02d}", "CAD", 100 + i, 0) for i in range(20000)], "Food")
    connection = connect(db_path)
    start = time.perf_counter()
    year_comparison(connection, PERSONAL)
    assert time.perf_counter() - start < 1.5  # about 0.2 s here; the limit catches a missing index, not machine load
    connection.close()
