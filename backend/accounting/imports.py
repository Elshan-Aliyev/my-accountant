"""Safe local discovery and deterministic statement parsing for Sprint 2."""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import uuid
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from accounting.db import CROSS_SCOPE_ERROR, CROSS_SCOPE_MESSAGE
from accounting.evidence import EVIDENCE_MESSAGES, EvidenceError, evidence_path, evidence_root, preserve_evidence

SUPPORTED = {".csv": "csv", ".xls": "xls", ".xlsx": "xlsx", ".pdf": "pdf", ".jpg": "jpeg", ".jpeg": "jpeg"}
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_ZIP_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_ZIP_ENTRIES = 5000
MAX_FILES_PER_SCAN = 5000
# Above this many files the import preview asks for an extra acknowledgement before Start Import.
LARGE_FOLDER_FILES = 100
STALE_PREVIEW = "The folder changed after it was previewed. Review it again before importing."
MAX_ROWS_PER_SHEET = 100_000

_DATE_RE = re.compile(
    r"(?<!\d)(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|"
    r"[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})(?!\d)"
)
_MONEY_RE = re.compile(r"(?<![\w.])\(?-?\s*\$?\s*\d[\d,]*(?:\.\d{1,4})\)?(?!\w)")
_CURRENCY_HEADER_RE = re.compile(r"^(CAD|USD|EUR|GBP|AUD|NZD|JPY)\s*\$?$", re.I)
_CURRENCY_TOKEN_RE = re.compile(r"\b(CAD|USD|EUR|GBP|AUD|NZD|JPY)\b", re.I)


def _currency_token(text: Any) -> str | None:
    match = _CURRENCY_TOKEN_RE.search(str(text or ""))
    return match.group(1).upper() if match else None


class ImportErrorDetail(ValueError):
    """A safe, user-displayable import request error."""


# One response for unknown scopes, unknown IDs and IDs that belong to another scope, so callers
# cannot use error differences to learn what exists elsewhere.
NOT_FOUND = "Import resource not found"


def _audit(connection: sqlite3.Connection, action: str, entity_type: str, entity_id: str,
           after: dict[str, Any], before: dict[str, Any] | None = None, actor: str = "user") -> None:
    """Write an audit event in the caller's transaction. Payloads hold only IDs, counts and codes."""
    connection.execute(
        "INSERT INTO audit_events(id,actor,action,entity_type,entity_id,before_json,after_json) VALUES (?,?,?,?,?,?,?)",
        (_id(), actor, action, entity_type, entity_id,
         json.dumps(before, sort_keys=True) if before is not None else None, json.dumps(after, sort_keys=True)),
    )


def require_scope(connection: sqlite3.Connection, scope_id: str) -> None:
    if connection.execute("SELECT 1 FROM accounting_scopes WHERE id = ?", (scope_id,)).fetchone() is None:
        raise ImportErrorDetail(NOT_FOUND)


def _require_batch(connection: sqlite3.Connection, scope_id: str, batch_id: str) -> None:
    # Batch scope is immutable (migration 3 trigger) and batches are never deleted, so this check
    # cannot be invalidated before the caller acts on the batch.
    if not _batch_scope_exists(connection, scope_id, batch_id):
        raise ImportErrorDetail(NOT_FOUND)


def _overlap_fingerprint(scope_id: str, record: dict[str, Any]) -> str | None:
    """Fingerprint only fully identified normalized transactions; never infer missing fields."""
    account = re.sub(r"\s+", "", str(record.get("account_identifier") or "")).casefold()
    description = re.sub(r"\s+", " ", str(record.get("description") or "").strip()).casefold()
    txn_date = record.get("transaction_date")
    currency = str(record.get("currency") or "").upper()
    debit, credit = record.get("debit_minor"), record.get("credit_minor")
    if not (txn_date and account and description and currency and ((debit is not None) ^ (credit is not None))):
        return None
    payload = json.dumps([scope_id, account, txn_date, description, debit, credit, currency], separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _id() -> str:
    return str(uuid.uuid4())


def _canonical_header(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").strip().lower()).strip()


def _date_value(value: Any) -> tuple[str | None, list[str]]:
    if isinstance(value, datetime):
        return value.date().isoformat(), []
    if isinstance(value, date):
        return value.isoformat(), []
    raw = str(value or "").strip()
    if not raw:
        return None, ["missing_date"]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat(), []
        except ValueError:
            pass
    match = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})", raw)
    if match:
        first, second, year = (int(part) for part in match.groups())
        year = year + (2000 if year < 100 else 0)
        day_first, month_first = _valid_date(year, second, first), _valid_date(year, first, second)
        if day_first and month_first:
            return None, ["ambiguous_date"]  # both readings are real dates: the row alone cannot decide
        if day_first or month_first:
            return (day_first or month_first).isoformat(), []
        return None, ["unrecognized_date"]  # no reading is a real date (e.g. 13/14/2025, 0/5/2025, 2/30/2025)
    return None, ["unrecognized_date"]


def _valid_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


# A numeric day/month date: separator and year width must be the same across a file for its order to be inferred.
_NUMERIC_DATE = re.compile(r"(\d{1,2})([/-])(\d{1,2})\2(\d{2}|\d{4})")
_ORDER_WORDS = {"M/D/Y": "month/day/year", "D/M/Y": "day/month/year"}
MIN_DATE_ORDER_EVIDENCE = 2


def _infer_date_order(records: list[dict[str, Any]], raw_dates: list[str]) -> None:
    """Resolve a file's ambiguous day/month dates from its own unambiguous ones (in place).

    Evidence is a real date whose first part only fits as a day (D/M/Y) or only as a month (M/D/Y). The order is
    applied to the file's ambiguous rows only when at least ``MIN_DATE_ORDER_EVIDENCE`` dates agree, none
    disagree, and every numeric date uses the same separator and year width. Conflicting evidence flags every
    numeric date for review; otherwise the ambiguity stays. Each affected row records what was decided and its
    original text; the order never leaves this file.
    """
    numeric = [(record, raw, match) for record, raw in zip(records, raw_dates, strict=False)
               if (match := _NUMERIC_DATE.fullmatch(raw.strip()))]
    if not numeric:
        return
    evidence = {"D/M/Y": 0, "M/D/Y": 0}
    for _, _, match in numeric:
        first, second, year = int(match.group(1)), int(match.group(3)), int(match.group(4))
        year += 2000 if year < 100 else 0
        if first > 12 >= second and _valid_date(year, second, first):
            evidence["D/M/Y"] += 1
        elif second > 12 >= first and _valid_date(year, first, second):
            evidence["M/D/Y"] += 1
    shapes = {(match.group(2), len(match.group(4))) for _, _, match in numeric}

    def note(record: dict[str, Any], value: dict[str, Any]) -> None:
        details = json.loads(record["record_json"])
        details["date_interpretation"] = value
        record["record_json"] = json.dumps(details, ensure_ascii=False, default=str)

    if evidence["D/M/Y"] and evidence["M/D/Y"]:
        for record, raw, _ in numeric:
            record["review_reasons"] = sorted(set(record["review_reasons"]) | {"conflicting_date_formats"})
            note(record, {"status": "conflicting", "evidence": dict(evidence), "original_text": raw.strip()})
        return
    ambiguous = [(record, raw, match) for record, raw, match in numeric if "ambiguous_date" in record["review_reasons"]]
    order = next((name for name, count in evidence.items() if count >= MIN_DATE_ORDER_EVIDENCE), None)
    status = "mixed_formats" if len(shapes) > 1 else None if order else "insufficient_evidence"
    for record, raw, match in ambiguous:
        if status:
            note(record, {"status": status, "evidence": dict(evidence), "original_text": raw.strip()})
            continue
        first, second, year = int(match.group(1)), int(match.group(3)), int(match.group(4))
        year += 2000 if year < 100 else 0
        month, day = (first, second) if order == "M/D/Y" else (second, first)
        record["transaction_date"] = date(year, month, day).isoformat()  # both readings are valid when ambiguous
        record["review_reasons"] = [reason for reason in record["review_reasons"] if reason != "ambiguous_date"]
        note(record, {"status": "inferred", "order": order, "evidence_rows": evidence[order], "original_text": raw.strip()})


