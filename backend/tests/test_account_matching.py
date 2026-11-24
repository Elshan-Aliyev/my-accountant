"""Account numbers printed on statements, matched to registered accounts, and the default-currency fallback."""
import json
import sqlite3

import pytest
from test_posting import post  # noqa: F401
from test_staged_review import (  # noqa: F401  (``api`` is a fixture)
    BUSINESS,
    PERSONAL,
    api,
    codes,
    import_csv,
    records,
    review,
    validation,
)

import accounting.db as db
from accounting.db import connect, migrate

CARD = "5446 12XX XXXX 0897"
# No currency anywhere: plain Debit/Credit headers and plain amounts.
NO_CURRENCY = ("Date,Description,Account Number,Debit,Credit\n"
               f"2026-03-01,Synthetic Card Purchase,{CARD},40.00,\n"
               f"2026-03-02,Synthetic Card Payment,{CARD},,25.00\n")
OTHER_NUMBER = "Date,Description,Account Number,Debit,Credit\n2026-03-03,Synthetic Other,9999-0000,10.00,\n"


def register(client, scope, name="Synthetic Card", currency="CAD", number=CARD, account_type="credit_card"):
    body = {"name": name, "account_type": account_type, "currency": currency}
    if number is not None:
        body["account_number"] = number
    return client.post(f"/scopes/{scope}/accounts", json=body)


def settings(client, body=None):
    return client.patch("/settings", json=body) if body is not None else client.get("/settings")


def audit(db_path, action):
    connection = sqlite3.connect(db_path)
    rows = [json.loads(r[0] or "{}") for r in connection.execute(
        "SELECT after_json FROM audit_events WHERE action = ? ORDER BY rowid", (action,))]
    connection.close()
    return rows


# --- account numbers -----------------------------------------------------------------------------------------

def test_account_number_is_stored_as_entered_and_listed(api):
    client, _, _ = api
    created = register(client, PERSONAL)
    assert created.status_code == 201
    assert created.json()["account_number"] == CARD
    assert client.get(f"/scopes/{PERSONAL}/accounts").json()[0]["account_number"] == CARD
    plain = register(client, PERSONAL, name="Synthetic Cash", number=None, account_type="cash").json()
    assert plain["account_number"] is None


def test_rows_are_matched_to_the_account_by_their_statement_number(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, NO_CURRENCY)
    assert all("account_missing" in codes(row) for row in validation(client, PERSONAL, batch["id"])["rows"])
    card = register(client, PERSONAL).json()
    for row in records(client, PERSONAL, batch["id"]):
        assert row["review"]["account_id"] == card["id"] and row["review"]["account_name"] == "Synthetic Card"
        assert row["review"]["account_source"] == "statement"
        assert row["effective"]["currency"] == "CAD" and row["currency_source"] == "account"
        assert row["findings"] == [] and row["eligible"] is True
    assert validation(client, PERSONAL, batch["id"])["ready"] is True
    connection = sqlite3.connect(db_path)
    assert connection.execute("SELECT COUNT(*) FROM import_record_reviews").fetchone()[0] == 0  # nothing written per row
    connection.close()


@pytest.mark.parametrize("entered", ["544612xxxxxx0897", "5446-12XX-XXXX-0897", " 5446 12XX  XXXX 0897 "])
def test_matching_ignores_spaces_dashes_and_case(api, entered):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, NO_CURRENCY)
    card = register(client, PERSONAL, number=entered).json()
    assert all(row["review"]["account_id"] == card["id"] for row in records(client, PERSONAL, batch["id"]))


def test_four_digit_statement_suffix_matches_one_active_account(api):
    client, _, _ = api
    batch = import_csv(
        api,
        PERSONAL,
        "Date,Description,Account #,Debit CAD,Credit CAD\n"
        "2026-03-04,Synthetic Suffix Match,7869,12.00,\n",
    )
    card = register(client, PERSONAL, name="Synthetic Scotia", number="4532 10XX XXXX 7869").json()
    row = records(client, PERSONAL, batch["id"])[0]

    assert row["review"]["account_id"] == card["id"]
    assert row["review"]["account_source"] == "statement"


