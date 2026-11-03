"""Statement-layout PDF parsing (synthetic PDFs built in pdf_builder.py; no real statement is used)."""
import json
import uuid

import pytest

import accounting.imports as imports
from pdf_builder import activity_statement, build_pdf, card_statement, chequing_statement
from test_staged_review import PERSONAL, api, records, validation  # noqa: F401  (``api`` is a fixture)


@pytest.fixture(autouse=True)
def no_ocr(monkeypatch):
    """OCR is optional; these tests pin the behaviour when it is not installed."""
    monkeypatch.setattr(imports, "_ocr_image", lambda image: (_ for _ in ()).throw(RuntimeError("Tesseract OCR is not installed")))


def parse(data):
    rows, pages = imports._parse_pdf(data)
    return rows, pages


def money(row):
    return (row["debit_minor"], row["credit_minor"])


def details(row):
    return json.loads(row["record_json"])


def is_statement(row):
    return "statement" in details(row)


# --- deposit-account layout ----------------------------------------------------------------------------------

def test_chequing_rows_dates_directions_and_wrapped_descriptions():
    rows, pages = parse(chequing_statement())
    assert pages == 2 and len(rows) == 6  # opening/closing balances, summary lines, legal text and noise are not rows
    assert [r["transaction_date"] for r in rows] == ["2022-12-05", "2022-12-12", "2022-12-12", "2022-12-20", "2022-12-28", "2023-01-03"]
    assert [r["description"] for r in rows] == ["Synthetic Grocery", "Synthetic Online Transfer", "Synthetic Transfer Two",
                                                "Synthetic Payroll Deposit", "Synthetic Bill Payment - Synthetic Hydro Company", "Monthly fee"]
    assert [money(r) for r in rows] == [(2000, None), (1000, None), (1500, None), (None, 25000), (8050, None), (500, None)]
    assert {r["account_identifier"] for r in rows} == {"01234-5678901"}
    assert {r["currency"] for r in rows} == {None}  # "$" alone does not establish the currency
    assert all(r["review_reasons"] == ["missing_currency"] for r in rows)
    assert [r["source_locator"].split(":line:")[0] for r in rows] == ["page:1"] * 5 + ["page:2"]
    assert all(r["extraction_method"] == "pdf_text" and is_statement(r) for r in rows)


def test_chequing_totals_and_running_balances_are_reconciled_and_explained():
    rows, _ = parse(chequing_statement())
    statement = details(rows[0])["statement"]
    assert statement["layout"] == "deposit_account" and statement["period"] == ["2022-12-03", "2023-01-03"]
    assert statement["reconciliation"] == {"total_withdrawals": True, "total_deposits": True, "opening_to_closing": True, "running_balances": True}
    assert details(rows[4])["balance_after_minor"] == 112450
    notes = details(rows[0])["statement_notes"]
    assert notes[0].startswith("Read from a deposit-account statement table (page 1")
    assert "Statement totals reconciled" in notes[1]
    assert "does not state a currency" in notes[2]


def test_chequing_totals_that_do_not_match_flag_every_row():
    rows, _ = parse(chequing_statement(withdrawal_total="131.50"))
    assert all("statement_totals_unreconciled" in r["review_reasons"] for r in rows)
    assert details(rows[0])["statement"]["reconciliation"]["total_withdrawals"] is False
    assert any("do not match" in note for note in details(rows[0])["statement_notes"])


def test_chequing_running_balance_mismatch_is_caught():
    rows, _ = parse(chequing_statement(fee_balance="1,119.40"))
    assert details(rows[0])["statement"]["reconciliation"]["running_balances"] is False
    assert all("statement_totals_unreconciled" in r["review_reasons"] for r in rows)


