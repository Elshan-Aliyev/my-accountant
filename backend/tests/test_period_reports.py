"""Sprint 9: read-only monthly / annual summary over the posted ledger (same figures as the category summary)."""
import pytest

from test_reports import FIELDS, figures, post_statement, seed
from test_staged_review import BUSINESS, PERSONAL, api  # noqa: F401  (``api`` is a fixture)


def periods(client, scope, **params):
    return client.get(f"/scopes/{scope}/reports/period-summary", params=params)


def by_period(currency_block):
    return {p["period"]: figures(p) for p in currency_block["periods"]}


@pytest.fixture
def ledger(api):
    """Dec 2025 – Feb 2026 in two accounts, with one transfer candidate (Jan 31 out → Feb 1 in, 500.00)."""
    client, db_path, _ = api
    seed(db_path, PERSONAL, [("2025-12-30", "CAD", 11300, 0, "included", -1300, -10000),
                             ("2026-01-05", "CAD", 300, 0, "undetermined", None, None),
                             ("2026-01-31", "CAD", 50000, 0, "undetermined", None, None),
                             ("2026-02-01", "CAD", 0, 1130, "included", 130, 1000)])
    seed(db_path, PERSONAL, [("2026-02-01", "CAD", 0, 50000, "undetermined", None, None),
                             ("2026-02-15", "CAD", 4250, 0, "zero_rated", 0, -4250)])
    (candidate,) = client.get(f"/scopes/{PERSONAL}/transfers").json()["candidates"]
    return candidate


def confirm(client, candidate):
    response = client.post(f"/scopes/{PERSONAL}/transfers", json={"out_transaction_id": candidate["out"]["transaction_id"],
                                                                 "in_transaction_id": candidate["in"]["transaction_id"]})
    assert response.status_code == 201
    return response.json()


def test_empty_scope_lists_no_periods(api):
    client, _, _ = api
    assert periods(client, PERSONAL).json() == {"scope_id": PERSONAL, "period": "month", "date_from": None, "date_to": None,
                                                "transaction_count": 0, "amount_unknown_count": 0, "transfer_candidate_count": 0,
                                                "currencies": []}


def test_months_across_a_year_end_with_an_unconfirmed_candidate_kept_in_its_months(api, ledger):
    client, _, _ = api
    body = periods(client, PERSONAL).json()
    assert body["period"] == "month" and body["transfer_candidate_count"] == 1 and body["transaction_count"] == 6
    (cad,) = body["currencies"]
    assert [p["period"] for p in cad["periods"]] == ["2025-12", "2026-01", "2026-02"]  # chronological
    assert by_period(cad) == {
        "2025-12": (1, 11300, 0, -11300, 1, -1300, -10000, 0, 0),
        "2026-01": (2, 50300, 0, -50300, 0, None, None, 2, -50300),  # no known tax this month: HST unknown, not 0
        "2026-02": (3, 4250, 51130, 46880, 2, 130, -3250, 1, 50000),
    }
    assert cad["transfers"] is None
    assert figures(cad["totals"]) == (6, 65850, 51130, -14720, 3, -1170, -13250, 3, -300)


def test_confirmed_transfers_leave_the_period_rows_and_undo_brings_them_back(api, ledger):
    client, _, _ = api
    link = confirm(client, ledger)
    (cad,) = periods(client, PERSONAL).json()["currencies"]
    assert by_period(cad) == {
        "2025-12": (1, 11300, 0, -11300, 1, -1300, -10000, 0, 0),
        "2026-01": (1, 300, 0, -300, 0, None, None, 1, -300),
        "2026-02": (2, 4250, 1130, -3120, 2, 130, -3250, 0, 0),
    }
    assert figures(cad["transfers"]) == (2, 50000, 50000, 0, 0, None, None, 2, 0)
    assert figures(cad["totals"]) == (6, 65850, 51130, -14720, 3, -1170, -13250, 3, -300)  # every transaction once
    assert client.post(f"/scopes/{PERSONAL}/transfers/{link['id']}/undo").status_code == 200
    restored = periods(client, PERSONAL).json()
    assert restored["currencies"][0]["transfers"] is None and restored["transfer_candidate_count"] == 1
    assert by_period(restored["currencies"][0])["2026-01"] == (2, 50300, 0, -50300, 0, None, None, 2, -50300)


def test_a_dismissed_candidate_is_ordinary_cash_flow(api, ledger):
    client, _, _ = api
    client.post(f"/scopes/{PERSONAL}/transfers/dismissals", json={"out_transaction_id": ledger["out"]["transaction_id"],
                                                                 "in_transaction_id": ledger["in"]["transaction_id"]})
    body = periods(client, PERSONAL).json()
    assert body["transfer_candidate_count"] == 0 and body["currencies"][0]["transfers"] is None
    assert by_period(body["currencies"][0])["2026-02"] == (3, 4250, 51130, 46880, 2, 130, -3250, 1, 50000)


