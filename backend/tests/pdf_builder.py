"""Tiny synthetic-PDF writer for statement-layout tests: Helvetica text at exact coordinates, no dependencies.

Each page is a list of (x, y, text) or (x, y, text, "right") items; "right" aligns the text's right edge at x.
A page given as None has no text at all (stands in for an image-only page).
"""
from __future__ import annotations

# Helvetica advance widths (1/1000 em) for the characters right-aligned amounts use; letters are never right-aligned.
_WIDTHS = {**{d: 556 for d in "0123456789"}, ".": 278, ",": 278, "$": 556, "-": 333, "(": 333, ")": 333, " ": 278, "+": 584, "=": 584}
SIZE = 8


def _width(text: str) -> float:
    return sum(_WIDTHS.get(ch, 556) for ch in text) * SIZE / 1000


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_pdf(pages: list[list[tuple] | None]) -> bytes:
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    pages_id = len(objects) + 1 + 2 * len(pages) + 1  # placeholder, fixed below
    page_ids = []
    kids_placeholder = len(objects)
    for items in pages:
        stream = b""
        for item in items or []:
            x, y, text, *align = item
            if align and align[0] == "right":
                x -= _width(text)
            stream += f"BT /F1 {SIZE} Tf {x:.2f} {y:.2f} Td ({_escape(text)}) Tj ET\n".encode("cp1252")
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream")
        page_ids.append(add(b"<< /Type /Page /Parent PARENT 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
                            % (font, content)))
    pages_id = add(b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % i for i in page_ids) + b"] /Count %d >>" % len(page_ids))
    catalog = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id)
    del kids_placeholder
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body.replace(b"PARENT", b"%d" % pages_id) + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, catalog, xref)
    return bytes(out)


def chequing_statement(withdrawal_total="130.50", closing="1,119.50", last_row_date="3 Jan", fee="5.00", fee_balance="1,119.50") -> bytes:
    """Deposit-account layout: Date | Description | Withdrawals ($) | Deposits ($) | Balance ($), two pages."""
    page1 = [
        (570, 81, "1 of 2"), (16, 353, "9"), (16, 340, "9"),  # page number and margin noise
        (45, 700, "Your Synthetic personal banking account statement"),
        (45, 688, "From December 3, 2022 to January 3, 2023"),
        (45, 676, "Your account number: 01234-5678901"),
        (45, 640, "Summary of your account for this period"),
        (45, 628, "Your opening balance on December 3, 2022"), (368, 628, "$1,000.00", "right"),
        (45, 616, "Total deposits into your account"), (368, 616, "+ 250.00", "right"),
        (45, 604, "Total withdrawals from your account"), (368, 604, f"- {withdrawal_total}", "right"),
        (45, 592, "Your closing balance on January 3, 2023"), (368, 592, f"= ${closing}", "right"),
        (45, 360, "Details of your account activity"),
        (45, 340, "Date"), (91, 340, "Description"), (373, 340, "Withdrawals ($)", "right"), (465, 340, "Deposits ($)", "right"),
        (593, 340, "Balance ($)", "right"),
        (91, 328, "Opening Balance"), (593, 328, "1,000.00", "right"),
        (45, 310, "5 Dec"), (91, 310, "Synthetic Grocery"), (373, 310, "20.00", "right"), (593, 310, "980.00", "right"),
        (45, 299, "12 Dec"), (91, 299, "Synthetic Online Transfer"), (373, 299, "10.00", "right"),
        (91, 286, "Synthetic Transfer Two"), (373, 286, "15.00", "right"), (593, 286, "955.00", "right"),
        (45, 269, "20 Dec"), (91, 269, "Synthetic Payroll Deposit"), (465, 269, "250.00", "right"), (593, 269, "1,205.00", "right"),
        (45, 254, "28 Dec"), (91, 254, "Synthetic Bill Payment -"),
        (91, 243, "Synthetic Hydro Company"), (373, 243, "80.50", "right"), (593, 243, "1,124.50", "right"),
    ]
    page2 = [
        (542, 81, "2 of 2"), (596, 245, "9"),
        (217, 744, "Your Synthetic personal banking account statement"),
        (17, 657, "Details of your account activity - continued"),
        (17, 637, "Date"), (62, 637, "Description"), (345, 637, "Withdrawals ($)", "right"), (437, 637, "Deposits ($)", "right"),
        (565, 637, "Balance ($)", "right"),
        (17, 622, last_row_date), (62, 622, "Monthly fee"), (345, 622, fee, "right"), (565, 622, fee_balance, "right"),
        (62, 609, "Closing Balance"), (565, 609, f"${closing}", "right"),
        (18, 190, "Please check this Account Statement within 45 days 2 Jan 12.50 of the statement date."),
    ]
    return build_pdf([page1, page2])