def interpretation_notes(record_json: dict[str, Any]) -> list[str]:
    """Plain-language notes on how the importer read a row (shown with the source evidence)."""
    notes = []
    info = record_json.get("date_interpretation")
    if info:
        original = f"(original text: {info['original_text']})"
        if info["status"] == "inferred":
            notes.append(f"Date read as {_ORDER_WORDS[info['order']]}: {info['evidence_rows']} unambiguous dates in this file "
                         f"establish that order {original}.")
        elif info["status"] == "conflicting":
            notes.append(f"Date needs review: this file's unambiguous dates disagree ({info['evidence']['M/D/Y']} month/day/year, "
                         f"{info['evidence']['D/M/Y']} day/month/year) {original}.")
        elif info["status"] == "mixed_formats":
            notes.append(f"Date left for review: this file writes numeric dates in more than one format {original}.")
        elif sum(info["evidence"].values()):
            notes.append(f"Date left for review: too few unambiguous dates in this file to establish its order {original}.")
        else:
            notes.append("Date left for review: this file has no unambiguous dates to establish month/day/year or "
                         f"day/month/year {original}.")
    notes.extend(record_json.get("statement_notes", []))
    return notes


def _money_value(value: Any) -> tuple[int | None, int | None, str | None, list[str]]:
    """Return non-negative debit/credit minor units from a signed statement amount."""
    raw = str(value or "").strip()
    if not raw:
        return None, None, None, []
    currency = None
    currency_match = re.search(r"\b(CAD|USD|EUR|GBP|AUD|NZD|JPY)\b", raw, re.I)
    if currency_match:
        currency = currency_match.group(1).upper()
    cleaned = re.sub(r"\b(?:CAD|USD|EUR|GBP|AUD|NZD|JPY)\b", "", raw, flags=re.I)
    cleaned = cleaned.replace(",", "").replace("$", "").replace(" ", "")
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    cleaned = cleaned.strip("()")
    try:
        amount = Decimal(cleaned)
    except InvalidOperation:
        return None, None, currency, ["unrecognized_amount"]
    if negative:
        amount = -abs(amount)
    minor = amount * 100
    if minor != minor.to_integral_value():
        return None, None, currency, ["fractional_minor_unit"]
    value_minor = int(abs(minor))
    if amount < 0:
        return value_minor, None, currency, []
    if amount > 0:
        return None, value_minor, currency, []
    return 0, 0, currency, ["zero_amount"]


def _field_indexes(headers: list[Any]) -> dict[str, Any]:
    names = [_canonical_header(header) for header in headers]
    result: dict[str, Any] = {"date": None, "source": None, "account": None, "description": [], "debit": None, "credit": None, "amounts": []}
    for index, name in enumerate(names):
        if result["date"] is None and "date" in name:
            result["date"] = index
        if result["source"] is None and name in {"payment source", "account type", "account name", "card name", "payment method", "source"}:
            result["source"] = index
        compact = re.sub(r"[^a-z0-9]", "", name)
        account_name = name in {"account", "acct", "account number", "account identifier", "bank account", "account id", "card number",
                                "account no", "account no.", "account #", "acct number", "acct no", "acct #"}
        if not account_name and compact in {"account", "acct", "accountnumber", "accountidentifier", "accountid", "bankaccount",
                                            "accountno", "accountnum", "acno", "acnumber", "acid", "acidentifier"}:
            account_name = True
        if not account_name and compact.startswith("account") and any(token in compact for token in ("number", "no", "id", "identifier")):
            account_name = True
        if not account_name and compact.startswith("acct") and any(token in compact for token in ("number", "no", "id", "identifier")):
            account_name = True
        if not account_name and compact.startswith("ac") and any(token in compact for token in ("number", "no", "id", "identifier")):
            account_name = True
        if result["account"] is None and account_name:
            result["account"] = index
        if any(term in name for term in ("description", "memo", "details", "merchant", "payee", "narration")):
            result["description"].append(index)
        if result["debit"] is None and any(term in name for term in ("debit", "withdrawal", "money out", "amount out")):
            result["debit"] = index
        elif result["credit"] is None and any(term in name for term in ("credit", "deposit", "money in", "amount in")):
            result["credit"] = index
        currency_header = _CURRENCY_HEADER_RE.fullmatch(name)
        if currency_header:
            result["amounts"].append((index, currency_header.group(1).upper()))
        elif name in {"amount", "transaction amount", "amount cad", "amount usd", "amount in cad", "amount in usd"}:
            currency = "USD" if "usd" in name else ("CAD" if "cad" in name else None)
            result["amounts"].append((index, currency))
    return result


def _cell(values: list[Any], index: int | None) -> Any:
    return values[index] if index is not None and index < len(values) else None


def _normalize_row(headers: list[Any], values: list[Any], locator: str, method: str) -> dict[str, Any] | None:
    if not any(str(value or "").strip() for value in values):
        return None
    fields = _field_indexes(headers)
    reasons: list[str] = []
    txn_date, date_reasons = _date_value(_cell(values, fields["date"]))
    reasons.extend(date_reasons)
    descriptions = [str(_cell(values, idx) or "").strip() for idx in fields["description"]]
    description = " ".join(part for part in descriptions if part) or None
    source_value = _cell(values, fields["source"])
    account_value = _cell(values, fields["account"])
    debit_minor: int | None = None
    credit_minor: int | None = None
    currency: str | None = None
    explicit_debit, explicit_credit = fields["debit"], fields["credit"]
    if explicit_debit is not None or explicit_credit is not None:
        # Explicit columns carry direction, so values are expected as positive magnitudes.
        if explicit_debit is not None:
            signed_debit, signed_credit, currency, amount_reasons = _money_value(_cell(values, explicit_debit))
            debit_minor = signed_debit if signed_debit is not None else signed_credit
            if signed_debit is not None:
                amount_reasons.append("debit_sign_conflict")
            if debit_minor is not None:
                currency = currency or _currency_token(_cell(headers, explicit_debit))
            reasons.extend(amount_reasons)
        if explicit_credit is not None:
            signed_debit, signed_credit, credit_currency, amount_reasons = _money_value(_cell(values, explicit_credit))
            credit_minor = signed_credit if signed_credit is not None else signed_debit
            if signed_debit is not None:
                amount_reasons.append("credit_sign_conflict")
            if credit_minor is not None:
                currency = currency or credit_currency or _currency_token(_cell(headers, explicit_credit))
            reasons.extend(amount_reasons)
    else:
        populated = [(idx, code, _cell(values, idx)) for idx, code in fields["amounts"] if str(_cell(values, idx) or "").strip()]
        if len(populated) == 1:
            _, currency, value = populated[0]
            debit_minor, credit_minor, value_currency, amount_reasons = _money_value(value)
            currency = currency or value_currency
            reasons.extend(amount_reasons)
        elif len(populated) > 1:
            reasons.append("multiple_currency_amounts")
        else:
            reasons.append("missing_amount")
    if (explicit_debit is not None or explicit_credit is not None) and debit_minor is None and credit_minor is None:
        reasons.append("missing_amount")
    if fields["date"] is None:
        reasons.append("missing_date_column")
    if fields["debit"] is None and fields["credit"] is None and not fields["amounts"]:
        reasons.append("missing_amount_column")
    if (debit_minor is not None or credit_minor is not None) and currency is None:
        reasons.append("missing_currency")
    raw_values = {str(header or f"column_{index + 1}"): value for index, (header, value) in enumerate(zip(headers, values, strict=False))}
    for index, value in enumerate(values[len(headers):], start=1):
        raw_values[f"extra_column_{index}"] = value
    normalized = {
        "transaction_date": txn_date,
        "payment_source": str(source_value).strip() if source_value not in (None, "") else None,
        "description": description,
        "account_identifier": str(account_value).strip() if account_value not in (None, "") else None,
        "debit_minor": debit_minor,
        "credit_minor": credit_minor,
        "currency": currency,
    }
    raw_text = " | ".join(str(value).strip() for value in values if value not in (None, ""))
    return {
        "source_locator": locator,
        "extracted_text": raw_text,
        "extraction_method": method,
        **normalized,
        "record_json": json.dumps({"source_values": raw_values}, ensure_ascii=False, default=str),
        "review_reasons": sorted(set(reasons)),
    }


