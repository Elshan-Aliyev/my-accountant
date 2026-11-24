"""File-level date-order inference for CSV statements (synthetic fixtures only)."""
import json
import sqlite3

from test_staged_review import PERSONAL, api, import_csv, records  # noqa: F401  (``api`` is a fixture)

from accounting.imports import _date_value, _parse_csv

HEADER = "Date,Description,Account Number,CAD$\n"


def parse(*dates, header=HEADER):
    body = "".join(f"{d},Synthetic Row {i},TEST-DATE,-1.00\n" for i, d in enumerate(dates))
    return _parse_csv((header + body).encode())


def dates(rows):
    return [r["transaction_date"] for r in rows]


def reasons(rows):
    return [r["review_reasons"] for r in rows]


def interpretation(row):
    return json.loads(row["record_json"]).get("date_interpretation")


def test_unambiguous_month_first_dates_resolve_the_ambiguous_ones():
    rows = parse("1/13/2025", "1/2/2025", "12/31/2024", "3/4/2025")
    assert dates(rows) == ["2025-01-13", "2025-01-02", "2024-12-31", "2025-03-04"]
    assert all("ambiguous_date" not in r for r in reasons(rows))
    assert interpretation(rows[1]) == {"status": "inferred", "order": "M/D/Y", "evidence_rows": 2, "original_text": "1/2/2025"}
    assert interpretation(rows[0]) is None  # an unambiguous date needed no inference
    assert json.loads(rows[1]["record_json"])["source_values"]["Date"] == "1/2/2025"  # original text kept


def test_unambiguous_day_first_dates_resolve_the_ambiguous_ones():
    rows = parse("13/1/2025", "2/3/2025", "25/12/2024")
    assert dates(rows) == ["2025-01-13", "2025-03-02", "2024-12-25"]
    assert interpretation(rows[1])["order"] == "D/M/Y"


def test_two_digit_years_and_dashes_are_inferred_when_the_whole_file_agrees():
    rows = parse("01-13-25", "01-02-25", "12-31-24")
    assert dates(rows) == ["2025-01-13", "2025-01-02", "2024-12-31"]


def test_a_file_with_no_disambiguating_date_stays_ambiguous():
    rows = parse("1/2/2025", "3/4/2025", "5/6/2025")
    assert dates(rows) == [None, None, None] and all("ambiguous_date" in r for r in reasons(rows))
    assert interpretation(rows[0]) == {"status": "insufficient_evidence", "evidence": {"D/M/Y": 0, "M/D/Y": 0}, "original_text": "1/2/2025"}


def test_a_single_unambiguous_date_is_not_enough_evidence():
    rows = parse("1/13/2025", "1/2/2025")
    assert dates(rows) == ["2025-01-13", None]
    assert interpretation(rows[1])["status"] == "insufficient_evidence"


def test_conflicting_orders_are_flagged_on_every_numeric_date_and_nothing_is_guessed():
    rows = parse("13/1/2025", "1/13/2025", "1/14/2025", "2/3/2025")
    assert dates(rows) == ["2025-01-13", "2025-01-13", "2025-01-14", None]  # each unambiguous value read as itself only
    assert all("conflicting_date_formats" in r for r in reasons(rows))
    assert "ambiguous_date" in reasons(rows)[3]
    assert interpretation(rows[3]) == {"status": "conflicting", "evidence": {"D/M/Y": 1, "M/D/Y": 2}, "original_text": "2/3/2025"}


def test_mixed_separators_or_year_widths_are_not_inferred():
    for mixed in (("1/13/2025", "1/14/2025", "2-3-2025"), ("1/13/2025", "1/14/2025", "2/3/25")):
        rows = parse(*mixed)
        assert dates(rows)[2] is None and "ambiguous_date" in reasons(rows)[2]
        assert interpretation(rows[2])["status"] == "mixed_formats"


def test_impossible_dates_are_unrecognized_and_never_count_as_evidence():
    assert _date_value("13/14/2025") == (None, ["unrecognized_date"])  # was reported as ambiguous
    assert _date_value("0/5/2025") == (None, ["unrecognized_date"])
    assert _date_value("2/30/2025") == (None, ["unrecognized_date"])
    rows = parse("2/30/2025", "2/31/2025", "1/2/2025")  # two impossible "month-first" values are not evidence
    assert dates(rows) == [None, None, None]
    assert reasons(rows)[0] == ["unrecognized_date"] and "ambiguous_date" in reasons(rows)[2]


def test_iso_and_written_dates_do_not_count_as_evidence_and_blank_lines_are_skipped():
    content = (HEADER + "2025-01-02,Synthetic Iso,TEST-DATE,-1.00\n\n"
               "\"Feb 3, 2025\",Synthetic Written,TEST-DATE,-1.00\n,,,\n1/2/2025,Synthetic Ambiguous,TEST-DATE,-1.00\n")
    rows = _parse_csv(content.encode())
    assert dates(rows) == ["2025-01-02", "2025-02-03", None]
    assert interpretation(rows[2])["status"] == "insufficient_evidence"


def test_inference_is_per_file_and_explained_in_the_review_payload(api):
    client, db_path, _ = api
    month_first = import_csv(api, PERSONAL, parse_text("1/13/2025", "1/14/2025", "2/3/2025"), name="a.csv")
    no_evidence = import_csv(api, PERSONAL, parse_text("4/5/2025", "6/7/2025"), name="b.csv")
    a = {r["source_locator"]: r for r in records(client, PERSONAL, month_first["id"])}
    b = records(client, PERSONAL, no_evidence["id"])
    assert a["row:4"]["transaction_date"] == "2025-02-03" and a["row:4"]["review_reasons"] == []
    assert a["row:4"]["interpretation_notes"] == [
        "Date read as month/day/year: 2 unambiguous dates in this file establish that order (original text: 2/3/2025)."]
    assert [r["transaction_date"] for r in b] == [None, None]  # the other file's order is never borrowed
    assert b[0]["interpretation_notes"] == [
        "Date left for review: this file has no unambiguous dates to establish month/day/year or day/month/year (original text: 4/5/2025)."]
    connection = sqlite3.connect(db_path)
    assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0  # nothing is posted by inference
    connection.close()


def parse_text(*values):
    return HEADER + "".join(f"{d},Synthetic Row {i},TEST-DATE,-1.00\n" for i, d in enumerate(values))