def test_masked_statement_number_suffix_matches_one_active_account(api):
    client, _, _ = api
    batch = import_csv(
        api,
        PERSONAL,
        "Date,Description,Account #,Debit CAD,Credit CAD\n"
        "2026-03-04,Synthetic Masked Suffix,**** **** **** 7869,12.00,\n",
    )
    card = register(client, PERSONAL, name="Synthetic Scotia", number="4532 10XX XXXX 7869").json()
    row = records(client, PERSONAL, batch["id"])[0]

    assert row["account_identifier"] == "**** **** **** 7869"
    assert row["review"]["account_id"] == card["id"]
    assert row["review"]["account_source"] == "statement"


def test_four_digit_suffix_does_not_match_multiple_active_accounts(api):
    client, _, _ = api
    batch = import_csv(
        api,
        PERSONAL,
        "Date,Description,Account #,Debit CAD,Credit CAD\n"
        "2026-03-04,Synthetic Ambiguous Suffix,7869,12.00,\n",
    )
    register(client, PERSONAL, name="Synthetic Scotia One", number="4532 10XX XXXX 7869")
    register(client, PERSONAL, name="Synthetic Scotia Two", number="5412 34XX XXXX 7869")
    row = records(client, PERSONAL, batch["id"])[0]

    assert row["review"]["account_id"] is None
    assert row["review"]["account_source"] is None
    assert "account_missing" in codes(row)


def test_masked_statement_suffix_does_not_match_multiple_active_accounts(api):
    client, _, _ = api
    batch = import_csv(
        api,
        PERSONAL,
        "Date,Description,Account #,Debit CAD,Credit CAD\n"
        "2026-03-04,Synthetic Ambiguous Masked Suffix,**** **** **** 7869,12.00,\n",
    )
    register(client, PERSONAL, name="Synthetic Scotia One", number="4532 10XX XXXX 7869")
    register(client, PERSONAL, name="Synthetic Scotia Two", number="5412 34XX XXXX 7869")
    row = records(client, PERSONAL, batch["id"])[0]

    assert row["review"]["account_id"] is None
    assert row["review"]["account_source"] is None
    assert "account_missing" in codes(row)


def test_a_different_number_does_not_match(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, OTHER_NUMBER)
    register(client, PERSONAL)
    row = records(client, PERSONAL, batch["id"])[0]
    assert row["review"]["account_id"] is None and row["review"]["account_source"] is None
    assert "account_missing" in codes(row)


def test_an_explicit_assignment_wins_over_the_statement_match(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, NO_CURRENCY)
    register(client, PERSONAL)
    other = register(client, PERSONAL, name="Synthetic Other Card", number=None).json()
    row = records(client, PERSONAL, batch["id"])[0]
    saved = review(client, PERSONAL, row["id"], {"account_id": other["id"]}).json()
    assert saved["review"]["account_id"] == other["id"] and saved["review"]["account_source"] == "user"


def test_saving_another_field_does_not_turn_a_match_into_an_assignment(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, NO_CURRENCY)
    register(client, PERSONAL)
    row = records(client, PERSONAL, batch["id"])[0]
    saved = review(client, PERSONAL, row["id"], {"description": "Synthetic Renamed"}).json()
    assert saved["review"]["account_source"] == "statement"
    connection = sqlite3.connect(db_path)
    assert connection.execute("SELECT account_id FROM import_record_reviews").fetchone()[0] is None
    connection.close()


def test_account_numbers_are_unique_per_scope_and_never_match_across_scopes(api):
    client, _, _ = api
    assert register(client, PERSONAL).status_code == 201
    duplicate = register(client, PERSONAL, name="Synthetic Card Two", number="5446-12xx-xxxx-0897")
    assert duplicate.status_code == 409 and "account number" in duplicate.json()["detail"]
    batch = import_csv(api, BUSINESS, NO_CURRENCY)
    assert all(row["review"]["account_id"] is None for row in records(client, BUSINESS, batch["id"]))
    assert register(client, BUSINESS).status_code == 201  # the same number may belong to the other scope


@pytest.mark.parametrize("number", ["12", "1234 5678 9012 3456 7890 1234 5678 9012 3456", "5446\n0897", "5446/0897", "XXXX XXXX"])
def test_invalid_account_numbers_are_rejected(api, number):
    client, db_path, _ = api
    assert register(client, PERSONAL, number=number).status_code == 422
    connection = sqlite3.connect(db_path)
    assert connection.execute("SELECT COUNT(*) FROM bank_accounts").fetchone()[0] == 0
    connection.close()


