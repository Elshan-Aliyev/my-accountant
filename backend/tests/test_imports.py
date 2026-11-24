import sqlite3

from accounting.db import migrate
from accounting.imports import _date_value, _money_value, _normalize_row, _pdf_rows, process_batch, scan_folder


def database() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    migrate(connection)
    return connection


def test_csv_scan_hashes_parses_and_detects_repeat_files(tmp_path):
    csv_text = "Date,Description,Account Number,Amount\n2025-01-03,Coffee,checking,-12.34\n"
    first = tmp_path / "statement.csv"
    duplicate = tmp_path / "copy.csv"
    first.write_text(csv_text, encoding="utf-8")
    duplicate.write_text(csv_text, encoding="utf-8")
    (tmp_path / "payload.exe").write_bytes(b"MZ\x90\x00not executable in this test")
    disguised = tmp_path / "renamed.csv"
    disguised.write_bytes(b"MZ\x90\x00not a CSV")

    connection = database()
    batch = scan_folder(connection, str(tmp_path), "default-personal")
    statuses = {item["relative_path"]: item["status"] for item in batch["files"]}
    assert {statuses["statement.csv"], statuses["copy.csv"]} == {"discovered", "duplicate"}
    assert statuses["payload.exe"] == "rejected"
    assert statuses["renamed.csv"] == "rejected"

    result = process_batch(connection, batch["id"])
    assert result["status"] == "partial"
    assert result["record_count"] == 1
    record = connection.execute("SELECT * FROM import_records").fetchone()
    assert record["transaction_date"] == "2025-01-03"
    assert record["debit_minor"] == 1234
    assert record["credit_minor"] is None
    assert record["account_identifier"] == "checking"


def test_date_and_money_normalization_preserve_ambiguity():
    assert _date_value("2025-02-03") == ("2025-02-03", [])
    assert _date_value("03/04/2025") == (None, ["ambiguous_date"])
    assert _date_value("31/03/2025") == ("2025-03-31", [])
    assert _money_value("(1,234.56)") == (123456, None, None, [])
    assert _money_value("CAD 1,234.56") == (None, 123456, "CAD", [])


def test_explicit_empty_amount_columns_require_review():
    row = _normalize_row(
        ["Date", "Description", "Debit", "Credit"],
        ["2025-01-02", "Formula without cached value", None, None],
        "row:2",
        "xlsx",
    )
    assert row is not None
    assert row["debit_minor"] is None and row["credit_minor"] is None
    assert "missing_amount" in row["review_reasons"]


def test_positive_value_in_explicit_debit_column_is_a_clear_debit():
    row = _normalize_row(
        ["Date", "Description", "Account Number", "Debit CAD", "Credit CAD"],
        ["2025-02-03", "Synthetic Supplies", "TEST-001", "12.34", ""],
        "row:2",
        "csv",
    )
    assert row["debit_minor"] == 1234 and row["credit_minor"] is None
    assert row["currency"] == "CAD"
    assert row["review_reasons"] == []


def test_negative_value_in_explicit_debit_column_requires_review():
    row = _normalize_row(
        ["Date", "Description", "Account Number", "Debit CAD", "Credit CAD"],
        ["2025-02-03", "Reversal", "TEST-001", "-12.34", ""],
        "row:2",
        "csv",
    )
    assert row["debit_minor"] == 1234
    assert "debit_sign_conflict" in row["review_reasons"]


def test_amount_without_any_currency_evidence_requires_review():
    row = _normalize_row(
        ["Date", "Description", "Account Number", "Debit", "Credit"],
        ["2025-02-04", "Synthetic Refund", "TEST-001", "", "4.50"],
        "row:2",
        "csv",
    )
    assert row["credit_minor"] == 450
    assert row["currency"] is None
    assert "missing_currency" in row["review_reasons"]