def card_statement(purchase_total="145.25", interest="0.00", refund="-12.00", returns_summary="-12.00") -> bytes:
    """Credit-card layout: Transaction date | Posting date | Description | Amount ($), with an image-only page."""
    cover = [(45, 700, "SYNTHETIC HOLDER"), (45, 688, "1 SYNTHETIC STREET"), (45, 676, "TORONTO ON A1A1A1")]
    summary = [
        (45, 760, "Page 3 of 6"), (45, 740, "Your account summary"),
        (45, 720, "Balance from your last statement"), (363, 720, "$500.00", "right"),
        (45, 708, "Payments received Jun 10 to Jul 9, 2021"), (312, 708, "-500.00", "right"),
        (45, 696, "Returns and other credits"), (312, 696, returns_summary, "right"),
        (45, 684, "Total credits"), (363, 684, "-$512.00", "right"),
        (45, 672, "Purchases"), (312, 672, "145.25", "right"),
        (45, 660, "Cash transactions"), (312, 660, "0.00", "right"),
        (45, 648, "Fees"), (312, 648, "0.00", "right"),
        (45, 636, "Interest charges"), (312, 636, interest, "right"),
        (45, 624, "Total charges"), (363, 624, "$145.25", "right"),
        (45, 612, "Your New Balance"), (363, 612, "$133.25", "right"),
        (400, 600, "Statement date: July 9, 2021"), (400, 588, "For the period: June 10, 2021 to July 9, 2021"),
        (400, 576, "Account number: 5555 55XX XXXX 1234"),
    ]

    def header(y, right=368):
        return [(45, y, "TRANSACTION"), (45, y - 9, "DATE"), (90, y, "POSTING"), (90, y - 9, "DATE"),
                (140, y - 9, "TRANSACTION DESCRIPTION"), (right, y - 9, "AMOUNT ($)", "right")]

    details = [
        (45, 760, "Page 4 of 6"), (45, 400, "Details of your account summary"),
        (45, 385, "Payments received - Jun 10 to Jul 9, 2021"), *header(372),
        (45, 350, "Jul 02"), (90, 350, "Jul 03"), (140, 350, "SYNTHETIC PAYMENT THANK YOU"), (368, 350, "-500.00", "right"),
        (45, 338, "Total payments received"), (368, 338, "-$500.00", "right"),
        (45, 322, "Returns and other credits"), *header(309),
        (45, 287, "Jun 20"), (90, 287, "Jun 21"), (140, 287, "SYNTHETIC STORE REFUND TORONTO ON"), (368, 287, refund, "right"),
        (45, 275, "Total returns and other credits"), (368, 275, "-$12.00", "right"),
        (45, 259, "Purchases"), *header(246),
        (45, 224, "Purchases - Card #5555 55XX XXXX 1234"),
        (45, 212, "Jun 12"), (90, 212, "Jun 13"), (140, 212, "SYNTHETIC COFFEE #1 TORONTO ON"), (368, 212, "4.25", "right"),
        (45, 200, "Jun 30"), (90, 200, "Jul 02"), (140, 200, "SYNTHETIC HARDWARE STORE WITH A LONG NAME"),
        (140, 190, "ON"), (368, 180, "101.00", "right"),
        (284, 170, "(continued on next page)"),  # directly below the page's last row
    ]
    continued = [
        (45, 760, "Page 5 of 6"), (45, 740, "Details of your account summary (continued)"), (45, 728, "Purchases (continued)"),
        *header(715, right=392),
        (45, 693, "Jul 05"), (90, 693, "Jul 06"), (140, 693, "SYNTHETIC GROCERY TORONTO ON"), (392, 693, "40.00", "right"),
        (60, 681, "Total purchases for 5555 55XX XXXX 1234"), (392, 681, f"${purchase_total}", "right"),
        (60, 669, "Total purchases"), (392, 669, f"${purchase_total}", "right"),
        (45, 640, "Details of your interest charges"),
        (45, 628, "Purchases 19.99% 0.05477%"), (392, 628, interest, "right"),
        (45, 600, "Details of your Equal Payments Plan(s)"),
        (45, 588, "Feb 15 2021"), (202, 588, "$300.00", "right"), (268, 588, "$25.00", "right"), (326, 588, "$150.00", "right"),
        (340, 588, "Feb 15 2022"),
    ]
    tail = [(45, 700, "SYNTHETIC HOLDER"), (45, 688, "Account number: 5555 55XX XXXX 1234")]
    return build_pdf([cover, None, summary, details, continued, tail])


