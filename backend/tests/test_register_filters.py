"""Register filters like a spreadsheet's: dates, account, money in/out, amount range, amount search, sorting, totals."""

import sqlite3
import uuid

import pytest

from test_register import register, seed
from test_staged_review import BUSINESS, PERSONAL, api  # noqa: F401  (``api`` is a fixture)

ROWS = [
    ("2026-01-03", "Khorak Market", 4520, None),
    ("2026-01-15", "Synthetic Payroll", None, 250000),
    ("2026-02-01", "Synthetic Rent", 180000, None),
    ("2026-02-20", "Khorak Market", 1999, None),
    ("2026-03-05", "Synthetic Refund", None, 4520),
]


def descriptions(body):
    return [item["cells"][2] for item in body["items"]]


def amounts(body):
    return [item["cells"][5] or item["cells"][6] for item in body["items"]]


def ids_of(client, scope, **params):
    return client.get(f"/scopes/{scope}/transactions/ids", params=params)


def test_date_range_is_inclusive(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS)
    body = register(client, PERSONAL, date_from="2026-01-15", date_to="2026-02-20").json()
    assert body["total"] == 3 and descriptions(body) == ["Khorak Market", "Synthetic Rent", "Synthetic Payroll"]


@pytest.mark.parametrize("params", [{"date_from": "2026-13-01"}, {"date_to": "yesterday"}, {"date_from": "2026-03-01", "date_to": "2026-01-01"},
                                    {"amount_min": -1}, {"amount_min": 500, "amount_max": 100}, {"direction": "sideways"},
                                    {"sort": "rowid"}, {"dir": "up"}])
def test_invalid_filters_are_rejected(api, params):
    client, _, _ = api
    assert register(client, PERSONAL, **params).status_code == 422
    assert ids_of(client, PERSONAL, **params).status_code == 422


def test_money_out_or_money_in(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS)
    assert register(client, PERSONAL, direction="out").json()["total"] == 3
    assert descriptions(register(client, PERSONAL, direction="in").json()) == ["Synthetic Refund", "Synthetic Payroll"]


def test_amount_range_in_cents_is_inclusive_and_ignores_direction(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS)
    body = register(client, PERSONAL, amount_min=1999, amount_max=4520).json()
    assert sorted(amounts(body)) == [1999, 4520, 4520]


def test_account_filter(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS[:2], account_name="Synthetic A")
    seed(db_path, PERSONAL, ROWS[2:], account_name="Synthetic B")
    account_b = register(client, PERSONAL).json()["items"][0]["account_id"]
    body = register(client, PERSONAL, account=account_b).json()
    assert body["total"] == 3 and {item["account_id"] for item in body["items"]} == {account_b}


def test_search_also_finds_amounts_as_shown(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS)
    assert sorted(descriptions(register(client, PERSONAL, search="45.20").json())) == ["Khorak Market", "Synthetic Refund"]
    assert descriptions(register(client, PERSONAL, search="$1,800.00").json()) == ["Synthetic Rent"]
    assert register(client, PERSONAL, search="19.99").json()["total"] == 1
    assert register(client, PERSONAL, search="khorak").json()["total"] == 2


@pytest.mark.parametrize("sort,direction,expected", [
    ("date", "asc", ["2026-01-03", "2026-01-15", "2026-02-01", "2026-02-20", "2026-03-05"]),
    ("withdrawal", "desc", [180000, 4520, 1999, None, None]),
    ("deposit", "desc", [250000, 4520, None, None, None]),
])
def test_sorting(api, sort, direction, expected):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS)
    body = register(client, PERSONAL, sort=sort, dir=direction).json()
    column = {"date": 0, "withdrawal": 5, "deposit": 6}[sort]
    assert [item["cells"][column] for item in body["items"]] == expected


def test_sorting_by_description_ignores_case_and_pages_stay_stable(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS + [("2026-04-01", "apple store", 100, None)])
    body = register(client, PERSONAL, sort="description", dir="asc").json()
    assert descriptions(body)[:3] == ["apple store", "Khorak Market", "Khorak Market"]
    pages = [register(client, PERSONAL, sort="description", dir="asc", page=n, page_size=2).json()["items"] for n in (1, 2, 3)]
    assert [item["id"] for page in pages for item in page] == [item["id"] for item in body["items"]]


def test_sorting_by_category_puts_uncategorized_first_ascending(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    category = client.post(f"/scopes/{PERSONAL}/categories", json={"name": "Groceries"}).json()
    client.post(f"/scopes/{PERSONAL}/transactions/category", json={"changes": [{"transaction_id": ids[0], "category_id": category["id"]}]})
    body = register(client, PERSONAL, sort="category", dir="desc").json()
    assert body["items"][0]["cells"][3] == "Groceries"


def test_totals_cover_every_match_per_currency(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS)
    connection = sqlite3.connect(db_path)
    account = connection.execute("SELECT id FROM bank_accounts LIMIT 1").fetchone()[0]
    connection.execute("INSERT INTO transactions(id,scope_id,account_id,transaction_date,description,original_currency,withdrawal_hst_minor) "
                       "VALUES (?,?,?,?,?,?,?)", (str(uuid.uuid4()), PERSONAL, account, "2026-01-04", "Khorak USD", "USD", 700))
    connection.execute("INSERT INTO transactions(id,scope_id,account_id,transaction_date,description) VALUES (?,?,?,?,?)",
                       (str(uuid.uuid4()), PERSONAL, account, "2026-01-05", "Khorak unknown amount"))
    connection.commit()
    connection.close()
    body = register(client, PERSONAL, search="khorak", page_size=1).json()
    assert body["total"] == 4 and len(body["items"]) == 1
    assert body["totals"] == [
        {"currency": "CAD", "count": 3, "money_out_minor": 6519, "money_in_minor": 0, "amount_unknown_count": 1},
        {"currency": "USD", "count": 1, "money_out_minor": 700, "money_in_minor": 0, "amount_unknown_count": 0},
    ]


def test_matching_ids_follow_the_filters_and_carry_amounts(api):
    client, db_path, _ = api
    ids = seed(db_path, PERSONAL, ROWS)
    body = ids_of(client, PERSONAL, direction="in", sort="deposit", dir="asc").json()
    assert body["total"] == 2
    assert body["items"] == [
        {"id": ids[4], "category_id": None, "currency": "CAD", "withdrawal_minor": None, "deposit_minor": 4520},
        {"id": ids[1], "category_id": None, "currency": "CAD", "withdrawal_minor": None, "deposit_minor": 250000},
    ]


def test_large_pages_are_allowed(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS)
    assert register(client, PERSONAL, page_size=1000).json()["page_size"] == 1000
    assert register(client, PERSONAL, page_size=1001).status_code == 422


def test_filters_never_cross_scopes(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, ROWS)
    seed(db_path, BUSINESS, ROWS)
    business_account = register(client, BUSINESS).json()["items"][0]["account_id"]
    assert register(client, PERSONAL, account=business_account).json()["total"] == 0
    assert register(client, PERSONAL, search="45.20").json()["total"] == 2