def test_split_column_csv_overlap_is_flagged_across_documents(tmp_path):
    header = "Date,Description,Account Number,Debit CAD,Credit CAD\n"
    for name in ("first", "second"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "statement.csv").write_text(header + "2025-02-03,Synthetic Supplies,TEST-001,12.34,\n" + ("" if name == "second" else "2025-02-04,Synthetic Refund,TEST-001,,4.50\n"), encoding="utf-8")
    connection = database()
    for name in ("first", "second"):
        result = process_batch(connection, scan_folder(connection, str(tmp_path / name), "default-business")["id"])
    assert result["overlap_candidate_count"] == 1


def test_file_whose_only_issue_is_an_overlap_stays_in_review(tmp_path):
    for name in ("first", "second"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "statement.csv").write_text(
            "Date,Description,Account Number,Amount CAD\n2025-01-03,Coffee,1234,-12.34\n" + ("2025-01-04,Tea,1234,-3.00\n" if name == "first" else ""),
            encoding="utf-8",
        )
    connection = database()
    for name in ("first", "second"):
        result = process_batch(connection, scan_folder(connection, str(tmp_path / name), "default-personal")["id"])
    assert result["overlap_candidate_count"] == 1
    assert result["files"][0]["status"] == "review"
    assert result["status"] == "partial"


def test_csv_supports_bom_semicolon_tabs_and_multiline_quoted_text():
    from accounting.imports import _parse_csv

    semicolon = _parse_csv(
        b"\xef\xbb\xbfDate;Description;Amount CAD\n2025-01-02;Cafe;(1,234.56)\n"
    )
    assert semicolon[0]["debit_minor"] == 123456
    tab = _parse_csv(b"Date\tDescription\tAmount CAD\n2025-01-02\tShop\t-12.50\n")
    assert tab[0]["debit_minor"] == 1250
    multiline = _parse_csv(
        b'Date,Description,Amount CAD\n2025-01-02,"Shop, north\nbranch",-12.50\n'
    )
    assert multiline[0]["description"] == "Shop, north\nbranch"
    assert multiline[0]["debit_minor"] == 1250


def test_xlsx_formula_without_cached_value_is_not_executed_and_needs_review():
    from io import BytesIO

    from openpyxl import Workbook

    from accounting.imports import _parse_document

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Date", "Description", "Debit", "Credit"])
    sheet.append(["2025-01-02", "Formula", "=1+2", None])
    buffer = BytesIO()
    workbook.save(buffer)
    rows, _ = _parse_document("xlsx", buffer.getvalue())
    assert len(rows) == 1
    assert rows[0]["debit_minor"] is None and rows[0]["credit_minor"] is None
    assert "missing_amount" in rows[0]["review_reasons"]


def test_jpeg_without_local_ocr_engine_remains_in_review(monkeypatch):
    from io import BytesIO

    from PIL import Image

    from accounting.imports import _parse_jpeg

    image_bytes = BytesIO()
    Image.new("RGB", (10, 10), "white").save(image_bytes, format="JPEG")
    monkeypatch.setattr("accounting.imports._ocr_image", lambda image: (_ for _ in ()).throw(RuntimeError("Tesseract missing")))
    rows = _parse_jpeg(image_bytes.getvalue())
    assert len(rows) == 1
    assert rows[0]["debit_minor"] is None and rows[0]["credit_minor"] is None
    assert "ocr_unavailable" in rows[0]["review_reasons"]


def test_xlsx_rows_are_parsed_with_sheet_and_row_locations(tmp_path):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Transactions"
    sheet.append(["Transaction Date", "Description", "Debit", "Credit", "Account Number"])
    sheet.append(["2025-04-12", "Office supplies", 23.45, None, "operating"])
    workbook.save(tmp_path / "ledger.xlsx")

    connection = database()
    batch = scan_folder(connection, str(tmp_path), "default-business")
    result = process_batch(connection, batch["id"])
    assert result["record_count"] == 1
    record = connection.execute("SELECT * FROM import_records").fetchone()
    assert record["source_locator"] == "sheet:Transactions!row:2"
    assert record["transaction_date"] == "2025-04-12"
    assert record["debit_minor"] == 2345
    assert record["account_identifier"] == "operating"