def test_reconciliation_warning_does_not_make_clear_withdrawal_direction_ambiguous(api):
    client, _, tmp_path = api
    folder = tmp_path / f"reconcile-{uuid.uuid4().hex[:8]}"
    folder.mkdir()
    (folder / "statement.pdf").write_bytes(chequing_statement(fee_balance="1,119.40"))
    preview = client.post(f"/scopes/{PERSONAL}/imports/preview", json={"selected_folder": str(folder)}).json()
    batch = client.post(f"/scopes/{PERSONAL}/imports/scan", json={
        "selected_folder": str(folder), "preview_token": preview["preview_token"]
    }).json()
    client.post(f"/scopes/{PERSONAL}/imports/{batch['id']}/process")
    account = client.post(f"/scopes/{PERSONAL}/accounts", json={
        "name": "Synthetic CAD Chequing", "account_type": "chequing", "currency": "CAD",
        "account_number": "01234-5678901",
    }).json()

    rows = records(client, PERSONAL, batch["id"])

    assert rows
    assert all("statement_totals_unreconciled" in row["review_reasons"] for row in rows)
    assert all(row["review"]["account_id"] == account["id"] for row in rows)
    assert all(row["effective"]["currency"] == "CAD" for row in rows)
    assert all(row["eligible"] for row in rows)
    assert all("amount_needs_review" not in {finding["code"] for finding in row["findings"]} for row in rows)
    assert validation(client, PERSONAL, batch["id"])["counts"]["ready"] == len(rows)


def test_a_date_outside_the_statement_period_is_flagged():
    rows, _ = parse(chequing_statement(last_row_date="9 Jan"))
    assert rows[-1]["transaction_date"] == "2023-01-09" and "date_outside_statement_period" in rows[-1]["review_reasons"]


# --- credit-card layout --------------------------------------------------------------------------------------

def test_card_rows_sections_signs_and_wrapping():
    rows, pages = parse(card_statement())
    transactions = [r for r in rows if is_statement(r)]
    assert pages == 6 and len(transactions) == 5  # summary, interest and equal-payments tables are not rows
    assert [r["description"] for r in transactions] == ["SYNTHETIC PAYMENT THANK YOU", "SYNTHETIC STORE REFUND TORONTO ON",
                                                        "SYNTHETIC COFFEE #1 TORONTO ON", "SYNTHETIC HARDWARE STORE WITH A LONG NAME ON",
                                                        "SYNTHETIC GROCERY TORONTO ON"]
    assert [money(r) for r in transactions] == [(None, 50000), (None, 1200), (425, None), (10100, None), (4000, None)]
    assert [r["transaction_date"] for r in transactions] == ["2021-07-02", "2021-06-20", "2021-06-12", "2021-06-30", "2021-07-05"]
    assert [details(r)["posting_date"] for r in transactions] == ["2021-07-03", "2021-06-21", "2021-06-13", "2021-07-02", "2021-07-06"]
    assert [details(r)["section"] for r in transactions] == ["Payments received", "Returns and other credits", "Purchases", "Purchases", "Purchases"]
    assert {r["account_identifier"] for r in transactions} == {"5555 55XX XXXX 1234"}
    assert all(r["review_reasons"] == ["missing_currency"] for r in transactions)
    assert transactions[4]["source_locator"].startswith("page:5:")  # purchases continue on the next page
    assert all("continued" not in r["description"] for r in transactions)  # a page footer is never part of a row


def test_card_reconciliation_and_the_unread_image_page():
    rows, _ = parse(card_statement())
    unread = [r for r in rows if not is_statement(r)]
    assert [(r["source_locator"], r["review_reasons"]) for r in unread] == [("page:2", ["ocr_unavailable"])]  # only the textless page
    assert rows[0] is unread[0]  # kept in page order
    first = next(r for r in rows if is_statement(r))
    statement = details(first)["statement"]
    assert statement["layout"] == "credit_card" and statement["unread_pages"] == [2]
    assert all(statement["reconciliation"].values())
    assert any("Page 2 has no text layer" in note for note in details(first)["statement_notes"])