def test_years_group_the_same_figures(api, ledger):
    client, _, _ = api
    confirm(client, ledger)
    (cad,) = periods(client, PERSONAL, period="year").json()["currencies"]
    assert by_period(cad) == {"2025": (1, 11300, 0, -11300, 1, -1300, -10000, 0, 0),
                              "2026": (3, 4550, 1130, -3420, 2, 130, -3250, 1, -300)}
    assert figures(cad["transfers"]) == (2, 50000, 50000, 0, 0, None, None, 2, 0)


def test_period_totals_match_the_category_summary_for_the_same_range(api, ledger):
    client, _, _ = api
    confirm(client, ledger)
    post_statement(api)  # May 2026 rows with categories and tax
    for params in ({}, {"date_from": "2026-01-01"}, {"date_from": "2026-02-01", "date_to": "2026-05-03"}):
        for period in ("month", "year"):
            p = periods(client, PERSONAL, period=period, **params).json()
            c = client.get(f"/scopes/{PERSONAL}/reports/category-summary", params=params).json()
            assert p["transaction_count"] == c["transaction_count"]
            assert [(x["currency"], x["totals"], x["transfers"]) for x in p["currencies"]] == [
                (x["currency"], x["totals"], x["transfers"]) for x in c["currencies"]]


def test_the_date_range_is_inclusive_and_can_cut_a_transfer(api, ledger):
    client, _, _ = api
    confirm(client, ledger)
    body = periods(client, PERSONAL, date_from="2026-01-01", date_to="2026-01-31").json()
    (cad,) = body["currencies"]
    assert (body["date_from"], body["date_to"]) == ("2026-01-01", "2026-01-31")
    assert by_period(cad) == {"2026-01": (1, 300, 0, -300, 0, None, None, 1, -300)}
    assert figures(cad["transfers"]) == (1, 50000, 0, -50000, 0, None, None, 1, -50000)  # only the January leg is in range
    assert periods(client, PERSONAL, date_from="2027-01-01").json()["currencies"] == []
    for bad in ({"period": "week"}, {"period": "MONTH"}, {"date_from": "2026-02-30"}, {"date_from": "2026-02-02", "date_to": "2026-02-01"}):
        assert periods(client, PERSONAL, **bad).status_code == 422


def test_scopes_and_currencies_are_kept_apart(api, ledger):
    client, db_path, _ = api
    seed(db_path, BUSINESS, [("2026-01-10", "CAD", 0, 99900, "undetermined", None, None)])
    seed(db_path, PERSONAL, [("2026-01-11", "USD", 2000, 0, "exempt", 0, -2000)])
    business = periods(client, BUSINESS).json()
    assert business["transaction_count"] == 1 and by_period(business["currencies"][0]) == {"2026-01": (1, 0, 99900, 99900, 0, None, None, 1, 99900)}
    personal = periods(client, PERSONAL).json()
    assert [c["currency"] for c in personal["currencies"]] == ["CAD", "USD"]
    assert by_period(personal["currencies"][1]) == {"2026-01": (1, 2000, 0, -2000, 1, 0, -2000, 0, 0)}
    assert periods(client, "no-such-scope").json() == {"detail": "Scope not found"}


def test_undated_and_amountless_rows_are_never_dropped_silently(api):
    client, db_path, _ = api
    seed(db_path, PERSONAL, [(None, "CAD", 700, 0, "undetermined", None, None),  # no date
                             ("not-a-date", "CAD", 100, 0, "undetermined", None, None),
                             ("2026-03-01", "CAD", None, None, "undetermined", None, None),  # no amount
                             ("2026-03-02", "CAD", 500, 0, "undetermined", None, None)])
    body = periods(client, PERSONAL).json()
    assert (body["transaction_count"], body["amount_unknown_count"]) == (4, 1)
    (cad,) = body["currencies"]
    assert [p["period"] for p in cad["periods"]] == ["2026-03", None]  # "No date" is listed last
    assert by_period(cad)[None] == (2, 800, 0, -800, 0, None, None, 2, -800)
    assert figures(cad["totals"]) == (3, 1300, 0, -1300, 0, None, None, 3, -1300)
    filtered = periods(client, PERSONAL, date_from="2026-01-01").json()  # a date filter cannot include undated rows
    assert [p["period"] for p in filtered["currencies"][0]["periods"]] == ["2026-03"]


def test_large_sums_stay_exact_integers(api):
    client, db_path, _ = api
    big = 9_007_199_254_740_993
    seed(db_path, PERSONAL, [("2026-04-01", "CAD", 0, big, "zero_rated", 0, big), ("2026-04-30", "CAD", 0, 1, "zero_rated", 0, 1)])
    (april,) = periods(client, PERSONAL).json()["currencies"][0]["periods"]
    assert april["money_in_minor"] == big + 1 and all(type(april[f]) is int for f in FIELDS)