def test_xlsx_account_column_matches_common_excel_variants():
    row = _normalize_row(
        ["Date", "Description", "Account #", "Debit CAD", "Credit CAD"],
        ["2025-04-12", "Office supplies", "TEST-001", "23.45", ""],
        "sheet:Transactions!row:2",
        "xlsx",
    )
    assert row is not None
    assert row["account_identifier"] == "TEST-001"
    assert row["debit_minor"] == 2345


def test_xlsx_account_column_matches_ac_no_variant():
    row = _normalize_row(
        ["Date", "Description", "A/C No", "Debit CAD", "Credit CAD"],
        ["2025-04-12", "Office supplies", "TEST-001", "23.45", ""],
        "sheet:Transactions!row:2",
        "xlsx",
    )
    assert row is not None
    assert row["account_identifier"] == "TEST-001"
    assert row["debit_minor"] == 2345


def test_xlsx_top_row_account_number_is_carried_to_transaction_rows():
    from io import BytesIO

    from openpyxl import Workbook

    from accounting.imports import _parse_xlsx

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Transactions"
    sheet["B1"] = "Account #"
    sheet["C1"] = "7869"
    sheet.append(["Filter", "Date", "Description", "Sub-description", "Status", "Type of Transaction", "Amount", "Currency"])
    sheet.append([None, "2026-01-28", "Synthetic shop", None, "Posted", "Purchase", 81.26, "CAD"])
    data = BytesIO()
    workbook.save(data)

    rows = _parse_xlsx(data.getvalue())
    assert len(rows) == 1
    assert rows[0]["account_identifier"] == "7869"
    assert rows[0]["source_locator"] == "sheet:Transactions!row:3"


def test_pdf_text_rows_are_extracted_without_guessing_multiple_columns():
    rows = _pdf_rows("2025-03-04 Grocery Store 12.34\n2025-03-05 Vendor 5.00 42.00", 2, "pdf_text")
    assert len(rows) == 2
    assert rows[0]["transaction_date"] == "2025-03-04"
    assert rows[1]["debit_minor"] is None
    assert "multiple_amounts_without_headers" in rows[1]["review_reasons"]


def test_unsigned_pdf_amount_keeps_magnitude_without_guessing_direction():
    import json

    row = _pdf_rows("2025-03-04 Grocery Store 12.34", 1, "pdf_text")[0]
    assert row["debit_minor"] is None and row["credit_minor"] is None
    assert {"ambiguous_direction", "missing_currency"} <= set(row["review_reasons"])
    assert json.loads(row["record_json"])["unsigned_amount_minor"] == 1234


def test_explicitly_negative_pdf_amount_is_a_debit():
    row = _pdf_rows("2025-03-04 Grocery Store -12.34 CAD", 1, "pdf_text")[0]
    assert row["debit_minor"] == 1234 and row["credit_minor"] is None
    assert row["currency"] == "CAD"
    assert "ambiguous_direction" not in row["review_reasons"]


def test_real_pdf_text_extraction_preserves_page_and_amount():
    from accounting.imports import _parse_pdf

    content = b"BT /F1 12 Tf 72 720 Td (2025-01-02 Sample Store purchase 12.34) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(offsets)}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        pdf += f"{offset:010d} 00000 n \n".encode()
    pdf += f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()

    rows, pages = _parse_pdf(bytes(pdf))
    assert pages == 1
    assert len(rows) == 1
    assert rows[0]["source_locator"] == "page:1:line:1"
    assert rows[0]["transaction_date"] == "2025-01-02"
    assert rows[0]["description"] == "Sample Store purchase"
    assert rows[0]["debit_minor"] is None and rows[0]["credit_minor"] is None
    assert "ambiguous_direction" in rows[0]["review_reasons"]


def test_scanned_pdf_without_tesseract_remains_in_review(monkeypatch):
    from accounting.imports import _parse_pdf
    monkeypatch.setattr("accounting.imports._ocr_image", lambda image: (_ for _ in ()).throw(RuntimeError("Tesseract missing")))

    content = b"BT /F1 12 Tf 72 720 Td (image-only page) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(offsets)}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        pdf += f"{offset:010d} 00000 n \n".encode()
    pdf += f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()

    rows, _ = _parse_pdf(bytes(pdf))
    assert len(rows) == 1
    assert rows[0]["transaction_date"] is None
    assert rows[0]["debit_minor"] is None and rows[0]["credit_minor"] is None
    assert "ocr_unavailable" in rows[0]["review_reasons"]