def activity_statement(closing="$1,094.50", last_balance="$1,094.50", last_date="2025-11-28", coffee="–$10.00") -> bytes:
    """Account-activity layout: DATE | POSTED DATE | DESCRIPTION | AMOUNT (CAD) | BALANCE (CAD); money out carries an
    en dash ("–$45.50"); a description may wrap onto a dateless line below its row; notes follow the table."""
    def header(y):
        return [(25, y, "DATE"), (86, y, "POSTED DATE"), (147, y, "DESCRIPTION"), (325, y, "AMOUNT (CAD)"), (388, y, "BALANCE (CAD)")]

    def row(y, day, posted, description, amount, balance):
        return [(25, y, day), (86, y, posted), (147, y, description), (371, y, amount, "right"), (434, y, balance, "right")]

    page1 = [
        (353, 750, "Synthetic monthly statement"), (300, 738, "Nov 1 – Nov 30, 2025"),
        (28, 700, "SYNTHETIC HOLDER"), (28, 688, "1 Synthetic Street"),
        (28, 660, "Account number: 12345678"),
        (28, 640, "Chequing account summary"), (250, 640, "Nov 1 BALANCE"), (340, 640, "Nov 30 BALANCE"),
        (313, 628, "$1,000.00", "right"), (406, 628, closing, "right"),
        (24, 600, "Activity"), *header(585),
        *row(560, "2025-11-03", "2025-11-03", "Interac e-Transfer® received", "$150.00", "$1,150.00"),
        (147, 549.5, "Synthetic Payer Inc., account ****1234 (received on 2025-11-03)"),
        *row(524, "2025-11-05", "2025-11-06", "SYNTHETIC GROCER", "–$45.50", "$1,104.50"),
        (24, 40, "Page 1 of 2 Synthetic Financial Inc., 123 - 45 Synthetic Ave, Toronto, ON, A1A 1A1"),
    ]
    page2 = [
        *header(740),
        *row(715, last_date, last_date, "SYNTHETIC COFFEE", coffee, last_balance),
        (36, 600, "Date the transaction occurred."),
        (36, 588, "Posted date is when we processed it, e.g. 2025-11-30 for 12.00 sent on 2025-11-29."),
        (24, 40, "Page 2 of 2 Synthetic Financial Inc., 123 - 45 Synthetic Ave, Toronto, ON, A1A 1A1"),
    ]
    return build_pdf([page1, page2])