def test_card_totals_that_do_not_match_or_charges_without_rows_are_flagged():
    for statement in (card_statement(purchase_total="145.26"), card_statement(interest="3.10")):
        rows, _ = parse(statement)
        transactions = [r for r in rows if is_statement(r)]
        assert all("statement_totals_unreconciled" in r["review_reasons"] for r in transactions)


def test_a_credit_section_row_with_a_positive_amount_is_not_given_a_direction():
    rows, _ = parse(card_statement(refund="12.00", returns_summary="12.00"))
    refund = next(r for r in rows if "REFUND" in (r["description"] or ""))
    assert money(refund) == (None, None) and "ambiguous_direction" in refund["review_reasons"]


# --- fallback, provenance and duplicates ---------------------------------------------------------------------

def test_an_unrecognized_layout_keeps_the_generic_review_behaviour():
    rows, _ = parse(build_pdf([[(45, 700, "2026-01-05 Synthetic line 12.34")]]))
    assert [r["extraction_method"] for r in rows] == ["pdf_text"] and not is_statement(rows[0])
    assert "ambiguous_direction" in rows[0]["review_reasons"]


def test_statement_rows_keep_provenance_and_the_same_file_is_never_staged_twice(api):
    client, _, tmp_path = api
    folder = tmp_path / f"pdf-{uuid.uuid4().hex[:8]}"
    folder.mkdir()
    (folder / "statement.pdf").write_bytes(chequing_statement())

    def scan():
        token = client.post(f"/scopes/{PERSONAL}/imports/preview", json={"selected_folder": str(folder)}).json()["preview_token"]
        batch = client.post(f"/scopes/{PERSONAL}/imports/scan", json={"selected_folder": str(folder), "preview_token": token}).json()
        return client.post(f"/scopes/{PERSONAL}/imports/{batch['id']}/process").json()

    first = scan()
    staged = records(client, PERSONAL, first["id"])
    assert len(staged) == 6 and all(r["source_status"] == "available" and r["sha256"] and r["document_id"] for r in staged)
    assert staged[0]["interpretation_notes"][0].startswith("Read from a deposit-account statement table")
    second = scan()
    assert records(client, PERSONAL, second["id"]) == []  # an exact repeat of the file is a duplicate, not new rows


def test_card_rows_match_the_registered_card_by_its_printed_number(api):
    client, _, tmp_path = api
    folder = tmp_path / f"pdf-{uuid.uuid4().hex[:8]}"
    folder.mkdir()
    (folder / "card.pdf").write_bytes(card_statement())
    token = client.post(f"/scopes/{PERSONAL}/imports/preview", json={"selected_folder": str(folder)}).json()["preview_token"]
    batch = client.post(f"/scopes/{PERSONAL}/imports/scan", json={"selected_folder": str(folder), "preview_token": token}).json()
    client.post(f"/scopes/{PERSONAL}/imports/{batch['id']}/process")
    card = client.post(f"/scopes/{PERSONAL}/accounts", json={
        "name": "Synthetic Card", "account_type": "credit_card", "currency": "CAD", "account_number": "5555 55XX XXXX 1234"}).json()
    transactions = [r for r in records(client, PERSONAL, batch["id"]) if r["source_locator"].count(":") == 3]
    assert len(transactions) == 5
    for row in transactions:
        assert (row["review"]["account_id"], row["review"]["account_source"]) == (card["id"], "statement")
        assert (row["effective"]["currency"], row["currency_source"]) == ("CAD", "account")
        assert not {"account_missing", "currency_missing", "currency_needs_review"} & {f["code"] for f in row["findings"]}