def test_same_transaction_in_another_document_is_preserved_and_flagged(tmp_path):
    first_folder = tmp_path / "first"
    second_folder = tmp_path / "second"
    first_folder.mkdir()
    second_folder.mkdir()
    (first_folder / "statement.csv").write_text(
        "Date,Description,Account Number,Amount CAD,Note\n2025-01-03,Coffee,1234,-12.34,first\n", encoding="utf-8"
    )
    (second_folder / "statement.csv").write_text(
        "Date,Description,Account Number,Amount CAD,Note\n2025-01-03,  COFFEE  ,1234,-12.34,second\n", encoding="utf-8"
    )
    connection = database()
    for folder in (first_folder, second_folder):
        batch = scan_folder(connection, str(folder), "default-personal")
        result = process_batch(connection, batch["id"])
    assert result["record_count"] == 1
    assert result["overlap_candidate_count"] == 1
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 2
    reasons = connection.execute(
        "SELECT r.review_reasons_json FROM import_record_overlap_candidates c JOIN import_records r ON r.id=c.record_id"
    ).fetchone()[0]
    assert "overlap_candidate" in reasons
    assert connection.execute("SELECT COUNT(*) FROM import_record_overlap_candidates").fetchone()[0] == 1


def test_failed_file_rolls_back_all_rows_and_can_be_retried(tmp_path):
    source = tmp_path / "statement.csv"
    source.write_text(
        "Date,Description,Account Number,Amount CAD\n"
        "2025-01-02,First row,1234,-1.00\n"
        "2025-01-03,Second row,1234,-2.00\n",
        encoding="utf-8",
    )
    connection = database()
    batch = scan_folder(connection, str(tmp_path), "default-personal")
    connection.execute(
        "CREATE TRIGGER injected_row_failure BEFORE INSERT ON import_records "
        "WHEN NEW.source_locator='row:3' BEGIN SELECT RAISE(ABORT,'injected'); END"
    )
    connection.commit()

    failed = process_batch(connection, batch["id"])
    file = next(item for item in failed["files"] if item["relative_path"] == "statement.csv")
    assert file["status"] == "failed"
    assert file["record_count"] == 0
    assert failed["record_count"] == 0
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 0

    connection.execute("DROP TRIGGER injected_row_failure")
    connection.commit()
    retried = process_batch(connection, batch["id"])
    file = next(item for item in retried["files"] if item["relative_path"] == "statement.csv")
    assert file["status"] == "parsed"
    assert file["record_count"] == 2
    assert retried["record_count"] == 2
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 2


def test_content_duplicate_survives_database_reopen(tmp_path):
    from accounting.db import connect

    first_folder = tmp_path / "first"
    second_folder = tmp_path / "second"
    first_folder.mkdir()
    second_folder.mkdir()
    content = "Date,Description,Account Number,Amount CAD\n2025-01-03,Coffee,1234,-12.34\n"
    (first_folder / "statement.csv").write_text(content, encoding="utf-8")
    (second_folder / "renamed.csv").write_text(content, encoding="utf-8")
    database_path = tmp_path / "isolated.sqlite3"

    connection = connect(database_path)
    migrate(connection)
    first_batch = scan_folder(connection, str(first_folder), "default-personal")
    process_batch(connection, first_batch["id"])
    connection.close()

    connection = connect(database_path)
    migrate(connection)
    second_batch = scan_folder(connection, str(second_folder), "default-personal")
    assert second_batch["files"][0]["status"] == "duplicate"
    processed = process_batch(connection, second_batch["id"])
    assert processed["record_count"] == 0
    assert connection.execute("SELECT COUNT(*) FROM source_documents").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM import_records").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    connection.close()