def _parse_csv(data: bytes) -> list[dict[str, Any]]:
    decoded: str | None = None
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            decoded = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if decoded is None:
        raise ImportErrorDetail("CSV encoding could not be read")
    sample = decoded[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(decoded, newline=""), dialect))
    if not rows:
        return []
    header_at = next((i for i, row in enumerate(rows[:10]) if _field_indexes(row)["date"] is not None), None)
    if header_at is None:
        return [{"source_locator": "row:1", "extracted_text": decoded[:10_000], "extraction_method": "csv", "transaction_date": None, "payment_source": None, "description": None, "account_identifier": None, "debit_minor": None, "credit_minor": None, "currency": None, "record_json": json.dumps({"unparsed_header_rows": rows[:10]}, ensure_ascii=False), "review_reasons": ["unrecognized_columns"]}]
    headers = rows[header_at]
    date_index = _field_indexes(headers)["date"]
    result, raw_dates = [], []
    for index, values in enumerate(rows[header_at + 1:header_at + 1 + MAX_ROWS_PER_SHEET], start=header_at + 2):
        parsed = _normalize_row(headers, values, f"row:{index}", "csv")
        if parsed:
            result.append(parsed)
            raw_dates.append(str(_cell(values, date_index) or ""))
    _infer_date_order(result, raw_dates)
    return result


def _parse_xlsx(data: bytes) -> list[dict[str, Any]]:
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    result: list[dict[str, Any]] = []
    try:
        for sheet in workbook.worksheets:
            rows = sheet.iter_rows(values_only=True)
            header_row = None
            header_index = 0
            pending: list[tuple[int, tuple[Any, ...]]] = []
            for row_index, row in enumerate(rows, start=1):
                if row_index <= 10 and any(value not in (None, "") for value in row):
                    pending.append((row_index, row))
                    if _field_indexes(list(row))["date"] is not None:
                        header_row, header_index = list(row), row_index
                        break
                if row_index >= 10:
                    break
            if header_row is None:
                if pending:
                    result.append({"source_locator": f"sheet:{sheet.title}!row:{pending[0][0]}", "extracted_text": " | ".join(str(v) for v in pending[0][1] if v is not None), "extraction_method": "xlsx", "transaction_date": None, "payment_source": None, "description": None, "account_identifier": None, "debit_minor": None, "credit_minor": None, "currency": None, "record_json": json.dumps({"unparsed_header_rows": pending}, ensure_ascii=False, default=str), "review_reasons": ["unrecognized_columns"]})
                continue
            statement_account = _xlsx_statement_account(pending[:-1])
            for row_index, row in enumerate(sheet.iter_rows(min_row=header_index + 1, max_row=header_index + MAX_ROWS_PER_SHEET, values_only=True), start=header_index + 1):
                parsed = _normalize_row(header_row, list(row), f"sheet:{sheet.title}!row:{row_index}", "xlsx")
                if parsed:
                    if parsed["account_identifier"] is None:
                        parsed["account_identifier"] = statement_account
                    result.append(parsed)
    finally:
        workbook.close()
    return result


def _xlsx_statement_account(rows: list[tuple[int, tuple[Any, ...]]]) -> str | None:
    label = re.compile(r"^(?:account|acct|a/c)\s*(?:#|no\.?|number|num)$", re.I)
    for _, values in rows:
        for index, value in enumerate(values):
            if not label.fullmatch(str(value or "").strip()):
                continue
            account = next((candidate for candidate in values[index + 1:] if candidate not in (None, "")), None)
            if account is not None:
                return str(account).strip() or None
    return None


def _parse_xls(data: bytes) -> list[dict[str, Any]]:
    import xlrd

    workbook = xlrd.open_workbook(file_contents=data, on_demand=True)
    result: list[dict[str, Any]] = []
    try:
        for sheet in workbook.sheets():
            header_row = None
            header_index = 0
            for row_index in range(min(sheet.nrows, 10)):
                values = sheet.row_values(row_index)
                if _field_indexes(values)["date"] is not None:
                    header_row, header_index = values, row_index
                    break
            if header_row is None:
                continue
            for row_index in range(header_index + 1, min(sheet.nrows, header_index + 1 + MAX_ROWS_PER_SHEET)):
                values = sheet.row_values(row_index)
                converted: list[Any] = []
                for col_index, value in enumerate(values):
                    if sheet.cell_type(row_index, col_index) == xlrd.XL_CELL_DATE:
                        try:
                            value = xlrd.xldate.xldate_as_datetime(value, workbook.datemode)
                        except (ValueError, OverflowError):
                            pass
                    converted.append(value)
                parsed = _normalize_row(header_row, converted, f"sheet:{sheet.name}!row:{row_index + 1}", "xls")
                if parsed:
                    result.append(parsed)
    finally:
        workbook.release_resources()
    return result


def _ocr_image(image: Any) -> str:
    import pytesseract

    configured = os.environ.get("TESSERACT_CMD")
    if configured:
        pytesseract.pytesseract.tesseract_cmd = configured
    elif shutil.which("tesseract") is None:
        raise RuntimeError("Tesseract OCR is not installed")
    image.load()
    if image.width * image.height > 25_000_000:
        image.thumbnail((5000, 5000))
    return pytesseract.image_to_string(image, lang="eng", timeout=45)


