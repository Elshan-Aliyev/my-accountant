"""Explicit parsing of two statement layouts, read from each page's positioned text (pypdfium2 character boxes).

* ``deposit_account``: a table headed Date | Description | Withdrawals ($) | Deposits ($) | Balance ($), with a
  "From <date> to <date>" period, an opening/closing balance and total deposits/withdrawals in a summary.
  Dates are day + month; a row without a date continues the previous date; text rows without an amount are the
  start of the next transaction's description (wrapping). Direction comes from the amount's column.
* ``credit_card``: tables headed Transaction date | Posting date | Transaction description | Amount ($) in
  sections (Payments received, Returns and other credits, Purchases, ...), a "For the period: <date> to <date>"
  line and an account summary. Negative amounts are credits to the card (payments, refunds), positive ones are
  charges; a sign that contradicts its section is left for review. Descriptions may wrap onto following lines.

Rows are kept in document order with page/line provenance. Balances, summaries, totals, the interest table and
any other table are never rows. Every statement is reconciled against its own printed totals; a mismatch, or a
total that cannot be found, marks every row ``statement_totals_unreconciled``. The year of a day/month date
comes from the statement period, and a date outside the period is flagged. The currency is never assumed: these
layouts print only "$", so rows keep ``missing_currency`` for the user to confirm. A layout that is not
recognized returns ``None`` so the generic line reader (and its review flags) is used instead.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}
_AMOUNT = re.compile(r"^(?P<open>\()?(?P<sign>[-+–−])?\s?\$?(?P<value>\d{1,3}(?:,\d{3})*|\d+)\.(?P<cents>\d{2})(?P<trail>-)?(?(open)\))$")
_PAGE_NUMBER = re.compile(r"^(?:page\s+)?\d+\s*of\s*\d+$", re.I)
LAYOUT_LABELS = {"deposit_account": "deposit-account statement table", "credit_card": "credit-card statement table",
                 "account_activity": "account-activity statement table"}
LAYOUT_ARTICLES = {"account_activity": "an"}


@dataclass
class Word:
    text: str
    left: float
    right: float


@dataclass
class Row:
    page: int
    line: int
    words: list[Word]

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)


@dataclass
class Page:
    number: int
    text: str
    rows: list[Row] = field(default_factory=list)


def amount_minor(token: str) -> int | None:
    """Signed cents of an amount token ("-1,234.56", "$12.00", "(5.00)", "5.00-"); None if it is not one."""
    match = _AMOUNT.fullmatch(token.strip())
    if not match:
        return None
    value = int(match.group("value").replace(",", "")) * 100 + int(match.group("cents"))
    negative = match.group("sign") in ("-", "–", "−") or bool(match.group("open")) or bool(match.group("trail"))
    return -value if negative else value


def page_rows(textpage: Any, number: int) -> list[Row]:
    """Visual rows, top to bottom, with words left to right.

    Rows group characters by the vertical centre of their loose (line-height) boxes, so mixed font sizes on one
    line stay together. Horizontal positions use tight glyph boxes. A word ends where the PDF's own text has a
    space before the next character, or at a horizontal gap.
    """
    chars = []
    space_before: set[int] = set()
    previous_space = False
    for index in range(textpage.count_chars()):
        ch = textpage.get_text_range(index, 1)
        if not ch.strip():
            previous_space = True
            continue
        if previous_space:
            space_before.add(index)
        previous_space = False
        _, bottom, _, top = textpage.get_charbox(index, loose=True)
        left, _, right, _ = textpage.get_charbox(index)
        chars.append(((bottom + top) / 2, left, right, ch, index))
    lines: list[list[tuple[float, float, float, str, int]]] = []
    for char in sorted(chars, key=lambda c: -c[0]):
        if lines and abs(lines[-1][0][0] - char[0]) <= 2.5:
            lines[-1].append(char)
        else:
            lines.append([char])
    rows = []
    for line_number, line in enumerate(lines, start=1):
        words: list[Word] = []
        for _, left, right, ch, index in sorted(line, key=lambda c: (c[1], c[4])):
            if words and index not in space_before and left - words[-1].right <= 2.5:
                words[-1].text += ch
                words[-1].right = max(words[-1].right, right)
            else:
                words.append(Word(ch, left, right))
        rows.append(Row(number, line_number, words))
    return rows


def _parse_long_date(text: str) -> date | None:
    try:
        return datetime.strptime(" ".join(text.replace(",", ", ").split()).replace(" ,", ","), "%B %d, %Y").date()
    except ValueError:
        return None


def _period(full_text: str, pattern: str) -> tuple[date, date] | None:
    match = re.search(pattern, full_text, re.I)
    if not match:
        return None
    start, end = _parse_long_date(match.group(1)), _parse_long_date(match.group(2))
    return (start, end) if start and end and start <= end else None


def _date_in_period(day: int, month: int, period: tuple[date, date]) -> date | None:
    """A day/month date placed in the statement period's year (the later year when the period spans two)."""
    start, end = period
    for year in sorted({start.year, end.year}):
        try:
            candidate = date(year, month, day)
        except ValueError:
            return None
        if candidate >= start - timedelta(days=31) and (year == end.year or candidate <= end):
            return candidate
    return None