def test_the_unread_page_row_explains_what_the_reconciliation_says_about_it():
    rows, _ = parse(card_statement())
    unread = next(r for r in rows if not is_statement(r))
    notes = imports.interpretation_notes(details(unread))
    assert notes[0].startswith("Page 2 has no text the app can read")
    assert any("totals match the transactions read from the other pages" in note for note in notes)
    rows, _ = parse(card_statement(purchase_total="145.26"))
    unread = next(r for r in rows if not is_statement(r))
    assert any("do not match" in note and "may hold transactions" in note for note in imports.interpretation_notes(details(unread)))


# --- account-activity layout ---------------------------------------------------------------------------------

def test_activity_rows_signs_wrapped_descriptions_and_currency():
    rows, pages = parse(activity_statement())
    assert pages == 2 and len(rows) == 3  # summary, notes, footers and the wrapped line are not rows
    assert [r["transaction_date"] for r in rows] == ["2025-11-03", "2025-11-05", "2025-11-28"]
    assert [r["description"] for r in rows] == [
        "Interac e-Transfer® received Synthetic Payer Inc., account ****1234 (received on 2025-11-03)", "SYNTHETIC GROCER", "SYNTHETIC COFFEE"]
    assert [money(r) for r in rows] == [(None, 15000), (4550, None), (1000, None)]
    assert {r["currency"] for r in rows} == {"CAD"}  # stated by the column headings
    assert {r["account_identifier"] for r in rows} == {"12345678"}
    assert all(r["review_reasons"] == [] for r in rows)
    assert details(rows[1])["posted_date"] == "2025-11-06" and details(rows[1])["balance_after_minor"] == 110450


def test_activity_balances_are_reconciled_and_explained():
    rows, _ = parse(activity_statement())
    statement = details(rows[0])["statement"]
    assert statement["layout"] == "account_activity" and statement["period"] == ["2025-11-01", "2025-11-30"]
    assert statement["reconciliation"] == {"rows_complete": True, "opening_to_closing": True, "running_balances": True}
    notes = details(rows[0])["statement_notes"]
    assert notes[0].startswith("Read from an account-activity statement table (page 1")
    assert "Statement totals reconciled" in notes[1]
    assert "in CAD, as the statement's column headings state" in notes[2]


@pytest.mark.parametrize("kwargs,check", [
    ({"closing": "$1,094.40"}, "opening_to_closing"),
    ({"last_balance": "$1,094.40"}, "running_balances"),
    ({"coffee": "$10.00", "last_balance": "$1,114.50", "closing": "$1,114.50"}, None),  # a sign change that still adds up
])
def test_activity_mismatches_flag_every_row(kwargs, check):
    rows, _ = parse(activity_statement(**kwargs))
    reconciliation = details(rows[0])["statement"]["reconciliation"]
    if check is None:
        assert all(reconciliation.values()) and money(rows[-1]) == (None, 1000)
    else:
        assert reconciliation[check] is False
        assert all("statement_totals_unreconciled" in r["review_reasons"] for r in rows)


def test_activity_date_outside_the_period_is_flagged():
    rows, _ = parse(activity_statement(last_date="2025-12-02"))
    assert "date_outside_statement_period" in rows[-1]["review_reasons"]


@pytest.mark.parametrize("token,value", [("–$45.50", -4550), ("−12.00", -1200), ("$150.00", 15000), ("- 3.00", -300), ("–", None)])
def test_amounts_with_typographic_minus_signs(token, value):
    from accounting.pdf_statements import amount_minor
    assert amount_minor(token) == value


def test_activity_a_purchase_made_before_the_period_but_posted_in_it_is_not_flagged():
    data = activity_statement().replace(b"(2025-11-05) Tj ET\nBT /F1 8 Tf 86.00 524.00 Td (2025-11-06)", b"(2025-10-31) Tj ET\nBT /F1 8 Tf 86.00 524.00 Td (2025-11-01)")
    rows, _ = parse(data)
    assert rows[1]["transaction_date"] == "2025-10-31" and details(rows[1])["posted_date"] == "2025-11-01"
    assert "date_outside_statement_period" not in rows[1]["review_reasons"]