def test_account_number_can_be_added_changed_and_cleared(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, NO_CURRENCY)
    card = register(client, PERSONAL, number=None).json()
    path = f"/scopes/{PERSONAL}/accounts/{card['id']}"
    assert client.patch(path, json={"account_number": CARD}).json()["account_number"] == CARD
    assert records(client, PERSONAL, batch["id"])[0]["review"]["account_id"] == card["id"]
    assert client.patch(path, json={"account_number": None}).json()["account_number"] is None
    assert records(client, PERSONAL, batch["id"])[0]["review"]["account_id"] is None


def test_audit_never_holds_the_account_number(api):
    client, db_path, _ = api
    card = register(client, PERSONAL).json()
    client.patch(f"/scopes/{PERSONAL}/accounts/{card['id']}", json={"account_number": "1111 2222"})
    connection = sqlite3.connect(db_path)
    dump = " ".join(str(r) for r in connection.execute("SELECT before_json, after_json FROM audit_events"))
    connection.close()
    for fragment in ("0897", "5446", "1111", "2222"):
        assert fragment not in dump
    assert audit(db_path, "account_updated")[-1]["changed_fields"] == ["account_number"]


def test_an_inactive_matched_account_is_not_selected_for_the_row(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, NO_CURRENCY)
    card = register(client, PERSONAL).json()
    client.post(f"/scopes/{PERSONAL}/accounts/{card['id']}/deactivate")
    for row in records(client, PERSONAL, batch["id"]):
        assert row["review"]["account_id"] is None
        assert row["review"]["account_source"] is None
        assert "account_missing" in codes(row)


def test_an_inactive_account_can_be_deleted_when_only_implicitly_matched(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, NO_CURRENCY)
    card = register(client, PERSONAL).json()
    client.post(f"/scopes/{PERSONAL}/accounts/{card['id']}/deactivate")

    deleted = client.delete(f"/scopes/{PERSONAL}/accounts/{card['id']}")

    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    for row in records(client, PERSONAL, batch["id"]):
        assert row["review"]["account_id"] is None
        assert row["review"]["account_source"] is None
        assert "account_missing" in codes(row)


# --- default currency ----------------------------------------------------------------------------------------

def test_default_currency_starts_unset_and_can_be_set_and_cleared(api):
    client, db_path, _ = api
    assert settings(client).json() == {"default_currency": None}
    assert settings(client, {"default_currency": "CAD"}).json() == {"default_currency": "CAD"}
    assert settings(client).json() == {"default_currency": "CAD"}
    assert settings(client, {"default_currency": None}).json() == {"default_currency": None}
    assert [e["key"] for e in audit(db_path, "setting_changed")] == ["default_currency", "default_currency"]


@pytest.mark.parametrize("body", [{"default_currency": "cad"}, {"default_currency": "XYZ"}, {"other": "CAD"}, {}])
def test_invalid_settings_are_rejected(api, body):
    client, _, _ = api
    assert settings(client, body).status_code == 422
    assert settings(client).json() == {"default_currency": None}


def test_without_a_default_a_row_with_no_currency_stays_blocked(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, NO_CURRENCY)
    for row in records(client, PERSONAL, batch["id"]):
        assert row["effective"]["currency"] is None and row["currency_source"] is None
        assert "currency_missing" in codes(row)


def test_the_default_currency_fills_rows_that_state_none(api):
    client, _, _ = api
    batch = import_csv(api, PERSONAL, NO_CURRENCY)
    settings(client, {"default_currency": "USD"})
    for row in records(client, PERSONAL, batch["id"]):
        assert row["effective"]["currency"] == "USD" and row["currency_source"] == "default"
        assert codes(row) == ["account_missing"]