def _summary_amount(lines: list[str], pattern: str) -> int | None:
    for line in lines:
        match = re.match(pattern + r"\s*[=+-]?\s*(?P<amount>[-(]?\$?[\d,]+\.\d{2}\)?-?)\s*$", line.strip(), re.I)
        if match:
            return amount_minor(match.group("amount").replace(" ", ""))
    return None


def _record(row_text: str, page: int, line: int, txn_date: date | None, description: str, account: str | None,
            debit: int | None, credit: int | None, reasons: set[str], extra: dict[str, Any]) -> dict[str, Any]:
    return {"source_locator": f"page:{page}:line:{line}", "extracted_text": row_text, "extraction_method": "pdf_text",  # the layout is recorded in record_json["statement"]
            "transaction_date": txn_date.isoformat() if txn_date else None, "payment_source": None,
            "description": " ".join(description.split()) or None, "account_identifier": account,
            "debit_minor": debit, "credit_minor": credit, "currency": None, "extra": extra, "review_reasons": reasons}


def _column(word: Word, edges: dict[str, float], tolerance: float = 8.0) -> str | None:
    name, edge = min(edges.items(), key=lambda item: abs(item[1] - word.right))
    return name if abs(edge - word.right) <= tolerance else None


def _norm(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


# --- deposit-account layout ----------------------------------------------------------------------------------

def _deposit_header(row: Row) -> dict[str, Word] | None:
    """The table header's words; a label's trailing "($)" is part of it, since amounts align with its right edge."""
    found: dict[str, Word] = {}
    for index, word in enumerate(row.words):
        key = _norm(word.text)
        for name in ("date", "description", "withdrawals", "deposits", "balance"):
            if key == name and name not in found:
                following = row.words[index + 1] if index + 1 < len(row.words) else None
                if following is not None and following.text == "($)":
                    word = Word(word.text + " ($)", word.left, following.right)
                found[name] = word
    return found if len(found) == 5 else None


def _parse_deposit_account(pages: list[Page], full_text: str) -> dict[str, Any] | None:
    period = _period(full_text, r"From\s+([A-Za-z]+\s+\d{1,2},\s*\d{4})\s+to\s+([A-Za-z]+\s+\d{1,2},\s*\d{4})")
    if period is None or not any(_deposit_header(row) for page in pages for row in page.rows):
        return None
    account_match = re.search(r"account number:\s*(\d[\d\- ]*\d)", full_text, re.I)
    account = account_match.group(1).strip() if account_match else None
    lines = full_text.splitlines()
    opening = _summary_amount(lines, r"Your opening balance on [A-Za-z]+ \d{1,2}, \d{4}")
    closing = _summary_amount(lines, r"Your closing balance on [A-Za-z]+ \d{1,2}, \d{4}")
    total_deposits = _summary_amount(lines, r"Total deposits into your account")
    total_withdrawals = _summary_amount(lines, r"Total withdrawals from your account")
    records: list[dict[str, Any]] = []
    running = abs(opening) if opening is not None else None
    balances_ok = True
    current_date: date | None = None
    pending: list[Row] = []
    finished = False
    for page in pages:
        header = None
        for row in page.rows:
            if finished:
                break
            if header is None:
                header = _deposit_header(row)
                if header:
                    edges = {"withdrawals": header["withdrawals"].right, "deposits": header["deposits"].right, "balance": header["balance"].right}
                    left_edge, right_edge = header["date"].left - 5, header["balance"].right + 5
                    description_left = header["description"].left - 3
                continue
            words = [w for w in row.words if w.left >= left_edge and w.right <= right_edge]
            text = " ".join(w.text for w in words)
            if not words or _PAGE_NUMBER.fullmatch(text):
                continue
            label = _norm(" ".join(w.text for w in words if amount_minor(w.text) is None))
            amounts = {}
            for word in words:
                value = amount_minor(word.text)
                if value is not None and word.left >= description_left + 40:
                    amounts.setdefault(_column(word, edges), value)
            if label.startswith("openingbalance"):
                if running is None and "balance" in amounts:
                    running = amounts["balance"]
                continue
            if label.startswith("closingbalance"):
                finished = True
                break
            date_words = [w for w in words if w.right < description_left]
            date_match = re.fullmatch(r"(\d{1,2})\s*([A-Za-z]{3})[a-z]*\.?", " ".join(w.text for w in date_words))
            row_reasons: set[str] = set()
            if date_match and date_match.group(2).lower() in MONTHS:
                current_date = _date_in_period(int(date_match.group(1)), MONTHS[date_match.group(2).lower()], period)
            description = " ".join(w.text for w in words if w.right >= description_left and amount_minor(w.text) is None)
            if not ({"withdrawals", "deposits"} & amounts.keys()):
                if None in amounts or ("balance" in amounts and not description):
                    row_reasons.add("multiple_amounts_without_headers")  # an amount outside the known columns
                pending.append(Row(row.page, row.line, [w for w in words if w.right >= description_left]))
                continue
            debit, credit = amounts.get("withdrawals"), amounts.get("deposits")
            if debit is not None and credit is not None:
                row_reasons.add("multiple_amounts_without_headers")
                debit = credit = None
            reasons = {"missing_currency"} | row_reasons
            if current_date is None:
                reasons.add("unrecognized_date")
            elif not period[0] <= current_date <= period[1]:
                reasons.add("date_outside_statement_period")
            if running is not None and (debit is not None or credit is not None):
                running += (credit or 0) - (debit or 0)
                if "balance" in amounts and amounts["balance"] != running:
                    balances_ok = False
            full_description = " ".join([*(p.text for p in pending), description])
            row_text = " / ".join([*(p.text for p in pending), text])
            records.append(_record(row_text, row.page, row.line, current_date, full_description, account,
                                   abs(debit) if debit is not None else None, abs(credit) if credit is not None else None,
                                   reasons, {"balance_after_minor": amounts.get("balance")}))
            pending = []
        if finished:
            break
    debits = sum(r["debit_minor"] or 0 for r in records)
    credits = sum(r["credit_minor"] or 0 for r in records)
    checks = {
        "total_withdrawals": total_withdrawals is not None and abs(total_withdrawals) == debits,
        "total_deposits": total_deposits is not None and abs(total_deposits) == credits,
        "opening_to_closing": None not in (opening, closing) and opening + credits - debits == closing,
        "running_balances": running is not None and balances_ok,
    }
    return {"layout": "deposit_account", "period": period, "records": records, "checks": checks}


# --- credit-card layout --------------------------------------------------------------------------------------

_CARD_SECTIONS = ("Payments received", "Returns and other credits", "Purchases", "Cash transactions", "Fees", "Interest charges")
_CREDIT_SECTIONS = {"Payments received", "Returns and other credits"}


def _parse_credit_card(pages: list[Page], full_text: str) -> dict[str, Any] | None:
    period = _period(full_text, r"For the period:\s*([A-Za-z]+\s+\d{1,2},\s*\d{4})\s+to\s+([A-Za-z]+\s+\d{1,2},\s*\d{4})")
    headers = [(page, row) for page in pages for row in page.rows if "transactiondescription" in _norm(row.text) and "amount" in _norm(row.text)]
    if period is None or not headers:
        return None
    account_match = re.search(r"Account number:\s*(\d{4} [\dX]{4} [\dX]{4} \d{4})", full_text, re.I)
    account = account_match.group(1) if account_match else None
    lines = full_text.splitlines()
    summary = {name: _summary_amount(lines, re.escape(name) + r"(?: [A-Za-z]{3} \d{1,2} to [A-Za-z]{3} \d{1,2}, \d{4})?")
               for name in _CARD_SECTIONS}
    previous = _summary_amount(lines, r"Balance from your (?:last|previous) statement")
    new_balance = _summary_amount(lines, r"Your New Balance")
    total_credits = _summary_amount(lines, r"Total credits")
    total_charges = _summary_amount(lines, r"Total charges")
    printed_purchase_totals = [v for line in lines if (v := _summary_amount([line], r"Total purchases(?: for [\dX ]+)?")) is not None]
    records: list[dict[str, Any]] = []
    section: str | None = None
    amount_edge: float | None = None
    pending: dict[str, Any] | None = None
    last_finished: dict[str, Any] | None = None  # a wrapped tail can sit below its row's amount
    finished_at: tuple[int, int] | None = None  # (page, line) of the row that completed it
    complete_rows = True

    def finish(entry: dict[str, Any], amount_word: Word | None) -> None:
        nonlocal complete_rows
        reasons = {"missing_currency"}
        value = amount_minor(amount_word.text) if amount_word else None
        debit = credit = None
        if value is None:
            reasons.add("missing_amount")
            complete_rows = False
        elif entry["section"] in _CREDIT_SECTIONS and value > 0:
            reasons.add("ambiguous_direction")  # a credit section with a charge-signed amount: not guessed
        elif value < 0:
            credit = -value
        else:
            debit = value
        if entry["txn_date"] is None or entry["post_date"] is None:
            reasons.add("unrecognized_date")
        elif not period[0] <= entry["post_date"] <= period[1]:
            reasons.add("date_outside_statement_period")
        records.append(_record(" / ".join(entry["texts"]), entry["page"], entry["line"], entry["txn_date"], " ".join(entry["description"]),
                               account, debit, credit, reasons,
                               {"section": entry["section"], "posting_date": entry["post_date"].isoformat() if entry["post_date"] else None}))
        nonlocal last_finished
        last_finished = records[-1]

    for page in pages:
        in_table = False
        for row in page.rows:
            if in_table and amount_edge is not None:  # text beside the table (e.g. a column of notes) is not part of it
                row = Row(row.page, row.line, [w for w in row.words if w.right <= amount_edge + 12])
            text = row.text.strip()
            if not text or _PAGE_NUMBER.fullmatch(text):
                continue
            norm = _norm(text)
            if "transactiondescription" in norm and "amount" in norm:
                in_table = True
                labels = [w for w in row.words if "amount" in _norm(w.text) or w.text == "($)"]
                amount_edge = max(w.right for w in labels) if labels else max(w.right for w in row.words)
                last_finished = None
                continue
            heading = next((name for name in _CARD_SECTIONS if norm.startswith(_norm(name))), None)
            if heading and amount_minor(row.words[-1].text) is None and not in_table:
                section = heading
                continue
            if not in_table:
                continue
            if norm.startswith("total"):
                if pending:
                    finish(pending, None)
                    pending = None
                in_table = False
                last_finished = None
                continue
            words = row.words
            last = words[-1]
            ends_with_amount = amount_minor(last.text) is not None and amount_edge is not None and abs(last.right - amount_edge) <= 30
            start = re.match(r"([A-Za-z]{3})\s+(\d{1,2})\s+([A-Za-z]{3})\s+(\d{1,2})\s+", text + " ")
            if start and start.group(1).lower() in MONTHS and start.group(3).lower() in MONTHS:
                if pending:
                    finish(pending, None)
                post = _date_in_period(int(start.group(4)), MONTHS[start.group(3).lower()], period)
                txn = None
                if post:
                    try:
                        txn = date(post.year, MONTHS[start.group(1).lower()], int(start.group(2)))
                    except ValueError:
                        txn = None
                    if txn and txn > post:
                        txn = txn.replace(year=post.year - 1)  # bought in December, posted in January
                body = text[start.end():].split()
                if ends_with_amount:
                    body = body[:-1]
                pending = {"page": row.page, "line": row.line, "section": section, "txn_date": txn, "post_date": post,
                           "description": body, "texts": [text]}
            elif pending:
                pending["texts"].append(text)
                pending["description"].extend(w.text for w in (words[:-1] if ends_with_amount else words))
            elif (last_finished is not None and not ends_with_amount and words[0].left > 100
                  and finished_at == (row.page, row.line - 1) and not norm.startswith("continued")):
                # the wrapped end of the previous description, printed on the very next line below its amount
                last_finished["description"] = f"{last_finished['description']} {text}"
                last_finished["extracted_text"] = f"{last_finished['extracted_text']} / {text}"
                continue
            else:
                continue  # a heading inside the table ("Purchases - Card #..."), or a "(continued ...)" footer
            if ends_with_amount:
                finish(pending, last)
                pending = None
                finished_at = (row.page, row.line)
        # a row still waiting for its amount continues on the next page
    if pending:
        finish(pending, None)

    def section_sum(name: str, credit: bool) -> int:
        return sum((r["credit_minor"] if credit else r["debit_minor"]) or 0 for r in records if r["extra"]["section"] == name)

    checks: dict[str, bool] = {"rows_complete": complete_rows}
    for name in _CARD_SECTIONS:
        printed = summary[name]
        checks[_norm(name)] = printed is not None and abs(printed) == section_sum(name, name in _CREDIT_SECTIONS)
    checks["printed_purchase_totals"] = all(abs(v) == section_sum("Purchases", False) for v in printed_purchase_totals)
    parts = [previous, new_balance, total_credits, total_charges, *summary.values()]
    checks["summary_balances"] = None not in parts and (
        abs(total_credits) == abs(summary["Payments received"]) + abs(summary["Returns and other credits"])
        and abs(total_charges) == sum(abs(summary[n]) for n in ("Purchases", "Cash transactions", "Fees", "Interest charges"))
        and previous - abs(total_credits) + abs(total_charges) == new_balance)
    return {"layout": "credit_card", "period": period, "records": records, "checks": checks}


# --- account-activity layout ---------------------------------------------------------------------------------

_SHORT_PERIOD = re.compile(r"([A-Z][a-z]{2})[a-z]*\.? (\d{1,2})\s*[-–]\s*([A-Z][a-z]{2})[a-z]*\.? (\d{1,2}), (\d{4})")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _activity_header(row: Row) -> dict[str, Any] | None:
    """DATE | POSTED DATE | DESCRIPTION | AMOUNT (XXX) | BALANCE (XXX): the words, the amount columns' right edges
    (including a trailing "(XXX)") and the currency the headings state."""
    words = row.words
    keys = [_norm(word.text) for word in words]
    try:
        date_at, posted_at, description_at = keys.index("date"), keys.index("posted"), keys.index("description")
        amount_at, balance_at = keys.index("amount"), keys.index("balance")
    except ValueError:
        return None
    if not date_at < posted_at < description_at < amount_at < balance_at:
        return None
    currencies = set()
    edges = {}
    for name, at in (("amount", amount_at), ("balance", balance_at)):
        following = words[at + 1] if at + 1 < len(words) else None
        code = re.fullmatch(r"\(([A-Z]{3})\)", following.text) if following else None
        if code:
            currencies.add(code.group(1))
        edges[name] = following.right if code else words[at].right
    return {"date": words[date_at], "posted": words[posted_at], "description": words[description_at], "edges": edges,
            "currency": currencies.pop() if len(currencies) == 1 else None}


def _short_period(full_text: str) -> tuple[date, date] | None:
    """"Nov 1 – Nov 30, 2025": the start's year is the end's, or the year before when its month comes later."""
    match = _SHORT_PERIOD.search(full_text)
    if not match or match.group(1).lower() not in MONTHS or match.group(3).lower() not in MONTHS:
        return None
    start_month, end_month, year = MONTHS[match.group(1).lower()], MONTHS[match.group(3).lower()], int(match.group(5))
    try:
        start = date(year - (start_month > end_month), start_month, int(match.group(2)))
        end = date(year, end_month, int(match.group(4)))
    except ValueError:
        return None
    return (start, end) if start <= end else None


def _parse_account_activity(pages: list[Page], full_text: str) -> dict[str, Any] | None:
    period = _short_period(full_text)
    if period is None or not any(_activity_header(row) for page in pages for row in page.rows):
        return None
    account_match = re.search(r"account number:\s*(\d[\d\- ]*\d)", full_text, re.I)
    account = account_match.group(1).strip() if account_match else None
    opening = closing = None
    for page in pages:  # the summary: a row with two BALANCE labels, then a row with the two amounts
        for upper, lower in zip(page.rows, page.rows[1:], strict=False):
            if sum(_norm(w.text) == "balance" for w in upper.words) == 2 and not _activity_header(upper):
                values = [amount_minor(w.text) for w in lower.words if amount_minor(w.text) is not None]
                if len(values) == 2 and opening is None:
                    opening, closing = values
    records: list[dict[str, Any]] = []
    currency = None
    complete = True
    for page in pages:
        header = None
        for row in page.rows:
            if header is None:
                header = _activity_header(row)
                if header:
                    currency = currency or header["currency"]
                    left_edge, right_edge = header["date"].left - 5, max(header["edges"].values()) + 10
                    description_left = header["description"].left - 3
                continue
            if _activity_header(row):
                continue
            words = [w for w in row.words if w.left >= left_edge and w.right <= right_edge]
            if not words:
                continue
            if _norm(words[0].text) == "page":
                break  # the page footer ends this page's table
            dates = [w for w in words if w.right < description_left and _ISO_DATE.fullmatch(w.text)]
            amounts = {}
            for word in words:
                value = amount_minor(word.text)
                if value is not None and word.left >= description_left + 40:
                    amounts.setdefault(min(header["edges"], key=lambda name: abs(header["edges"][name] - word.right)), value)
            description = " ".join(w.text for w in words if w.left >= description_left and w not in dates
                                   and not (amount_minor(w.text) is not None and w.left >= description_left + 40))
            if not dates:
                # A dateless line in the description column wraps the row above; anything else (notes) is not a row.
                if records and description and not amounts and words[0].left >= description_left \
                        and records[-1]["source_locator"].startswith(f"page:{row.page}:"):
                    records[-1]["description"] = " ".join(f"{records[-1]['description'] or ''} {description}".split())
                    records[-1]["extracted_text"] += f" / {' '.join(w.text for w in words)}"
                continue
            reasons: set[str] = set()
            try:
                txn_date: date | None = date.fromisoformat(dates[0].text)
            except ValueError:
                txn_date = None
                reasons.add("unrecognized_date")
            # The statement covers what was posted in its period; a purchase made just before it is posted inside it.
            try:
                checked = date.fromisoformat(dates[1].text) if len(dates) > 1 else txn_date
            except ValueError:
                checked = txn_date
            if checked and not period[0] <= checked <= period[1]:
                reasons.add("date_outside_statement_period")
            amount = amounts.get("amount")
            debit = credit = None
            if amount is None:
                reasons.add("missing_amount")
                complete = False
            elif amount == 0:
                reasons.add("zero_amount")
            elif amount < 0:
                debit = -amount
            else:
                credit = amount
            if "balance" not in amounts:
                complete = False
            if currency is None:
                reasons.add("missing_currency")
            record = _record(" ".join(w.text for w in words), row.page, row.line, txn_date, description, account, debit, credit,
                             reasons, {"balance_after_minor": amounts.get("balance"),
                                       "posted_date": dates[1].text if len(dates) > 1 else None})
            record["currency"] = currency
            records.append(record)
    running = opening
    balances_ok = opening is not None
    for record in records:
        if running is None:
            break
        running += (record["credit_minor"] or 0) - (record["debit_minor"] or 0)
        if record["extra"]["balance_after_minor"] != running:
            balances_ok = False
    signed = sum((r["credit_minor"] or 0) - (r["debit_minor"] or 0) for r in records)
    checks = {
        "rows_complete": complete,
        "opening_to_closing": None not in (opening, closing) and opening + signed == closing,
        "running_balances": balances_ok,
    }
    return {"layout": "account_activity", "period": period, "records": records, "checks": checks, "currency": currency}


def parse_statement(pages: list[Page]) -> dict[str, Any] | None:
    """Recognize one of the supported layouts and return its rows and reconciliation, or None."""
    full_text = "\n".join(page.text for page in pages)
    for parser in (_parse_deposit_account, _parse_credit_card, _parse_account_activity):
        result = parser(pages, full_text)
        if result is not None and result["records"]:
            return result
    return None


def finalize(result: dict[str, Any], unread_pages: list[int]) -> list[dict[str, Any]]:
    """Attach the statement facts, reconciliation outcome and plain-language notes to every row."""
    reconciled = all(result["checks"].values())
    start, end = result["period"]
    failed = [name.replace("_", " ") for name, ok in result["checks"].items() if not ok]
    rows = []
    for record in result["records"]:
        reasons = set(record.pop("review_reasons"))
        if not reconciled:
            reasons.add("statement_totals_unreconciled")
        extra = record.pop("extra")
        page, line = record["source_locator"].split(":")[1], record["source_locator"].split(":")[3]
        article = LAYOUT_ARTICLES.get(result["layout"], "a")
        notes = [f"Read from {article} {LAYOUT_LABELS[result['layout']]} (page {page}, line {line}); "
                 + (f"dates are checked against the statement period {start.isoformat()} to {end.isoformat()}."
                    if result["layout"] == "account_activity"
                    else f"the year comes from the statement period {start.isoformat()} to {end.isoformat()}.")]
        notes.append("Statement totals reconciled: the extracted rows match the statement's printed totals and balances."
                     if reconciled else f"Statement totals do not match the extracted rows ({', '.join(failed)}); compare this "
                     "statement with the extracted rows before posting.")
        notes.append(f"Amounts are in {result['currency']}, as the statement's column headings state." if result.get("currency")
                     else "The statement does not state a currency (amounts are shown only with \"$\"), so confirm it.")
        notes.extend(f"Page {p} has no text layer and OCR is not available, so page {p} was not read." for p in unread_pages)
        record["record_json"] = json.dumps({**extra, "statement": {
            "layout": result["layout"], "period": [start.isoformat(), end.isoformat()],
            "reconciliation": result["checks"], "unread_pages": unread_pages}, "statement_notes": notes}, ensure_ascii=False)
        record["review_reasons"] = sorted(reasons)
        rows.append(record)
    return rows