def _pdf_rows(text: str, page_number: int, method: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        date_match = _DATE_RE.search(line)
        money_matches = list(_MONEY_RE.finditer(line))
        if not date_match or not money_matches:
            continue
        reasons: list[str] = []
        txn_date, date_reasons = _date_value(date_match.group(0))
        reasons.extend(date_reasons)
        debit_minor: int | None = None
        credit_minor: int | None = None
        currency = _currency_token(line)
        details: dict[str, Any] = {"line": line}
        if len(money_matches) == 1:
            debit_minor, credit_minor, _, amount_reasons = _money_value(money_matches[0].group(0))
            reasons.extend(amount_reasons)
            # A bare positive amount in statement text does not say whether money went in or out.
            if credit_minor is not None and debit_minor is None:
                details["unsigned_amount_minor"] = credit_minor
                credit_minor = None
                reasons.append("ambiguous_direction")
            if (debit_minor is not None or "unsigned_amount_minor" in details) and currency is None:
                reasons.append("missing_currency")
            description = (line[:date_match.start()] + " " + line[date_match.end():money_matches[0].start()]).strip(" -|\t")
        else:
            reasons.append("multiple_amounts_without_headers")
            description = line[:date_match.start()].strip(" -|\t") + " " + line[date_match.end():money_matches[0].start()].strip(" -|\t")
            debit_minor = credit_minor = None
        result.append({
            "source_locator": f"page:{page_number}:line:{line_number}",
            "extracted_text": line,
            "extraction_method": method,
            "transaction_date": txn_date,
            "payment_source": None,
            "description": description.strip() or None,
            "account_identifier": None,
            "debit_minor": debit_minor,
            "credit_minor": credit_minor,
            "currency": currency,
            "record_json": json.dumps(details, ensure_ascii=False),
            "review_reasons": sorted(set(reasons)),
        })
    return result


def _parse_pdf(data: bytes) -> tuple[list[dict[str, Any]], int]:
    """Read a PDF. A recognized statement layout (``accounting.pdf_statements``) is parsed from positioned text;
    any other PDF uses the generic line reader. Pages without a text layer are OCR'd when OCR is installed and
    otherwise kept as an explicit ``ocr_unavailable`` row."""
    import pypdfium2 as pdfium

    from accounting.pdf_statements import Page, finalize, page_rows, parse_statement

    page_records: dict[int, list[dict[str, Any]]] = {}
    text_pages: list[Page] = []
    unread: list[int] = []
    document = pdfium.PdfDocument(data)
    try:
        page_count = len(document)
        for page_index, page in enumerate(document, start=1):
            text_page = page.get_textpage()
            text = text_page.get_text_bounded().strip()
            if len(text) < 30:
                try:
                    image = page.render(scale=2).to_pil()
                    ocr_text = _ocr_image(image).strip()
                except Exception:
                    unread.append(page_index)
                    page_records[page_index] = [{"source_locator": f"page:{page_index}", "extracted_text": text, "extraction_method": "pdf_text", "transaction_date": None, "payment_source": None, "description": None, "account_identifier": None, "debit_minor": None, "credit_minor": None, "currency": None, "record_json": "{}", "review_reasons": ["ocr_unavailable"]}]
                    continue
                page_records[page_index] = _pdf_rows(ocr_text, page_index, "ocr") or [_page_placeholder(page_index, ocr_text, "ocr")]
                continue
            text_pages.append(Page(page_index, text, page_rows(text_page, page_index)))
    finally:
        document.close()
    statement = parse_statement(text_pages)
    if statement is not None:
        records = finalize(statement, unread)
        reconciled = all(statement["checks"].values())
        for page_number in unread:  # say what the statement's own totals tell about a page that could not be read
            page_records[page_number][0]["record_json"] = json.dumps({"statement_notes": [
                f"Page {page_number} has no text the app can read (it is a picture, and OCR is not available), so nothing was taken from it.",
                "The statement's totals match the transactions read from the other pages, so this page holds no transactions that "
                "change those totals. Look at the page, then exclude this row." if reconciled else
                "The statement's totals do not match the transactions read from the other pages, so this page may hold transactions. "
                "Look at the page before deciding."]})
        for page_number in sorted(page_records):  # unread or OCR'd pages keep their place in page order
            records.extend(page_records[page_number])
        records.sort(key=lambda record: int(record["source_locator"].split(":")[1]))
        return records, page_count
    for page in text_pages:
        page_records[page.number] = _pdf_rows(page.text, page.number, "pdf_text") or [_page_placeholder(page.number, page.text, "pdf_text")]
    return [record for number in sorted(page_records) for record in page_records[number]], page_count


def _page_placeholder(page_index: int, text: str, method: str) -> dict[str, Any]:
    reason = "no_transaction_rows" if text else "unreadable_page"
    return {"source_locator": f"page:{page_index}", "extracted_text": text, "extraction_method": method, "transaction_date": None, "payment_source": None, "description": None, "account_identifier": None, "debit_minor": None, "credit_minor": None, "currency": None, "record_json": json.dumps({"page_text": text}, ensure_ascii=False), "review_reasons": [reason]}


def _parse_jpeg(data: bytes) -> list[dict[str, Any]]:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            image = image.convert("RGB")
        text = _ocr_image(image).strip()
        reasons = ["no_transaction_rows"] if not text else []
        rows = _pdf_rows(text, 1, "ocr")
        if rows:
            return rows
        return [{"source_locator": "image:1", "extracted_text": text, "extraction_method": "ocr", "transaction_date": None, "payment_source": None, "description": None, "account_identifier": None, "debit_minor": None, "credit_minor": None, "currency": None, "record_json": json.dumps({"ocr_text": text}, ensure_ascii=False), "review_reasons": reasons or ["no_transaction_rows"]}]
    except Exception:
        return [{"source_locator": "image:1", "extracted_text": "", "extraction_method": "ocr", "transaction_date": None, "payment_source": None, "description": None, "account_identifier": None, "debit_minor": None, "credit_minor": None, "currency": None, "record_json": "{}", "review_reasons": ["ocr_unavailable"]}]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_directory_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def _validate_file(path: Path, size: int) -> tuple[str | None, str | None]:
    suffix = path.suffix.lower()
    if suffix == ".exe":
        return None, "executable_rejected"
    if suffix not in SUPPORTED:
        return None, "unsupported_extension"
    if size <= 0:
        return None, "empty_file"
    if size > MAX_FILE_BYTES:
        return None, "file_too_large"
    with path.open("rb") as handle:
        head = handle.read(16)
    if head.startswith(b"MZ"):
        return None, "executable_content_rejected"
    kind = SUPPORTED[suffix]
    if kind == "pdf" and not head.startswith(b"%PDF-"):
        return None, "invalid_pdf_signature"
    if kind == "jpeg" and not head.startswith(b"\xff\xd8\xff"):
        return None, "invalid_jpeg_signature"
    if kind == "xls" and not head.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        return None, "invalid_xls_signature"
    if kind == "xlsx":
        if not head.startswith(b"PK\x03\x04"):
            return None, "invalid_xlsx_signature"
        try:
            with zipfile.ZipFile(path) as archive:
                entries = archive.infolist()
                if len(entries) > MAX_ZIP_ENTRIES or sum(entry.file_size for entry in entries) > MAX_ZIP_UNCOMPRESSED_BYTES:
                    return None, "xlsx_container_too_large"
                names = set(archive.namelist())
                if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
                    return None, "invalid_xlsx_container"
                if any("vbaproject.bin" in name.lower() for name in names):
                    return None, "macro_container_rejected"
        except (OSError, zipfile.BadZipFile):
            return None, "invalid_xlsx_container"
    if kind == "csv":
        try:
            with path.open("rb") as handle:
                sample = handle.read(8192)
            if b"\x00" in sample or sum(byte < 32 and byte not in (9, 10, 12, 13) for byte in sample) > max(2, len(sample) // 100):
                return None, "binary_content_rejected"
            sample.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                sample.decode("cp1252")
            except UnicodeDecodeError:
                return None, "invalid_csv_encoding"
    return kind, None


def _record_scan_failure(connection: sqlite3.Connection, scope_id: str, reason_code: str) -> None:
    """Audit a scan that created no batch. The folder path is deliberately not recorded."""
    _audit(connection, "import_scan_failed", "accounting_scope", scope_id,
           {"scope_id": scope_id, "outcome": "failed", "reason_code": reason_code})
    connection.commit()


def _resolve_folder(folder: str) -> Path:
    root = Path(folder).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ImportErrorDetail("Select an existing folder")
    return root


def _discover(root: Path) -> list[Path]:
    """Every file under ``root``, without entering linked directories. Raises when there are too many."""
    candidates: list[Path] = []
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        directories[:] = [name for name in directories if not _is_directory_link(current_path / name)]
        for filename in files:
            candidates.append(current_path / filename)
            if len(candidates) > MAX_FILES_PER_SCAN:
                raise ImportErrorDetail(f"Folder contains more than {MAX_FILES_PER_SCAN} files")
    return sorted(candidates, key=lambda item: str(item).casefold())


def _inventory(scope_id: str, root: Path, candidates: list[Path]) -> tuple[str, int]:
    """(token, total bytes). The token binds a confirmation to this scope, this real folder and these exact files."""
    entries, total = [], 0
    for path in candidates:
        try:
            info = path.stat(follow_symlinks=False)
            entries.append([path.relative_to(root).as_posix(), info.st_size, info.st_mtime_ns, path.is_symlink()])
            total += info.st_size
        except OSError:
            entries.append([path.relative_to(root).as_posix(), None, None, None])
    token = hashlib.sha256(json.dumps([scope_id, str(root), entries], separators=(",", ":")).encode("utf-8")).hexdigest()
    return token, total


def preview_folder(connection: sqlite3.Connection, folder: str, scope_id: str) -> dict[str, Any]:
    """What importing ``folder`` would read, without reading file contents or writing anything (Cancel leaves no trace)."""
    require_scope(connection, scope_id)
    root = _resolve_folder(folder)
    candidates = _discover(root)
    token, total = _inventory(scope_id, root, candidates)
    supported = sum(1 for path in candidates if path.suffix.lower() in SUPPORTED and not path.is_symlink())
    return {"scope_id": scope_id, "folder": str(root), "file_count": len(candidates), "supported_count": supported,
            "total_bytes": total, "large_folder": len(candidates) > LARGE_FOLDER_FILES, "preview_token": token}


def scan_folder(connection: sqlite3.Connection, folder: str, scope_id: str, preview_token: str | None = None) -> dict[str, Any]:
    """Scan a folder into a new batch. With ``preview_token`` (always, from the API) the folder and its files must
    still be exactly what the user confirmed; otherwise nothing is written."""
    require_scope(connection, scope_id)
    try:
        root = _resolve_folder(folder)
    except FileNotFoundError:
        _record_scan_failure(connection, scope_id, "folder_not_found")
        raise
    except PermissionError:
        _record_scan_failure(connection, scope_id, "folder_unreadable")
        raise
    except ImportErrorDetail:
        _record_scan_failure(connection, scope_id, "not_a_folder")
        raise
    try:
        candidates = _discover(root)
    except ImportErrorDetail:
        _record_scan_failure(connection, scope_id, "too_many_files")
        raise
    if preview_token is not None and not hmac.compare_digest(_inventory(scope_id, root, candidates)[0], preview_token):
        raise ImportErrorDetail(STALE_PREVIEW)
    batch_id = _id()
    status_counts: dict[str, int] = {}
    issue_codes: dict[str, int] = {}

    def add_file(file_id: str, relative: str, path: Path, status: str, *, code: str | None = None, message: str | None = None,
                 document_id: str | None = None, duplicate_of: str | None = None, digest: str | None = None,
                 detected_format: str | None = None) -> None:
        connection.execute(
            "INSERT INTO import_batch_files(id,batch_id,document_id,duplicate_of,relative_path,original_path,sha256,detected_format,status,error_code,error_message) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (file_id, batch_id, document_id, duplicate_of, relative, str(path), digest, detected_format, status, code, message),
        )
        status_counts[status] = status_counts.get(status, 0) + 1
        if code:
            issue_codes[code] = issue_codes.get(code, 0) + 1

    try:
        connection.execute("INSERT INTO import_batches(id, scope_id, selected_folder) VALUES (?, ?, ?)", (batch_id, scope_id, str(root)))
        for path in candidates:
            relative = path.relative_to(root).as_posix()
            file_id = _id()
            if path.is_symlink():
                add_file(file_id, relative, path, "rejected", code="symlink_rejected", message="Symbolic links are not scanned.")
                continue
            try:
                file_stat = path.stat(follow_symlinks=False)
                if not stat.S_ISREG(file_stat.st_mode):
                    raise ImportErrorDetail("not_a_regular_file")
                detected_format, rejection = _validate_file(path, file_stat.st_size)
                if rejection:
                    add_file(file_id, relative, path, "rejected", code=rejection, message="File was not opened or executed.")
                    continue
                digest = _sha256(path)
                # Duplicates are judged within this scope only; another scope's import never suppresses this one.
                document = connection.execute("SELECT id FROM source_documents WHERE scope_id = ? AND sha256 = ?", (scope_id, digest)).fetchone()
                duplicate_of = None
                if document is None:
                    document_id = _id()
                    connection.execute("INSERT INTO source_documents(id,scope_id,sha256,file_name,original_path,size_bytes,detected_format) VALUES (?,?,?,?,?,?,?)", (document_id,scope_id,digest,path.name,str(path),file_stat.st_size,detected_format))
                    status = "discovered"
                else:
                    document_id = document["id"]
                    prior = connection.execute("SELECT id FROM import_batch_files WHERE document_id = ? ORDER BY discovered_at, rowid LIMIT 1", (document_id,)).fetchone()
                    duplicate_of = prior["id"] if prior else None
                    status = "duplicate"
                add_file(file_id, relative, path, status, document_id=document_id, duplicate_of=duplicate_of, digest=digest, detected_format=detected_format)
                if status == "duplicate":
                    _audit(connection, "import_file_duplicate", "import_batch_file", file_id,
                           {"scope_id": scope_id, "batch_id": batch_id, "outcome": "duplicate", "duplicate_of": duplicate_of})
            except ImportErrorDetail as exc:
                add_file(file_id, relative, path, "rejected", code=str(exc), message="File was not opened or executed.")
            except OSError:
                add_file(file_id, relative, path, "failed", code="file_access_error", message="File could not be safely read.")
        connection.execute("UPDATE import_batches SET status='ready' WHERE id=?", (batch_id,))
        _audit(connection, "import_scanned", "import_batch", batch_id,
               {"scope_id": scope_id, "outcome": "success", "file_count": len(candidates),
                "status_counts": status_counts, "issue_codes": issue_codes})
        connection.commit()
    except BaseException:
        # The batch, its files and their audit events are written together or not at all.
        connection.rollback()
        raise
    return batch_detail(connection, batch_id)


def _read_verified(path: Path, expected_hash: str) -> bytes:
    if path.is_symlink():
        raise ImportErrorDetail("source_changed")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ImportErrorDetail("source_unreadable") from exc
    if len(data) > MAX_FILE_BYTES or hashlib.sha256(data).hexdigest() != expected_hash:
        raise ImportErrorDetail("source_changed")
    return data


def _parse_document(file_format: str, data: bytes) -> tuple[list[dict[str, Any]], int | None]:
    if file_format == "csv":
        return _parse_csv(data), None
    if file_format == "xlsx":
        return _parse_xlsx(data), None
    if file_format == "xls":
        return _parse_xls(data), None
    if file_format == "pdf":
        return _parse_pdf(data)
    if file_format == "jpeg":
        return _parse_jpeg(data), 1
    raise ImportErrorDetail("unsupported_format")


# Failure codes by processing stage. Messages are fixed text; exception details are never stored or returned.
_FILE_FAILURES = {
    "parse": ("parse_failed", "The file could not be parsed safely."),
    "state": ("state_write_failed", "The staged rows could not be saved; retry is available."),
    "audit": ("audit_write_failed", "The import could not be recorded in the audit log; retry is available."),
}


def _record_file_failure(connection: sqlite3.Connection, file_id: str, file_audit: dict[str, Any], code: str, message: str) -> None:
    """Discard the file's staging and commit its failed status together with the failure event.

    If that cannot be recorded either, nothing is committed: the file stays 'processing' and the
    interrupted-import recovery makes it retryable after restart.
    """
    connection.execute("ROLLBACK TO SAVEPOINT process_import_file")
    connection.execute("RELEASE SAVEPOINT process_import_file")
    try:
        connection.execute(
            "UPDATE import_batch_files SET status='failed',record_count=0,error_code=?,error_message=?,"
            "updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
            (code, message, file_id),
        )
        _audit(connection, "import_file_processed", "import_batch_file", file_id,
               file_audit | {"outcome": "failed", "record_count": 0, "review_reason_codes": [], "reason_code": code})
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def _stage_records(connection: sqlite3.Connection, scope_id: str, file: sqlite3.Row,
                   records: list[dict[str, Any]]) -> tuple[set[str], bool, bool]:
    """Insert a file's parsed rows (with overlap candidates) in the caller's transaction.

    Returns the file's review reason codes, whether it needs review, and whether the same file exists in another scope."""
    # Existence-only check: nothing about the other scope's import is read or returned.
    cross_scope = connection.execute(
        "SELECT EXISTS (SELECT 1 FROM source_documents WHERE sha256 = ? AND scope_id <> ?)",
        (file["sha256"], scope_id),
    ).fetchone()[0] == 1
    file_reasons: set[str] = set()
    needs_review = not records or cross_scope
    for record in records:
        fingerprint = _overlap_fingerprint(scope_id, record)
        record_id = _id()
        reasons = list(record["review_reasons"])
        if cross_scope:
            reasons.append(CROSS_SCOPE_ERROR)
        candidates = []
        if fingerprint:
            candidates = connection.execute(
                "SELECT r.id FROM import_records r JOIN import_batch_files prior ON prior.id=r.batch_file_id "
                "JOIN import_batches prior_batch ON prior_batch.id=prior.batch_id "
                "WHERE prior_batch.scope_id=? AND prior.document_id<>? AND r.overlap_fingerprint=?",
                (scope_id, file["document_id"], fingerprint),
            ).fetchall()
        if candidates:
            reasons.append("overlap_candidate")
        needs_review = needs_review or bool(reasons)
        file_reasons.update(reasons)
        connection.execute(
            "INSERT INTO import_records(id,batch_file_id,source_locator,extracted_text,extraction_method,transaction_date,payment_source,description,account_identifier,debit_minor,credit_minor,currency,overlap_fingerprint,record_json,review_reasons_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (record_id,file["id"],record["source_locator"],record["extracted_text"],record["extraction_method"],record["transaction_date"],record["payment_source"],record["description"],record["account_identifier"],record["debit_minor"],record["credit_minor"],record["currency"],fingerprint,record["record_json"],json.dumps(sorted(set(reasons)))),
        )
        for candidate in candidates:
            connection.execute(
                "INSERT OR IGNORE INTO import_record_overlap_candidates(id,record_id,candidate_record_id) VALUES (?,?,?)",
                (_id(), record_id, candidate["id"]),
            )
    return file_reasons, needs_review, cross_scope


def process_batch(connection: sqlite3.Connection, batch_id: str, evidence_dir: Path | None = None) -> dict[str, Any]:
    """Stage a batch's discovered and retryable files.

    Each file is read once and checked against its scanned hash; a verified copy of those exact bytes is
    kept as evidence (see ``accounting.evidence``) before they are parsed.
    """
    batch = connection.execute("SELECT id,status,scope_id FROM import_batches WHERE id=?", (batch_id,)).fetchone()
    if batch is None:
        raise ImportErrorDetail(NOT_FOUND)
    if batch["status"] not in {"ready", "partial"}:
        raise ImportErrorDetail("This import batch is not ready to process")
    batch_attempt = "retry" if batch["status"] == "partial" else "initial"
    files_processed = 0
    claimed = connection.execute(
        "UPDATE import_batches SET status='processing',completed_at=NULL WHERE id=? AND status=?",
        (batch_id, batch["status"]),
    )
    if claimed.rowcount != 1:
        raise ImportErrorDetail("This import batch is already being processed")
    connection.commit()
    files = connection.execute(
        "SELECT * FROM import_batch_files WHERE batch_id=? AND (status='discovered' OR (status='failed' AND sha256 IS NOT NULL)) ORDER BY relative_path",
        (batch_id,),
    ).fetchall()
    for file in files:
        file_audit = {"scope_id": batch["scope_id"], "batch_id": batch_id,
                      "attempt": "retry" if file["status"] == "failed" else "initial"}
        files_processed += 1
        connection.execute("UPDATE import_batch_files SET status='processing',updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (file["id"],))
        connection.commit()
        connection.execute("SAVEPOINT process_import_file")
        stage = "parse"  # how far this file got, so a failure is labelled by where it happened
        try:
            data = _read_verified(Path(file["original_path"]), file["sha256"])
            stage = "evidence"
            evidence_outcome = preserve_evidence(
                evidence_dir or evidence_root(connection), batch["scope_id"], file["document_id"], data, file["sha256"])
            file_audit["evidence"] = evidence_outcome  # true from here on, whatever happens to the staging
            stage = "parse"
            records, page_count = _parse_document(file["detected_format"], data)
            stage = "state"
            file_reasons, needs_review, cross_scope = _stage_records(connection, batch["scope_id"], file, records)
            file_status = "review" if needs_review else "parsed"
            error_code, error_message = (CROSS_SCOPE_ERROR, CROSS_SCOPE_MESSAGE) if cross_scope else (None, None)
            connection.execute("UPDATE import_batch_files SET status=?,record_count=?,error_code=?,error_message=?,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (file_status,len(records),error_code,error_message,file["id"]))
            if page_count is not None:
                connection.execute("UPDATE source_documents SET page_count=? WHERE id=?", (page_count,file["document_id"]))
            outcome = {"outcome": file_status, "record_count": len(records), "review_reason_codes": sorted(file_reasons)}
            if error_code:
                outcome["reason_code"] = error_code
            # Same savepoint as the staged rows: the event exists only if the staging commits.
            stage = "audit"
            _audit(connection, "import_evidence_preserved", "source_document", file["document_id"],
                   {"scope_id": batch["scope_id"], "batch_id": batch_id, "document_id": file["document_id"],
                    "outcome": evidence_outcome, "sha256": file["sha256"]})
            _audit(connection, "import_file_processed", "import_batch_file", file["id"], file_audit | outcome)
            stage = "state"
            connection.execute("RELEASE SAVEPOINT process_import_file")
            connection.commit()
        except Exception as exc:
            if isinstance(exc, ImportErrorDetail) and stage == "parse":
                code, message = str(exc), "Source file changed or could not be verified."
            elif isinstance(exc, EvidenceError):
                code, message = exc.code, EVIDENCE_MESSAGES[exc.code]
            else:
                code, message = _FILE_FAILURES[stage]
            _record_file_failure(connection, file["id"], file_audit, code, message)
    states = [row[0] for row in connection.execute("SELECT status FROM import_batch_files WHERE batch_id=?", (batch_id,))]
    has_issues = any(state in {"review", "rejected", "failed"} for state in states)
    final_status = "partial" if has_issues else "completed"
    try:
        connection.execute("UPDATE import_batches SET status=?,completed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (final_status,batch_id))
        if files_processed:  # a request that found nothing to process changes nothing worth recording
            record_count = connection.execute("SELECT COUNT(*) FROM import_records r JOIN import_batch_files f ON f.id=r.batch_file_id WHERE f.batch_id=?", (batch_id,)).fetchone()[0]
            _audit(connection, "import_batch_processed", "import_batch", batch_id,
                   {"scope_id": batch["scope_id"], "attempt": batch_attempt, "outcome": final_status,
                    "files_processed": files_processed, "record_count": record_count})
        connection.commit()
    except BaseException:
        # Leave the batch in 'processing' (recoverable on restart) rather than claim an unrecorded outcome.
        connection.rollback()
        raise
    return batch_detail(connection, batch_id)


REREAD_POSTED = "This import has been posted, so it cannot be read again."
REREAD_UNVERIFIED = "A file of this import could not be read again: neither the kept copy nor the original matches what was imported."


def reread_scoped_batch(connection: sqlite3.Connection, scope_id: str, batch_id: str, evidence_dir: Path | None = None) -> dict[str, Any]:
    """Read an import's files again with the current importer, replacing its staged rows.

    Only an import with nothing posted can be read again. Each file is read from its kept evidence copy (or, failing
    that, the original), and both are verified against the hash recorded at import. A file's old rows (and any
    review of them) are replaced in one transaction with its new rows, so a file is never half re-read.
    Duplicate, rejected and failed files are left as they are."""
    _require_batch(connection, scope_id, batch_id)
    if connection.execute(
        "SELECT 1 FROM transactions t JOIN import_records r ON r.id=t.source_record_id "
        "JOIN import_batch_files f ON f.id=r.batch_file_id WHERE f.batch_id=? LIMIT 1", (batch_id,)
    ).fetchone():
        raise ImportErrorDetail(REREAD_POSTED)
    batch = connection.execute("SELECT status FROM import_batches WHERE id = ?", (batch_id,)).fetchone()
    claimed = connection.execute("UPDATE import_batches SET status='processing' WHERE id=? AND status=? AND status<>'processing'",
                                 (batch_id, batch["status"]))
    if claimed.rowcount != 1:
        raise ImportErrorDetail("This import batch is already being processed")
    connection.commit()
    root = evidence_dir or evidence_root(connection)
    files = connection.execute("SELECT * FROM import_batch_files WHERE batch_id=? AND status IN ('review','parsed') ORDER BY relative_path",
                               (batch_id,)).fetchall()
    rows_before = rows_after = 0
    try:
        for file in files:
            try:
                data, source = _read_verified(evidence_path(root, scope_id, file["document_id"]), file["sha256"]), "evidence"
            except (ImportErrorDetail, EvidenceError):
                try:
                    data, source = _read_verified(Path(file["original_path"]), file["sha256"]), "original"
                except ImportErrorDetail:
                    raise ImportErrorDetail(REREAD_UNVERIFIED) from None
            records, page_count = _parse_document(file["detected_format"], data)
            previous = connection.execute("SELECT COUNT(*) FROM import_records WHERE batch_file_id=?", (file["id"],)).fetchone()[0]
            try:
                connection.execute("DELETE FROM import_record_reviews WHERE record_id IN (SELECT id FROM import_records WHERE batch_file_id=?)", (file["id"],))
                connection.execute("DELETE FROM import_records WHERE batch_file_id=?", (file["id"],))
                file_reasons, needs_review, cross_scope = _stage_records(connection, scope_id, file, records)
                file_status = "review" if needs_review else "parsed"
                error_code, error_message = (CROSS_SCOPE_ERROR, CROSS_SCOPE_MESSAGE) if cross_scope else (None, None)
                connection.execute("UPDATE import_batch_files SET status=?,record_count=?,error_code=?,error_message=?,"
                                   "updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
                                   (file_status, len(records), error_code, error_message, file["id"]))
                if page_count is not None:
                    connection.execute("UPDATE source_documents SET page_count=? WHERE id=?", (page_count, file["document_id"]))
                _audit(connection, "import_file_reread", "import_batch_file", file["id"],
                       {"scope_id": scope_id, "batch_id": batch_id, "source": source, "previous_record_count": previous,
                        "record_count": len(records), "outcome": file_status, "review_reason_codes": sorted(file_reasons)})
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
            rows_before += previous
            rows_after += len(records)
    finally:
        states = [row[0] for row in connection.execute("SELECT status FROM import_batch_files WHERE batch_id=?", (batch_id,))]
        final_status = "partial" if any(state in {"review", "rejected", "failed"} for state in states) else "completed"
        connection.execute("UPDATE import_batches SET status=?,completed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (final_status, batch_id))
        _audit(connection, "import_batch_reread", "import_batch", batch_id,
               {"scope_id": scope_id, "files_reread": len(files), "previous_record_count": rows_before, "record_count": rows_after,
                "outcome": final_status})
        connection.commit()
    return {"batch": batch_detail(connection, batch_id), "files_reread": len(files), "rows_before": rows_before, "rows_after": rows_after}


def batch_detail(connection: sqlite3.Connection, batch_id: str) -> dict[str, Any]:
    batch = connection.execute("SELECT * FROM import_batches WHERE id=?", (batch_id,)).fetchone()
    if batch is None:
        raise ImportErrorDetail(NOT_FOUND)
    files = connection.execute("SELECT id,relative_path,detected_format,status,error_code,error_message,record_count,sha256 FROM import_batch_files WHERE batch_id=? ORDER BY relative_path", (batch_id,)).fetchall()
    records = connection.execute("SELECT COUNT(*) FROM import_records r JOIN import_batch_files f ON f.id=r.batch_file_id WHERE f.batch_id=?", (batch_id,)).fetchone()[0]
    overlap_count = connection.execute("SELECT COUNT(DISTINCT c.record_id) FROM import_record_overlap_candidates c JOIN import_records r ON r.id=c.record_id JOIN import_batch_files f ON f.id=r.batch_file_id WHERE f.batch_id=?", (batch_id,)).fetchone()[0]
    counts = {state: sum(1 for item in files if item["status"] == state) for state in ("parsed", "review", "duplicate", "rejected", "failed", "discovered", "processing")}
    return {"id": batch["id"], "scope_id": batch["scope_id"], "selected_folder": batch["selected_folder"], "status": batch["status"], "created_at": batch["created_at"], "completed_at": batch["completed_at"], "file_count": len(files), "record_count": records, "overlap_candidate_count": overlap_count, "retryable_file_count": sum(1 for item in files if item["status"] == "failed" and item["sha256"]), "counts": counts, "files": [dict(row) for row in files]}


def recover_interrupted_batches(connection: sqlite3.Connection) -> dict[str, int]:
    """Recover work abandoned by the prior service instance after its exclusive lock is acquired."""
    interrupted = connection.execute("SELECT id, scope_id FROM import_batches WHERE status='processing'").fetchall()
    recovered_files = 0
    for batch in interrupted:
        batch_recovered_files = connection.execute(
            "UPDATE import_batch_files SET status='failed',record_count=0,error_code='interrupted_import',"
            "error_message='Processing stopped before this file completed; retry is available.',"
            "updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE batch_id=? AND status='processing'",
            (batch["id"],),
        ).rowcount
        recovered_files += batch_recovered_files
        connection.execute(
            "UPDATE import_batches SET status='partial',completed_at=NULL WHERE id=? AND status='processing'",
            (batch["id"],),
        )
        _audit(connection, "recovered_interrupted_import", "import_batch", batch[0],
               {"scope_id": batch[1], "outcome": "failed", "status": "partial", "recovered_file_count": batch_recovered_files},
               before={"status": "processing"}, actor="system")
    connection.commit()
    return {"recovered_batch_count": len(interrupted), "recovered_file_count": recovered_files}


def _batch_scope_exists(connection: sqlite3.Connection, scope_id: str, batch_id: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM import_batches WHERE id=? AND scope_id=?", (batch_id, scope_id)
    ).fetchone() is not None


def list_batch_documents(connection: sqlite3.Connection, scope_id: str, batch_id: str) -> list[dict[str, Any]]:
    _require_batch(connection, scope_id, batch_id)
    rows = connection.execute(
        "SELECT f.id AS batch_file_id,f.relative_path,f.status AS file_status,f.error_code,f.error_message,"
        "f.record_count,f.duplicate_of,d.id AS document_id,d.file_name,d.sha256,d.detected_format,d.size_bytes,d.page_count,"
        "(SELECT r.account_identifier FROM import_records r WHERE r.batch_file_id=f.id AND r.account_identifier IS NOT NULL LIMIT 1) "
        "AS account_identifier "
        "FROM import_batch_files f JOIN import_batches b ON b.id=f.batch_id "
        "LEFT JOIN source_documents d ON d.id=f.document_id AND d.scope_id=b.scope_id "
        "WHERE f.batch_id=? AND b.scope_id=? ORDER BY f.relative_path", (batch_id, scope_id)
    ).fetchall()
    return [dict(row) for row in rows]


def _record_payload(row: sqlite3.Row, source_status_cache: dict[str, str] | None = None) -> dict[str, Any]:
    record_json = json.loads(row["record_json"])
    reasons = json.loads(row["review_reasons_json"])
    cache = source_status_cache if source_status_cache is not None else {}
    document_id = row["document_id"]
    if document_id not in cache:
        path = Path(row["original_path"])
        source_status = "missing"
        if path.exists() and not path.is_symlink():
            try:
                source_status = "available" if _sha256(path) == row["sha256"] else "changed"
            except OSError:
                source_status = "unavailable"
        cache[document_id] = source_status
    return {
        "id": row["id"], "batch_id": row["batch_id"], "scope_id": row["scope_id"],
        "batch_file_id": row["batch_file_id"], "document_id": row["document_id"],
        "file_name": row["file_name"], "relative_path": row["relative_path"],
        "sha256": row["sha256"], "detected_format": row["detected_format"],
        "source_locator": row["source_locator"], "extracted_text": row["extracted_text"],
        "raw_source_values": record_json.get("source_values", record_json),
        "transaction_date": row["transaction_date"], "payment_source": row["payment_source"],
        "description": row["description"], "account_identifier": row["account_identifier"],
        "debit_minor": row["debit_minor"], "credit_minor": row["credit_minor"],
        "currency": row["currency"], "extraction_method": row["extraction_method"],
        "review_reasons": reasons, "needs_review": bool(reasons),
        "interpretation_notes": interpretation_notes(record_json) if isinstance(record_json, dict) else [],
        "source_status": cache[document_id],
    }


_RECORD_SELECT = (
    "SELECT r.*,b.id AS batch_id,b.scope_id,f.document_id,f.relative_path,f.original_path,f.sha256,"
    "f.detected_format,d.file_name FROM import_records r "
    "JOIN import_batch_files f ON f.id=r.batch_file_id "
    "JOIN import_batches b ON b.id=f.batch_id "
    "JOIN source_documents d ON d.id=f.document_id AND d.scope_id=b.scope_id "
)


def list_batch_records(
    connection: sqlite3.Connection, scope_id: str, batch_id: str,
    page: int = 1, page_size: int = 50, review_status: str = "all", review_reason: str | None = None,
) -> dict[str, Any]:
    _require_batch(connection, scope_id, batch_id)
    conditions = ["b.id=?", "b.scope_id=?"]
    params: list[Any] = [batch_id, scope_id]
    if review_status == "needs_review":
        conditions.append("json_array_length(r.review_reasons_json)>0")
    elif review_status == "clear":
        conditions.append("json_array_length(r.review_reasons_json)=0")
    if review_reason:
        conditions.append("EXISTS (SELECT 1 FROM json_each(r.review_reasons_json) reason WHERE reason.value=?)")
        params.append(review_reason)
    where_sql = " AND ".join(conditions)
    total = connection.execute(
        "SELECT COUNT(*) FROM import_records r JOIN import_batch_files f ON f.id=r.batch_file_id "
        "JOIN import_batches b ON b.id=f.batch_id WHERE " + where_sql, params
    ).fetchone()[0]
    rows = connection.execute(
        _RECORD_SELECT + "WHERE " + where_sql + " ORDER BY r.transaction_date,r.source_locator,r.id LIMIT ? OFFSET ?",
        (*params, page_size, (page - 1) * page_size),
    ).fetchall()
    source_status_cache: dict[str, str] = {}
    return {"page": page, "page_size": page_size, "total": total, "items": [_record_payload(row, source_status_cache) for row in rows]}


def get_scoped_record(connection: sqlite3.Connection, scope_id: str, record_id: str) -> dict[str, Any]:
    row = connection.execute(
        _RECORD_SELECT + "WHERE b.scope_id=? AND r.id=?", (scope_id, record_id)
    ).fetchone()
    if row is None:
        raise ImportErrorDetail(NOT_FOUND)
    return _record_payload(row)


def list_overlap_candidates(connection: sqlite3.Connection, scope_id: str, batch_id: str) -> list[dict[str, Any]]:
    _require_batch(connection, scope_id, batch_id)
    rows = connection.execute(
        "SELECT c.id AS candidate_id,c.match_kind,c.created_at AS matched_at,"
        "r.id AS record_id,r.source_locator AS record_locator,r.extracted_text AS record_text,"
        "rf.document_id AS record_document_id,rd.file_name AS record_file_name,rd.sha256 AS record_sha256,"
        "o.id AS other_record_id,o.source_locator AS other_locator,o.extracted_text AS other_text,"
        "other_file.document_id AS other_document_id,od.file_name AS other_file_name,od.sha256 AS other_sha256 "
        "FROM import_record_overlap_candidates c JOIN import_records r ON r.id=c.record_id "
        "JOIN import_batch_files rf ON rf.id=r.batch_file_id JOIN import_batches rb ON rb.id=rf.batch_id "
        "JOIN source_documents rd ON rd.id=rf.document_id AND rd.scope_id=rb.scope_id "
        "JOIN import_records o ON o.id=c.candidate_record_id JOIN import_batch_files other_file ON other_file.id=o.batch_file_id "
        "JOIN import_batches ob ON ob.id=other_file.batch_id JOIN source_documents od ON od.id=other_file.document_id AND od.scope_id=ob.scope_id "
        "WHERE rb.id=? AND rb.scope_id=? AND ob.scope_id=? ORDER BY c.created_at,c.id",
        (batch_id, scope_id, scope_id),
    ).fetchall()
    return [dict(row) | {"match_reason": row["match_kind"]} for row in rows]


def import_history(connection: sqlite3.Connection, scope_id: str) -> list[dict[str, Any]]:
    require_scope(connection, scope_id)
    rows = connection.execute("SELECT b.id,b.scope_id,s.name AS scope_name,b.selected_folder,b.status,b.created_at,b.completed_at,COUNT(f.id) AS file_count,SUM(CASE WHEN f.status='parsed' THEN 1 ELSE 0 END) AS parsed_count,SUM(CASE WHEN f.status='review' THEN 1 ELSE 0 END) AS review_count,SUM(CASE WHEN f.status='duplicate' THEN 1 ELSE 0 END) AS duplicate_count,SUM(CASE WHEN f.status='rejected' THEN 1 ELSE 0 END) AS rejected_count,COALESCE(SUM(f.record_count),0) AS record_count FROM import_batches b JOIN accounting_scopes s ON s.id=b.scope_id LEFT JOIN import_batch_files f ON f.batch_id=b.id WHERE b.scope_id=? GROUP BY b.id ORDER BY b.created_at DESC", (scope_id,)).fetchall()
    return [dict(row) for row in rows]


def scoped_batch_detail(connection: sqlite3.Connection, scope_id: str, batch_id: str) -> dict[str, Any]:
    _require_batch(connection, scope_id, batch_id)
    return batch_detail(connection, batch_id)


def process_scoped_batch(connection: sqlite3.Connection, scope_id: str, batch_id: str,
                         evidence_dir: Path | None = None) -> dict[str, Any]:
    """Process or retry a batch only when it belongs to the requested scope."""
    _require_batch(connection, scope_id, batch_id)
    return process_batch(connection, batch_id, evidence_dir)


def scopes(connection: sqlite3.Connection) -> list[dict[str, str]]:
    return [dict(row) for row in connection.execute("SELECT id,name,scope_type FROM accounting_scopes ORDER BY CASE scope_type WHEN 'personal' THEN 0 ELSE 1 END,name")]