def test_currency_comes_from_the_review_then_the_file_then_the_account_then_the_default(api):
    client, _, _ = api
    settings(client, {"default_currency": "USD"})
    stated = import_csv(api, PERSONAL, "Date,Description,Account Number,Debit EUR,Credit EUR\n2026-03-01,Synthetic Euro,FILE-1,5.00,\n")
    row = records(client, PERSONAL, stated["id"])[0]
    assert (row["effective"]["currency"], row["currency_source"]) == ("EUR", "file")
    blank = import_csv(api, PERSONAL, NO_CURRENCY)
    register(client, PERSONAL, currency="CAD")
    row = records(client, PERSONAL, blank["id"])[0]
    assert (row["effective"]["currency"], row["currency_source"]) == ("CAD", "account")
    saved = review(client, PERSONAL, row["id"], {"currency": "GBP"}).json()
    assert (saved["effective"]["currency"], saved["currency_source"]) == ("GBP", "review")
    assert "account_currency_mismatch" in codes(saved)


def test_posting_uses_the_matched_account_and_the_fallback_currency(api):
    client, db_path, _ = api
    batch = import_csv(api, PERSONAL, NO_CURRENCY)
    card = register(client, PERSONAL, currency="CAD").json()
    assert post(client, PERSONAL, batch["id"]).status_code == 200
    connection = sqlite3.connect(db_path)
    rows = connection.execute("SELECT account_id, original_currency FROM transactions").fetchall()
    connection.close()
    assert rows == [(card["id"], "CAD"), (card["id"], "CAD")]
    posted = audit(db_path, "transaction_posted")
    assert {(e["account_source"], e["currency_source"]) for e in posted} == {("statement", "account")}
    settings(client, {"default_currency": "USD"})  # a later default never changes what was posted
    connection = sqlite3.connect(db_path)
    assert connection.execute("SELECT DISTINCT original_currency FROM transactions").fetchall() == [("CAD",)]
    connection.close()


# --- migration 10 --------------------------------------------------------------------------------------------

def test_migration_10_adds_optional_account_numbers_without_inferring_any(tmp_path, monkeypatch):
    real = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", 9)
    path = tmp_path / "v9.sqlite3"
    connection = connect(path)
    migrate(connection)
    connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency,account_identifier) "
                       "VALUES ('a','default-personal','Synthetic Legacy','synthetic legacy','other','CAD','LEGACY-1')")
    connection.commit()
    monkeypatch.setattr(db, "SCHEMA_VERSION", real)
    migrate(connection, tmp_path / "backups")
    row = connection.execute("SELECT account_number, account_number_key, account_identifier FROM bank_accounts").fetchone()
    assert tuple(row) == (None, None, "LEGACY-1")
    assert len(list((tmp_path / "backups").glob(f"*pre-v{real}*"))) >= 1
    connection.execute("UPDATE bank_accounts SET account_number = '12 34', account_number_key = '1234'")
    connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency,account_number,account_number_key) "
                       "VALUES ('b','default-business','Synthetic B','synthetic b','other','CAD','1234','1234')")
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency,account_number,account_number_key) "
                           "VALUES ('c','default-personal','Synthetic C','synthetic c','other','CAD','1234','1234')")
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("INSERT INTO bank_accounts(id,scope_id,name,name_key,account_type,currency,account_number) "
                           "VALUES ('d','default-personal','Synthetic D','synthetic d','other','CAD','5678')")
    connection.close()


def test_rows_that_only_get_a_currency_from_a_fallback_are_still_checked_for_overlaps(api):
    client, _, _ = api
    first = import_csv(api, PERSONAL, NO_CURRENCY)
    second = import_csv(api, PERSONAL, NO_CURRENCY + "2026-03-04,Synthetic Card Extra,5446 12XX XXXX 0897,1.00,\n")
    register(client, PERSONAL)
    for batch in (first, second):
        flagged = [row for row in records(client, PERSONAL, batch["id"]) if "overlap_unconfirmed" in codes(row)]
        assert len(flagged) == 2


def test_overlaps_are_also_found_when_the_currency_comes_from_the_default(api):
    client, _, _ = api
    settings(client, {"default_currency": "CAD"})
    first = import_csv(api, PERSONAL, NO_CURRENCY)
    second = import_csv(api, PERSONAL, NO_CURRENCY + f"2026-03-04,Synthetic Card Extra,{CARD},1.00,\n")
    for batch in (first, second):
        assert len([row for row in records(client, PERSONAL, batch["id"]) if "overlap_unconfirmed" in codes(row)]) == 2
